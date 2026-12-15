"""Settings, loaded from one YAML file. Every field has a default."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, get_type_hints

import yaml


class ConfigError(ValueError):
    """The config file has an unknown setting or a value of the wrong type."""


@dataclass
class DetectorConfig:
    threshold: float = 0.5
    """Dog score at or above which a frame counts as barking."""
    trigger_frames: int = 4
    """An episode opens when this many of the last `window_frames` are barking."""
    window_frames: int = 10
    """Frames come every 0.48 s and overlap, so one short yip fills two or three."""


@dataclass
class EpisodeConfig:
    quiet_seconds: float = 15.0
    """An episode closes after this long without a bark."""
    max_seconds: float = 900.0
    """Recording stops here; the episode itself stays open until it is quiet."""
    pre_roll_seconds: float = 10.0
    tail_seconds: float = 3.0
    """How much to keep after the last bark."""
    part_seconds: float = 60.0
    """Long episodes are saved in parts this long, so a power cut loses little."""


@dataclass
class CaptureConfig:
    video_device: str = ""
    audio_device: str = ""
    """Device names as listed by `barkwatch devices`."""
    input_args: list[str] = field(default_factory=list)
    """Raw ffmpeg input arguments. Replaces the two device settings if set."""
    input_size: str = "1280x720"
    input_fps: int = 30
    """A size and frame rate the webcam supports."""
    height: int = 720
    fps: int = 15
    """What gets recorded."""
    quality: int = 26
    """H.264 CRF: lower looks better and takes more space."""


@dataclass
class NotifyConfig:
    ntfy_topic: str = ""
    """Anyone who knows the topic can read it, so make it long and random."""
    ntfy_server: str = "https://ntfy.sh"
    app_url: str = ""
    """Where the phone opens the app; tapping an alert goes to the episode."""
    push_contact: str = "mailto:barkwatch@example.com"
    """Sent with web push alerts so Apple or Google could report a problem."""
    cooldown_seconds: float = 300.0
    """Least time between two "barking started" alerts."""
    heartbeat_url: str = ""
    """A dead-man's-switch address, such as a Healthchecks.io ping URL."""
    heartbeat_seconds: float = 180.0


@dataclass
class StorageConfig:
    bucket: str = ""
    """S3 bucket for clips. Leave empty to keep clips on this computer only."""
    region: str = ""
    aws_profile: str = ""
    """Credentials come from the usual AWS files, never from this one."""
    keep_days: int = 30
    local_days: int = 3
    """Days to keep a local copy of clips that are also in S3."""
    max_local_gb: float = 20.0


@dataclass
class ServerConfig:
    enabled: bool = True
    port: int = 8321


@dataclass
class Config:
    data_dir: str = "~/BarkWatch"
    detector: DetectorConfig = field(default_factory=DetectorConfig)
    episode: EpisodeConfig = field(default_factory=EpisodeConfig)
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    notify: NotifyConfig = field(default_factory=NotifyConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    server: ServerConfig = field(default_factory=ServerConfig)

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir).expanduser()

    def __post_init__(self) -> None:
        d = self.detector
        if not 0 < d.threshold < 1:
            raise ConfigError("detector.threshold must be between 0 and 1")
        if not 1 <= d.trigger_frames <= d.window_frames:
            raise ConfigError("detector.trigger_frames must be from 1 to window_frames")
        if self.storage.keep_days < 1 or self.storage.local_days < 0:
            raise ConfigError("storage.keep_days must be at least 1 and local_days at least 0")
        if self.notify.heartbeat_seconds < 10:
            raise ConfigError("notify.heartbeat_seconds must be at least 10")
        e = self.episode
        if min(e.quiet_seconds, e.max_seconds, e.part_seconds) <= 0:
            raise ConfigError("episode durations must be above 0")
        if min(e.pre_roll_seconds, e.tail_seconds) < 0:
            raise ConfigError("episode.pre_roll_seconds and tail_seconds cannot be negative")


def _build(cls: type, data: Any, where: str) -> Any:
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{where or 'config'} must be a group of settings")
    hints = get_type_hints(cls)
    unknown = set(data) - {f.name for f in fields(cls)}
    if unknown:
        names = ", ".join(sorted(f"{where}{name}" for name in map(str, unknown)))
        raise ConfigError(f"unknown setting: {names}")
    values = {}
    for name, value in data.items():
        kind = hints[name]
        path = f"{where}{name}"
        if is_dataclass(kind):
            values[name] = _build(kind, value, path + ".")
            continue
        if kind is float and type(value) is int:
            value = float(value)
        if kind == list[str]:
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ConfigError(f"{path} must be a list of text values")
        elif type(value) is not kind:
            raise ConfigError(f"{path} must be {kind.__name__}, got {value!r}")
        values[name] = value
    return cls(**values)


def load_config(path: Path | None) -> Config:
    if path is None:
        return Config()
    return _build(Config, yaml.safe_load(path.read_text(encoding="utf-8")), "")
