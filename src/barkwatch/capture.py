"""The one process that owns the camera and microphone.

A single ffmpeg writes short video segments to disk and streams 16 kHz audio to
the detector, so both share one clock and nothing else opens the devices.
"""

from __future__ import annotations

import csv
import queue
import re
import subprocess
import sys
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .audio import SAMPLE_RATE, ffmpeg_path, pcm_to_float
from .config import CaptureConfig, ConfigError

SEGMENT_SECONDS = 2
CHUNK_BYTES = SAMPLE_RATE // 4 * 2  # a quarter second of 16-bit audio


class CaptureError(RuntimeError):
    """The capture process died or stopped sending audio."""


@dataclass(frozen=True)
class Segment:
    path: Path
    start: float
    end: float


def input_args(config: CaptureConfig, platform: str = sys.platform) -> list[str]:
    if config.input_args:
        return config.input_args
    video, audio = config.video_device, config.audio_device
    if not video or not audio:
        raise ConfigError(
            "set capture.video_device and capture.audio_device (see `barkwatch devices`)"
        )
    mode = ["-framerate", str(config.input_fps), "-video_size", config.input_size]
    buffers = ["-thread_queue_size", "1024"]
    if platform == "darwin":
        return [*buffers, "-f", "avfoundation", *mode, "-i", f"{video}:{audio}"]
    if platform == "win32":
        source = f"video={video}:audio={audio}"
        return [*buffers, "-f", "dshow", "-rtbufsize", "256M", *mode, "-i", source]
    return [*buffers, "-f", "v4l2", *mode, "-i", video, *buffers, "-f", "alsa", "-i", audio]


def list_devices(platform: str = sys.platform) -> str:
    if platform == "darwin":
        args = ["-f", "avfoundation", "-list_devices", "true", "-i", ""]
    elif platform == "win32":
        args = ["-f", "dshow", "-list_devices", "true", "-i", "dummy"]
    else:
        cameras = "\n".join(str(p) for p in sorted(Path("/dev").glob("video*")))
        cards = Path("/proc/asound/cards")
        sound = cards.read_text() if cards.exists() else "none found"
        return f"Cameras:\n{cameras or 'none found'}\n\nSound cards (use hw:NUMBER):\n{sound}"
    result = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostdin", *args], capture_output=True)
    lines = result.stderr.decode("utf-8", errors="replace").splitlines()
    return "\n".join(re.sub(r"^\[.*? @ \w+\] ", "", x) for x in lines if x.startswith("["))


class Capture:
    def __init__(self, config: CaptureConfig, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self._directory = directory
        self._list = directory / "segments.csv"
        self._list_offset = 0
        self._chunks: queue.Queue[bytes | None] = queue.Queue(maxsize=40)
        self._log: deque[str] = deque(maxlen=20)
        self._stopping = False
        source = input_args(config)
        audio = f"{source.count('-i') - 1}:a:0"  # the last input has the sound
        video = f"scale=-2:{config.height},fps={config.fps},format=yuv420p"
        # Both outputs must share one audio filter. With a filter each, ffmpeg
        # deadlocks within seconds on a real camera (seen on macOS, ffmpeg 9.0).
        # async fills gaps from dropped audio, so sample count stays equal to time.
        filters = (
            f"[0:v:0]{video}[video];[{audio}]aresample=async=1:first_pts=0,asplit[clip][detector]"
        )
        self._process = subprocess.Popen(
            [ffmpeg_path(), "-hide_banner", "-v", "warning", "-nostdin", *source]
            + ["-filter_complex", filters, "-map", "[video]", "-map", "[clip]"]
            + ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(config.quality)]
            # no B-frames: they shift segment times, and WebRTC cannot play them
            + ["-bf", "0"]
            + ["-force_key_frames", f"expr:gte(t,n_forced*{SEGMENT_SECONDS})"]
            + ["-c:a", "aac", "-b:a", "96k", "-ac", "1", "-ar", "48000"]
            + ["-f", "segment", "-segment_time", str(SEGMENT_SECONDS)]
            + ["-segment_format", "mpegts", "-segment_list_type", "csv"]
            + ["-segment_list", str(self._list), str(directory / "%08d.ts")]
            + ["-map", "[detector]"]
            + ["-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "pipe:1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        threading.Thread(target=self._read_audio, daemon=True).start()
        self._log_thread = threading.Thread(target=self._read_log, daemon=True)
        self._log_thread.start()

    def _read_audio(self) -> None:
        while data := self._process.stdout.read(CHUNK_BYTES):
            while not self._stopping:
                try:
                    self._chunks.put(data, timeout=1)
                    break
                except queue.Full:
                    continue
        while not self._stopping:
            try:
                return self._chunks.put(None, timeout=1)
            except queue.Full:
                continue

    def _read_log(self) -> None:
        for line in self._process.stderr:
            self._log.append(line.decode("utf-8", errors="replace").rstrip())

    def read(self, timeout: float = 10) -> np.ndarray | None:
        """The next bit of audio, or None once the input has ended."""
        try:
            data = self._chunks.get(timeout=timeout)
        except queue.Empty:
            raise CaptureError(f"no audio for {timeout:g} s\n{self.log()}") from None
        if data is None:
            code = self._process.wait()
            if code:
                self._log_thread.join(timeout=5)
                raise CaptureError(f"ffmpeg exited with code {code}\n{self.log()}")
            return None
        return pcm_to_float(data)

    def log(self) -> str:
        return "\n".join(self._log)

    def new_segments(self) -> list[Segment]:
        """Segments finished since the last call."""
        if not self._list.exists():
            return []
        with self._list.open("rb") as f:
            f.seek(self._list_offset)
            data = f.read()
        data = data[: data.rfind(b"\n") + 1]  # ignore a half-written line
        self._list_offset += len(data)
        return [
            Segment(self._directory / name, float(start), float(end))
            for name, start, end in csv.reader(data.decode().splitlines())
        ]

    def stop(self) -> None:
        self._stopping = True
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
