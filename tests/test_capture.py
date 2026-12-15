import subprocess
from collections import Counter

import imageio_ffmpeg
import numpy as np
import pytest

from barkwatch.audio import SAMPLE_RATE, decode, ffmpeg_path
from barkwatch.capture import Capture, CaptureError, input_args
from barkwatch.clips import ClipWriter, join_parts, make_thumbnail
from barkwatch.config import CaptureConfig, ConfigError, EpisodeConfig


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    """40 s of test pattern; the sound is a beep from 20 s to 21 s."""
    path = tmp_path_factory.mktemp("input") / "input.mkv"
    subprocess.run(
        [ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30"]
        + ["-f", "lavfi", "-i", "sine=1000:sample_rate=48000", "-t", "40"]
        + ["-af", "volume='between(t,20,21)':eval=frame", "-preset", "ultrafast", str(path)],
        check=True,
    )
    return path


def config_for(path):
    return CaptureConfig(input_args=["-i", str(path)], height=180)


def test_clip_has_preroll_and_stays_in_sync(video, tmp_path):
    parts = Counter()
    writer = ClipWriter(
        EpisodeConfig(pre_roll_seconds=5, part_seconds=6),
        on_part=lambda recording, part: parts.update([part.name]),
    )
    capture = Capture(config_for(video), tmp_path / "live")
    samples, recording, finished = 0, None, []
    while (chunk := capture.read()) is not None:
        samples += len(chunk)
        time = samples / SAMPLE_RATE
        for segment in capture.new_segments():
            writer.add(segment)
        if recording is None and time >= 20:
            recording = writer.begin(tmp_path / "episode", 20)
        if time >= 30 and recording.end is None:
            writer.end(recording, 30)
        finished += writer.take_finished()
    for segment in capture.new_segments():
        writer.add(segment)
    finished += writer.take_finished()
    capture.stop()

    assert finished == [recording]
    assert samples / SAMPLE_RATE == pytest.approx(40, abs=0.2)
    assert len(recording.parts) >= 2
    assert parts == Counter(p.name for p in recording.parts[:-1])

    clip, thumbnail = tmp_path / "clip.mp4", tmp_path / "thumb.jpg"
    join_parts(recording.parts, clip, recording.end - recording.first)
    make_thumbnail(clip, thumbnail, at=99)
    assert thumbnail.stat().st_size > 1000

    _, seconds = imageio_ffmpeg.count_frames_and_secs(str(clip))
    assert seconds == pytest.approx(30 - recording.first, abs=0.3)
    loud = np.flatnonzero(np.abs(decode(clip)) > 0.02) / SAMPLE_RATE
    assert recording.first + loud[0] == pytest.approx(20, abs=0.15)
    assert recording.first <= 15
    data = clip.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")
    assert len(list((tmp_path / "live").glob("*.ts"))) < 12


def test_missing_input_is_reported(tmp_path):
    capture = Capture(config_for(tmp_path / "nothing.mkv"), tmp_path / "live")
    with pytest.raises(CaptureError, match="nothing.mkv"):
        capture.read()
    capture.stop()


def test_device_arguments_per_platform():
    config = CaptureConfig(video_device="Cam", audio_device="Mic")
    assert input_args(config, "darwin")[-1] == "Cam:Mic"
    assert input_args(config, "win32")[-1] == "video=Cam:audio=Mic"
    assert input_args(config, "linux").count("-i") == 2
    with pytest.raises(ConfigError):
        input_args(CaptureConfig())
