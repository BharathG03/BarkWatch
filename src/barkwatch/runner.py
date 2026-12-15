"""The always-on loop: capture, detect, record, and hand clips to a worker."""

from __future__ import annotations

import logging
import queue
import shutil
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from .audio import FRAME_SAMPLES, HOP_SECONDS, SAMPLE_RATE, Framer
from .capture import Capture, CaptureError
from .clips import ClipWriter, Recording, join_parts, make_thumbnail
from .config import Config
from .detector import Detector
from .episodes import Capped, Closed, EpisodeManager, Event, Opened
from .store import Store, utc_now

log = logging.getLogger(__name__)

FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE


class Listener:
    """Gets told about episodes. Notifications plug in here."""

    def opened(self, episode_id: str, started_at: datetime) -> None: ...
    def capped(self, episode_id: str) -> None: ...
    def closed(self, episode_id: str, duration: float, barks: int) -> None: ...


class Worker:
    """Runs slow jobs on one background thread so detection never waits."""

    def __init__(self) -> None:
        self._jobs: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="worker", daemon=True)
        self._thread.start()

    def submit(self, job: Callable[[], None]) -> None:
        self._jobs.put(job)

    def _loop(self) -> None:
        while (job := self._jobs.get()) is not None:
            try:
                job()
            except Exception:
                log.exception("background job failed")

    def finish(self) -> None:
        """Do the remaining jobs, then stop."""
        self._jobs.put(None)
        self._thread.join()


class Session:
    """One capture from start to finish. All times restart at zero."""

    def __init__(self, runner: Runner, capture: Capture) -> None:
        self._runner = runner
        self._capture = capture
        self._manager = EpisodeManager(runner.config.detector, runner.config.episode)
        self._writer = ClipWriter(runner.config.episode, runner.part_saved)
        self._started_at: datetime | None = None
        self._episode_id = ""
        self._recording: Recording | None = None

    def run(self) -> None:
        framer, frames = Framer(), 0
        stopping = self._runner.stopping
        try:
            while not stopping.is_set() and (chunk := self._capture.read()) is not None:
                self._started_at = self._started_at or utc_now()
                for frame in framer.push(chunk):
                    score = self._runner.detector.score(frame)
                    self._handle(self._manager.push(frames * HOP_SECONDS, score))
                    frames += 1
                self._collect()
                self._runner.heartbeat()
        finally:
            self._capture.stop()
            self._handle(self._manager.finish())
            self._collect(flush=True)

    def _handle(self, events: list[Event]) -> None:
        store, listener = self._runner.store, self._runner.listener
        for event in events:
            if isinstance(event, Opened):
                when = self._started_at + timedelta(seconds=event.start)
                self._episode_id = store.create(when)
                directory = store.directory(self._episode_id)
                self._recording = self._writer.begin(directory, event.start)
                log.info("barking started (%s)", self._episode_id)
                listener.opened(self._episode_id, when)
            elif isinstance(event, Capped):
                self._writer.end(self._recording, event.time)
                log.info("still barking; recording stopped (%s)", self._episode_id)
                listener.capped(self._episode_id)
            elif isinstance(event, Closed):
                tail = FRAME_SECONDS + self._runner.config.episode.tail_seconds
                self._writer.end(self._recording, event.last_bark + tail)
                duration = event.last_bark - event.start + FRAME_SECONDS
                store.update(self._episode_id, duration=duration, barks=event.barks)
                log.info("barking ended after %.0f s (%s)", duration, self._episode_id)
                listener.closed(self._episode_id, duration, event.barks)

    def _collect(self, *, flush: bool = False) -> None:
        for segment in self._capture.new_segments():
            self._writer.add(segment)
        for recording in self._writer.take_finished(flush=flush):
            seconds = None
            if recording.end is not None and recording.first is not None:
                seconds = recording.end - recording.first
            self._runner.save_clip(recording.directory.name, recording.parts, seconds)


class Runner:
    def __init__(
        self,
        config: Config,
        store: Store,
        listener: Listener | None = None,
        on_ready: Callable[[str], None] = lambda episode_id: None,
        on_part: Callable[[str, Path], None] | None = None,
        detector: Detector | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.listener = listener or Listener()
        self.detector = detector or Detector()
        self.stopping = threading.Event()
        self.worker = Worker()
        self._on_ready = on_ready
        self._on_part = on_part
        self._last_beat = float("-inf")

    def run_forever(self) -> None:
        """Capture until stopped, restarting the capture whenever it fails."""
        self.recover()
        delay = 2.0
        while not self.stopping.is_set():
            began = time.monotonic()
            try:
                self.run_once()
                if not self.stopping.is_set():
                    log.warning("the capture input ended")
            except CaptureError as e:
                log.error("capture failed: %s", e)
            if time.monotonic() - began > 300:
                delay = 2.0
            self.stopping.wait(delay)
            delay = min(delay * 2, 60)

    def run_once(self) -> None:
        live = self.store.data_dir / "live"
        shutil.rmtree(live, ignore_errors=True)
        Session(self, Capture(self.config.capture, live)).run()

    def heartbeat(self) -> None:
        """Record that audio is arriving. Cheap enough to call constantly."""
        now = time.monotonic()
        if now - self._last_beat >= 15:
            self._last_beat = now
            self.store.set_state("last_seen", utc_now().isoformat(timespec="seconds"))

    def part_saved(self, recording: Recording, part: Path) -> None:
        if self._on_part:
            episode_id = recording.directory.name
            self.worker.submit(lambda: self._on_part(episode_id, part))

    def save_clip(self, episode_id: str, parts: list[Path], seconds: float | None = None) -> None:
        self.store.update(episode_id, status="processing")
        self.worker.submit(lambda: self._build_clip(episode_id, parts, seconds))

    def _build_clip(self, episode_id: str, parts: list[Path], seconds: float | None) -> None:
        clip = self.store.clip(episode_id)
        try:
            if not parts:
                raise RuntimeError("no video was recorded")
            join_parts(parts, clip, seconds)
            pre_roll = self.config.episode.pre_roll_seconds
            make_thumbnail(clip, self.store.thumbnail(episode_id), at=pre_roll + 1)
        except Exception:
            self.store.update(episode_id, status="failed")  # parts stay for a retry
            raise
        self.store.update(episode_id, status="ready", size=clip.stat().st_size)
        for part in parts:
            part.unlink(missing_ok=True)
        self._on_ready(episode_id)

    def recover(self) -> None:
        """Finish clips that a crash or power cut left half-made."""
        for status in ("recording", "processing", "failed"):
            for episode in self.store.episodes(status):
                episode_id = episode["id"]
                parts = sorted(self.store.directory(episode_id).glob("part-*.ts"))
                if parts:
                    log.info("recovering %s", episode_id)
                    self.save_clip(episode_id, parts)
                else:
                    self.store.update(episode_id, status="failed")

    def close(self) -> None:
        self.worker.finish()
