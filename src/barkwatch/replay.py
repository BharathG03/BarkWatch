"""Runs labeled recordings through the detector and reports its accuracy."""

from __future__ import annotations

import csv
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from .audio import Framer, decode
from .config import DetectorConfig
from .detector import BarkGate, Detector

THRESHOLDS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8)


@dataclass
class Clip:
    path: Path
    category: str
    is_dog: bool


@dataclass
class Result:
    threshold: float
    true_positives: int
    false_positives: int
    false_negatives: int
    false_alarms: Counter[str]

    @property
    def precision(self) -> float:
        flagged = self.true_positives + self.false_positives
        return self.true_positives / flagged if flagged else 0.0

    @property
    def recall(self) -> float:
        dogs = self.true_positives + self.false_negatives
        return self.true_positives / dogs if dogs else 0.0


def load_esc50(root: Path) -> list[Clip]:
    with (root / "meta" / "esc50.csv").open(newline="") as f:
        return [
            Clip(root / "audio" / r["filename"], r["category"], r["category"] == "dog")
            for r in csv.DictReader(f)
        ]


def load_urbansound8k(root: Path) -> list[Clip]:
    with (root / "metadata" / "UrbanSound8K.csv").open(newline="") as f:
        return [
            Clip(
                root / "audio" / f"fold{r['fold']}" / r["slice_file_name"],
                r["class"],
                r["class"] == "dog_bark",
            )
            for r in csv.DictReader(f)
        ]


def load_labeled(root: Path) -> list[Clip]:
    """Clips reviewed in the app: the best test of your own dog and room."""
    return [
        Clip(path, path.parent.name, path.parent.name == "bark")
        for path in sorted(root.glob("*/*.wav"))
    ]


def score_clips(clips: Iterable[Clip], detector: Detector) -> list[tuple[Clip, list[float]]]:
    return [(c, [detector.score(f) for f in Framer().push(decode(c.path))]) for c in clips]


def evaluate(scored: list[tuple[Clip, list[float]]], config: DetectorConfig) -> Result:
    """Count a clip as flagged if the gate confirms barking anywhere in it."""
    tp = fp = fn = 0
    false_alarms: Counter[str] = Counter()
    for clip, scores in scored:
        gate = BarkGate(config)
        flagged = any([gate.push(s) for s in scores])
        if clip.is_dog:
            tp += flagged
            fn += not flagged
        elif flagged:
            fp += 1
            false_alarms[clip.category] += 1
    return Result(config.threshold, tp, fp, fn, false_alarms)


def report(scored: list[tuple[Clip, list[float]]], config: DetectorConfig) -> str:
    dogs = sum(c.is_dog for c, _ in scored)
    lines = [
        f"{len(scored)} clips, {dogs} with dogs; "
        f"{config.trigger_frames} of {config.window_frames} frames to trigger",
        "",
        "threshold  precision  recall  false alarms",
    ]
    for threshold in THRESHOLDS:
        r = evaluate(scored, replace(config, threshold=threshold))
        top = ", ".join(f"{name} {n}" for name, n in r.false_alarms.most_common(4))
        lines.append(
            f"{threshold:9.1f}  {r.precision:9.1%}  {r.recall:6.1%}  {r.false_positives:4d}  {top}"
        )
    return "\n".join(lines)
