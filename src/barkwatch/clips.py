"""Builds one clip per episode out of the capture's short segments."""

from __future__ import annotations

import shutil
import subprocess
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .audio import ffmpeg_path
from .capture import Segment
from .config import EpisodeConfig


@dataclass
class Recording:
    """One episode's video so far, saved as parts of about a minute each."""

    directory: Path
    start: float
    end: float | None = None
    parts: list[Path] = field(default_factory=list)
    first: float | None = None
    last: float = 0.0
    _part_start: float = 0.0


class ClipWriter:
    """Keeps a rolling pre-roll and copies segments into the open recording.

    `on_part` hears about each full part, but not the last one: the finished
    clip follows right behind it.
    """

    def __init__(
        self, config: EpisodeConfig, on_part: Callable[[Recording, Path], None] | None = None
    ) -> None:
        self._config = config
        self._on_part = on_part or (lambda recording, part: None)
        self._rolling: deque[Segment] = deque()
        self._open: list[Recording] = []

    def begin(self, directory: Path, time: float) -> Recording:
        directory.mkdir(parents=True, exist_ok=True)
        recording = Recording(directory, max(0.0, time - self._config.pre_roll_seconds))
        self._open.append(recording)
        for segment in self._rolling:
            self._append(recording, segment)
        return recording

    def add(self, segment: Segment) -> None:
        self._rolling.append(segment)
        for recording in self._open:
            self._append(recording, segment)
        # Segments arrive a little late, so keep more than the pre-roll needs.
        keep_from = segment.end - self._config.pre_roll_seconds - 10
        while self._rolling[0].end < keep_from:
            try:
                self._rolling.popleft().path.unlink(missing_ok=True)
            except OSError:
                pass  # Windows refuses while the live view is reading it

    def end(self, recording: Recording, time: float) -> None:
        """Set where the recording stops. It may still be waiting for video."""
        if recording.end is None:
            recording.end = time

    def take_finished(self, *, flush: bool = False) -> list[Recording]:
        """Recordings whose video has all arrived; `flush` takes the rest too."""
        done = [r for r in self._open if flush or (r.end is not None and r.last >= r.end)]
        for recording in done:
            self._open.remove(recording)
        return done

    def _append(self, recording: Recording, segment: Segment) -> None:
        if segment.end <= recording.start:
            return
        if recording.end is not None and segment.start >= recording.end:
            recording.last = segment.end
            return
        if recording.first is None:
            recording.first = segment.start
        full = segment.start - recording._part_start >= self._config.part_seconds
        if not recording.parts or full:
            if recording.parts:
                self._on_part(recording, recording.parts[-1])
            recording.parts.append(recording.directory / f"part-{len(recording.parts):03d}.ts")
            recording._part_start = segment.start
        # MPEG-TS files can be joined by appending their bytes.
        with recording.parts[-1].open("ab") as out, segment.path.open("rb") as src:
            shutil.copyfileobj(src, out)
        recording.last = segment.end


def _ffmpeg(*args: str) -> None:
    result = subprocess.run(
        [ffmpeg_path(), "-v", "error", "-nostdin", "-y", *args], capture_output=True
    )
    if result.returncode:
        raise RuntimeError(f"ffmpeg failed: {result.stderr.decode(errors='replace')}")


def join_parts(parts: list[Path], output: Path, seconds: float | None = None) -> None:
    """Join parts into one MP4 without re-encoding, ready to stream."""
    joined = output.with_suffix(".joined.ts")
    temporary = output.with_suffix(".partial.mp4")
    try:
        with joined.open("wb") as out:
            for part in parts:
                with part.open("rb") as src:
                    shutil.copyfileobj(src, out)
        limit = [] if seconds is None else ["-t", f"{seconds:.3f}"]
        _ffmpeg("-i", str(joined), *limit, "-c", "copy", "-movflags", "+faststart", str(temporary))
        temporary.replace(output)  # so a half-written clip never looks finished
    finally:
        joined.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)


def make_thumbnail(clip: Path, output: Path, at: float) -> None:
    """Save one frame; falls back to the first if the clip is shorter than `at`."""
    scale = ["-vf", "scale=480:-2:out_range=full,format=yuvj420p", "-q:v", "4"]
    for seek in (at, 0.0):
        _ffmpeg("-ss", f"{seek:.3f}", "-i", str(clip), "-frames:v", "1", *scale, str(output))
        if output.exists():
            return
    raise RuntimeError(f"no video frame in {clip}")
