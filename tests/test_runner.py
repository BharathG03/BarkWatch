import wave

import imageio_ffmpeg
import numpy as np
import pytest

from barkwatch.audio import SAMPLE_RATE, decode
from barkwatch.config import CaptureConfig, Config, EpisodeConfig
from barkwatch.runner import Listener, Runner
from barkwatch.store import Store, utc_now


class LoudnessDetector:
    """Calls any loud frame a dog, so tests need no recordings of real dogs."""

    def score(self, frame):
        return 0.9 if np.abs(frame).max() > 0.1 else 0.0


class Log(Listener):
    def __init__(self):
        self.events = []

    def opened(self, episode_id, started_at):
        self.events.append("opened")

    def capped(self, episode_id):
        self.events.append("capped")

    def closed(self, episode_id, duration, barks):
        self.events.append("closed")


@pytest.fixture
def make_runner(tmp_path):
    def make(seconds, loud, **episode):
        """A runner whose input is `seconds` long and loud in the given spans."""
        t = np.arange(seconds * SAMPLE_RATE) / SAMPLE_RATE
        on = np.zeros(len(t), dtype=bool)
        for start, end in loud:
            on |= (t >= start) & (t < end)
        sound = (np.sin(2 * np.pi * 500 * t) * on * 16000).astype("<i2")
        with wave.open(str(tmp_path / "in.wav"), "wb") as f:
            f.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
            f.writeframes(sound.tobytes())
        picture = ["-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=15:duration={seconds}"]
        config = Config(
            data_dir=str(tmp_path / "data"),
            capture=CaptureConfig(
                input_args=[*picture, "-i", str(tmp_path / "in.wav")], height=180
            ),
            episode=EpisodeConfig(**episode),
        )
        return Runner(config, Store(config.data_path), Log(), detector=LoudnessDetector())

    return make


def run(runner):
    runner.run_once()
    runner.close()
    return runner.store, runner.listener.events


def duration(path):
    return imageio_ffmpeg.count_frames_and_secs(str(path))[1]


def test_two_episodes_become_two_clips(make_runner):
    store, events = run(make_runner(100, [(20, 30), (60, 65)]))
    assert events == ["opened", "closed"] * 2
    second, first = store.episodes("ready")
    assert first["duration"] == pytest.approx(10, abs=1.5)
    clip = store.clip(first["id"])
    assert 22 < duration(clip) < 28  # pre-roll, 10 s of barking and the tail
    assert np.abs(decode(clip)[: 8 * SAMPLE_RATE]).max() < 0.01
    assert sorted(p.name for p in clip.parent.iterdir()) == ["clip.mp4", "thumbnail.jpg"]
    assert duration(store.clip(second["id"])) < duration(clip)


def test_long_episode_is_capped(make_runner):
    store, events = run(make_runner(120, [(10, 90)], max_seconds=30, part_seconds=10))
    assert events == ["opened", "capped", "closed"]
    (episode,) = store.episodes()
    assert episode["duration"] == pytest.approx(80, abs=1.5)
    assert 38 < duration(store.clip(episode["id"])) < 44


def test_input_ending_mid_episode_still_saves_the_clip(make_runner):
    store, events = run(make_runner(30, [(20, 30)]))
    assert events == ["opened", "closed"]
    assert 18 < duration(store.clip(store.episodes("ready")[0]["id"])) < 22


def test_quiet_input_saves_nothing(make_runner):
    store, events = run(make_runner(30, []))
    assert (store.episodes(), events) == ([], [])
    assert store.get_state("last_seen")


def test_crash_recovery(make_runner):
    runner = make_runner(30, [(10, 20)])
    runner._build_clip = lambda *args: None  # as if the power went out first
    store, _ = run(runner)
    (episode,) = store.episodes("processing")
    empty = store.create(utc_now())

    restarted = make_runner(30, [])
    restarted.recover()
    restarted.close()
    assert store.get(episode["id"])["status"] == "ready"
    assert duration(store.clip(episode["id"])) > 15
    assert store.get(empty)["status"] == "failed"
