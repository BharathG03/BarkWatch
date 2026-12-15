"""Phone alerts: one when barking starts and one when it ends."""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from .config import NotifyConfig
from .runner import Listener, Worker

log = logging.getLogger(__name__)

RETRY_DELAYS = (2, 10, 30)


@dataclass(frozen=True)
class Alert:
    title: str
    message: str
    url: str = ""
    urgent: bool = False


Sender = Callable[[Alert], None]


class NtfySender:
    def __init__(self, config: NotifyConfig) -> None:
        self._server = config.ntfy_server.rstrip("/")
        self._topic = config.ntfy_topic

    def __call__(self, alert: Alert) -> None:
        body = {"topic": self._topic, "title": alert.title, "message": alert.message}
        body |= {"tags": ["dog"], "priority": 4 if alert.urgent else 3}
        if alert.url:
            body["click"] = alert.url
        request = urllib.request.Request(
            self._server + "/",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(request, timeout=15).close()


def spoken_duration(seconds: float) -> str:
    seconds = max(1, round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds >= 600:
        return f"{round(seconds / 60)} min"
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes} min {seconds} s" if seconds else f"{minutes} min"


def clock(time: datetime) -> str:
    return time.astimezone().strftime("%I:%M %p").lstrip("0")


class Notifier(Listener):
    def __init__(
        self,
        config: NotifyConfig,
        senders: list[Sender],
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config
        self._senders = senders
        self._now = now
        self._last_start = float("-inf")
        self._worker = Worker()  # its own thread, so alerts never wait for uploads

    def opened(self, episode_id: str, started_at: datetime) -> None:
        if self._now() - self._last_start < self._config.cooldown_seconds:
            return
        self._last_start = self._now()
        title = f"Barking started {clock(started_at)}"
        self._send(Alert(title, "Recording now.", self._link(episode_id), urgent=True))

    def capped(self, episode_id: str) -> None:
        message = "Recording stopped to save space."
        self._send(Alert("Still barking", message, self._link(episode_id), urgent=True))

    def closed(self, episode_id: str, duration: float, barks: int) -> None:
        bursts = "1 burst" if barks == 1 else f"{barks} bursts"
        message = f"Lasted {spoken_duration(duration)}, {bursts} of barking."
        self._send(Alert("Barking ended", message, self._link(episode_id)))

    def close(self) -> None:
        self._worker.finish()

    def _link(self, episode_id: str) -> str:
        base = self._config.app_url.rstrip("/")
        return f"{base}/#{episode_id}" if base else ""

    def _send(self, alert: Alert) -> None:
        for sender in self._senders:
            self._worker.submit(lambda s=sender: self._deliver(s, alert))

    def _deliver(self, sender: Sender, alert: Alert) -> None:
        for delay in (*RETRY_DELAYS, None):
            try:
                return sender(alert)
            except OSError as e:  # includes URLError and timeouts
                refused = isinstance(e, urllib.error.HTTPError) and 400 <= e.code < 500
                if delay is None or (refused and e.code != 429):
                    log.error("could not send alert %r: %s", alert.title, e)
                    return None
                time.sleep(delay)
