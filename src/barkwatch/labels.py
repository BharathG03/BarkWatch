"""Keeps the sound of reviewed clips, to measure and tune the detector later."""

from __future__ import annotations

import logging
import wave
from pathlib import Path

import numpy as np

from .audio import SAMPLE_RATE, decode

log = logging.getLogger(__name__)

LABELS = ("bark", "false_alarm")


def forget_sample(data_dir: Path, episode_id: str) -> None:
    for label in LABELS:
        (data_dir / "labeled" / label / f"{episode_id}.wav").unlink(missing_ok=True)


def save_sample(data_dir: Path, episode_id: str, label: str | None, source: str) -> None:
    """File the clip's sound under its label, replacing any earlier one."""
    forget_sample(data_dir, episode_id)
    if label is None:
        return
    try:
        samples = decode(source)
    except RuntimeError as e:
        log.warning("could not save the sound of %s: %s", episode_id, e)
        return
    directory = data_dir / "labeled" / label
    directory.mkdir(parents=True, exist_ok=True)
    with wave.open(str(directory / f"{episode_id}.wav"), "wb") as f:
        f.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        f.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
