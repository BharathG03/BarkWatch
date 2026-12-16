"""Periodic chores: upload the backlog, free disk space, and report being alive."""

from __future__ import annotations

import logging
import shutil
import threading
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta

from .cloud import Cloud
from .config import Config
from .store import Store, utc_now

log = logging.getLogger(__name__)

STALE_AFTER = timedelta(seconds=40)


def is_listening(store: Store, now: datetime) -> bool:
    """Whether the detector has heard audio recently."""
    seen = store.get_state("last_seen")
    return bool(seen) and now - datetime.fromisoformat(seen) < STALE_AFTER


def free_space(config: Config, store: Store, now: datetime) -> None:
    """Delete expired clips, then the oldest ones if the disk budget is exceeded."""
    storage = config.storage
    expired = now - timedelta(days=storage.keep_days)
    stale = now - timedelta(days=storage.local_days)
    kept = []
    for episode in store.episodes():
        if episode["status"] in ("recording", "processing"):
            continue
        started = datetime.fromisoformat(episode["started_at"])
        if started < expired:
            shutil.rmtree(store.directory(episode["id"]), ignore_errors=True)
            store.remove(episode["id"])
            log.info("deleted expired clip %s", episode["id"])
        elif episode["local"] and episode["uploaded"] and started < stale:
            _drop_local(store, episode, "it is in S3")
        elif episode["local"]:
            kept.append(episode)

    def size(episode: dict) -> int:
        files = store.directory(episode["id"]).glob("*")
        return sum(f.stat().st_size for f in files if f.is_file())

    sizes = {e["id"]: size(e) for e in kept}
    total, budget = sum(sizes.values()), storage.max_local_gb * 1e9
    # Clips that are safe in S3 go first, then the oldest.
    for episode in sorted(kept, key=lambda e: (not e["uploaded"], e["started_at"])):
        if total <= budget:
            break
        total -= sizes[episode["id"]]
        _drop_local(store, episode, "the disk budget is full")


def _drop_local(store: Store, episode: dict, reason: str) -> None:
    shutil.rmtree(store.directory(episode["id"]), ignore_errors=True)
    if episode["uploaded"]:
        store.update(episode["id"], local=0)
        log.info("removed local copy of %s: %s", episode["id"], reason)
    else:
        store.remove(episode["id"])
        log.warning("deleted %s, which had no other copy: %s", episode["id"], reason)


class Upkeep:
    def __init__(self, config: Config, store: Store, cloud: Cloud | None) -> None:
        self._config = config
        self._store = store
        self._cloud = cloud
        self._wake = threading.Event()
        self._stopping = False
        self._thread = threading.Thread(target=self._loop, name="upkeep", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def nudge(self) -> None:
        """Run the chores now, for example because a clip is ready."""
        self._wake.set()

    def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        self._thread.join(timeout=30)

    def run_once(self) -> None:
        if self._cloud:
            self._attempt("upload", self._cloud.upload_pending)
        self._attempt("cleanup", lambda: free_space(self._config, self._store, utc_now()))
        self._attempt("heartbeat", self._ping)

    def _ping(self) -> None:
        """Silence is the alarm: skip the ping unless audio is really arriving."""
        url = self._config.notify.heartbeat_url
        if url and is_listening(self._store, utc_now()):
            urllib.request.urlopen(url, timeout=15).close()

    def _attempt(self, name: str, chore: Callable[[], None]) -> None:
        try:
            chore()
        except Exception as e:  # usually the network; the next round tries again
            log.warning("%s failed, will retry: %s", name, e)

    def _loop(self) -> None:
        while not self._stopping:
            self.run_once()
            self._wake.wait(self._config.notify.heartbeat_seconds)
            self._wake.clear()
