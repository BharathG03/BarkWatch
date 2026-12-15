from barkwatch.audio import HOP_SECONDS
from barkwatch.config import DetectorConfig, EpisodeConfig
from barkwatch.episodes import Capped, Closed, EpisodeManager, Opened


def run(barking, seconds, **episode):
    """Feed a synthetic score stream; `barking(t)` says if the dog barks at t."""
    manager = EpisodeManager(DetectorConfig(), EpisodeConfig(**episode))
    events = []
    for i in range(int(seconds / HOP_SECONDS)):
        t = i * HOP_SECONDS
        events += manager.push(t, 0.9 if barking(t) else 0.0)
    return events


def kinds(events):
    return [type(e) for e in events]


def test_lone_yip_is_ignored():
    # One yip fills up to three overlapping frames.
    assert run(lambda t: 5 <= t < 6.4, 60) == []


def test_episode_starts_at_the_first_bark():
    events = run(lambda t: 10 <= t < 11 or 13 <= t < 14, 60)
    assert kinds(events) == [Opened, Closed]
    assert 10 <= events[0].start < 10.5
    assert events[1].barks == 2


def test_ten_minutes_nonstop_is_one_episode():
    events = run(lambda t: 10 <= t < 610, 700)
    assert kinds(events) == [Opened, Closed]
    assert 599 < events[1].last_bark - events[1].start < 601
    assert events[1].barks == 1


def test_gaps_shorter_than_quiet_time_stay_in_one_episode():
    events = run(lambda t: t < 100 and t % 12 < 2, 200)
    assert kinds(events) == [Opened, Closed]
    assert events[1].barks == 9


def test_two_episodes_close_together():
    events = run(lambda t: 10 <= t < 13 or 35 <= t < 38, 100)
    assert kinds(events) == [Opened, Closed, Opened, Closed]


def test_cap_fires_once_and_recording_resumes_after_quiet():
    events = run(lambda t: t < 200 or 230 <= t < 240, 300, max_seconds=60)
    assert kinds(events) == [Opened, Capped, Closed, Opened, Closed]
    assert 60 <= events[1].time < 61.5
    assert events[2].last_bark > 199


def test_finish_closes_an_open_episode():
    manager = EpisodeManager(DetectorConfig(), EpisodeConfig())
    assert manager.finish() == []
    for i in range(4):
        manager.push(i * HOP_SECONDS, 0.9)
    assert kinds(manager.finish()) == [Closed]
