"""Decoding audio with ffmpeg and cutting it into model-sized frames."""

from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg
import numpy as np

SAMPLE_RATE = 16_000
FRAME_SAMPLES = 15_600  # 0.975 s, fixed by YAMNet
HOP_SAMPLES = 7_680  # 0.48 s
HOP_SECONDS = HOP_SAMPLES / SAMPLE_RATE


def ffmpeg_path() -> str:
    """The bundled ffmpeg, or the one named by IMAGEIO_FFMPEG_EXE."""
    return imageio_ffmpeg.get_ffmpeg_exe()


def pcm_to_float(data: bytes) -> np.ndarray:
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768


def decode(path: Path | str) -> np.ndarray:
    """Decode any audio or video file or link to 16 kHz mono float samples."""
    result = subprocess.run(
        [ffmpeg_path(), "-v", "error", "-nostdin", "-i", str(path), "-vn"]
        + ["-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
        capture_output=True,
    )
    if result.returncode:
        raise RuntimeError(f"could not decode {path}: {result.stderr.decode(errors='replace')}")
    return pcm_to_float(result.stdout)


class Framer:
    """Turns a stream of any-sized chunks into overlapping frames."""

    def __init__(self) -> None:
        self._buffer = np.empty(0, dtype=np.float32)

    def push(self, samples: np.ndarray) -> list[np.ndarray]:
        self._buffer = np.concatenate([self._buffer, samples])
        frames = []
        while len(self._buffer) >= FRAME_SAMPLES:
            frames.append(self._buffer[:FRAME_SAMPLES].copy())
            self._buffer = self._buffer[HOP_SAMPLES:]
        return frames
