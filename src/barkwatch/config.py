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
    trigger_frames: int = 2
    """An episode opens when this many of the last `window_frames` are barking."""
    window_frames: int = 5


@dataclass
class Config:
    detector: DetectorConfig = field(default_factory=DetectorConfig)

    def __post_init__(self) -> None:
        d = self.detector
        if not 0 < d.threshold < 1:
            raise ConfigError("detector.threshold must be between 0 and 1")
        if not 1 <= d.trigger_frames <= d.window_frames:
            raise ConfigError("detector.trigger_frames must be from 1 to window_frames")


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
        if type(value) is not kind:
            raise ConfigError(f"{path} must be {kind.__name__}, got {value!r}")
        values[name] = value
    return cls(**values)


def load_config(path: Path | None) -> Config:
    if path is None:
        return Config()
    return _build(Config, yaml.safe_load(path.read_text(encoding="utf-8")), "")
