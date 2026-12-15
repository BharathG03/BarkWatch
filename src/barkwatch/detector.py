"""Scores audio frames for dog sounds, and decides when barking is confirmed."""

from __future__ import annotations

from collections import deque
from pathlib import Path

import numpy as np
import onnxruntime as ort

from .config import DetectorConfig

MODEL_PATH = Path(__file__).parent / "assets" / "yamnet.onnx"

# AudioSet indexes: Dog, Bark, Yip, Howl, Bow-wow, Growling. A real bark often
# lands in a sibling class, so the dog score is the highest of these.
DOG_CLASSES = [69, 70, 71, 72, 73, 74]


class Detector:
    def __init__(self, model_path: Path = MODEL_PATH) -> None:
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1  # runs all day; one core is plenty
        self._session = ort.InferenceSession(
            str(model_path), options, providers=["CPUExecutionProvider"]
        )
        self._input = self._session.get_inputs()[0].name

    def score(self, frame: np.ndarray) -> float:
        """The combined dog score, 0 to 1, for one frame of audio."""
        scores = self._session.run(None, {self._input: frame})[0][0]
        return float(scores[DOG_CLASSES].max())


class BarkGate:
    """Ignores isolated blips: needs several barking frames close together."""

    def __init__(self, config: DetectorConfig) -> None:
        self._config = config
        self._recent: deque[bool] = deque(maxlen=config.window_frames)

    def push(self, score: float) -> bool:
        self._recent.append(score >= self._config.threshold)
        return sum(self._recent) >= self._config.trigger_frames
