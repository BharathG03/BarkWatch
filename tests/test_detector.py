import numpy as np

from barkwatch.audio import FRAME_SAMPLES, HOP_SAMPLES, Framer
from barkwatch.config import DetectorConfig
from barkwatch.detector import BarkGate, Detector
from barkwatch.replay import Clip, evaluate


def test_framer_gives_same_frames_for_any_chunk_size():
    audio = np.arange(FRAME_SAMPLES + 3 * HOP_SAMPLES, dtype=np.float32)
    whole = Framer().push(audio)
    framer = Framer()
    pieces = [f for i in range(0, len(audio), 999) for f in framer.push(audio[i : i + 999])]
    assert len(whole) == 4
    np.testing.assert_array_equal(whole, pieces)
    assert whole[1][0] == HOP_SAMPLES


def test_silence_is_not_a_dog():
    assert Detector().score(np.zeros(FRAME_SAMPLES, dtype=np.float32)) < 0.1


def test_gate_counts_recent_frames():
    gate = BarkGate(DetectorConfig(threshold=0.3, trigger_frames=2, window_frames=5))
    assert [gate.push(s) for s in [0.9, 0, 0, 0, 0, 0.9, 0, 0.3]] == [False] * 7 + [True]


def test_evaluate_counts(tmp_path):
    scored = [
        (Clip(tmp_path, "dog", True), [0.9, 0.9]),
        (Clip(tmp_path, "dog", True), [0.1, 0.9]),
        (Clip(tmp_path, "cat", False), [0.9, 0.9]),
        (Clip(tmp_path, "rain", False), [0.0, 0.0]),
    ]
    r = evaluate(scored, DetectorConfig(threshold=0.3, trigger_frames=2))
    assert (r.precision, r.recall, r.false_alarms) == (0.5, 0.5, {"cat": 1})
