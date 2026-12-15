"""Groups barks into episodes. Pure logic: no clock, no files, no devices.

Times are seconds since the capture started.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from .audio import HOP_SECONDS
from .config import DetectorConfig, EpisodeConfig
from .detector import BarkGate


@dataclass(frozen=True)
class Opened:
    start: float


@dataclass(frozen=True)
class Capped:
    """Recording hit its limit, but the dog is still barking."""

    time: float


@dataclass(frozen=True)
class Closed:
    start: float
    last_bark: float
    barks: int
    """Separate bursts of barking, which is close to a bark count."""


Event = Opened | Capped | Closed


class EpisodeManager:
    def __init__(self, detector: DetectorConfig, episode: EpisodeConfig) -> None:
        self._detector = detector
        self._episode = episode
        self._reset()

    def _reset(self) -> None:
        self._gate = BarkGate(self._detector)
        self._open = False
        self._capped = False
        self._start = 0.0
        self._last_bark = 0.0
        self._was_barking = False
        self._barks = 0
        # Bark bursts not yet confirmed, so an episode can start at its first bark.
        self._bursts: deque[float] = deque()

    def push(self, time: float, score: float) -> list[Event]:
        """Feed one scored frame; returns whatever changed."""
        barking = score >= self._detector.threshold
        confirmed = self._gate.push(score)
        events: list[Event] = []
        new_burst = barking and not self._was_barking
        self._was_barking = barking
        if not self._open:
            if new_burst:
                self._bursts.append(time)
            window = self._detector.window_frames * HOP_SECONDS
            while self._bursts and self._bursts[0] <= time - window:
                self._bursts.popleft()
            if not confirmed:
                return []
            self._open = True
            self._start = self._bursts[0] if self._bursts else time
            self._barks = max(1, len(self._bursts))
            events.append(Opened(self._start))
        else:
            self._barks += new_burst
        if barking:
            self._last_bark = time
        if time - self._last_bark >= self._episode.quiet_seconds:
            return events + self.finish()
        if not self._capped and time - self._start >= self._episode.max_seconds:
            self._capped = True
            events.append(Capped(time))
        return events

    def finish(self) -> list[Event]:
        """Close any open episode, for example because the capture stopped."""
        if not self._open:
            return []
        closed = Closed(self._start, self._last_bark, self._barks)
        self._reset()
        return [closed]
