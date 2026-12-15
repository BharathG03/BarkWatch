from pathlib import Path

import pytest

from barkwatch.config import Config, ConfigError, load_config


def load(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text)
    return load_config(path)


def test_empty_file_gives_defaults(tmp_path):
    assert load(tmp_path, "") == Config()


def test_override(tmp_path):
    assert load(tmp_path, "detector: {threshold: 0.5}").detector.threshold == 0.5


@pytest.mark.parametrize(
    "text",
    [
        "detector: {treshold: 0.5}",
        "detector: {threshold: high}",
        "detector: {threshold: 2}",
        "detector: {trigger_frames: 99}",
        "detector: 5",
    ],
)
def test_mistakes_are_reported(tmp_path, text):
    with pytest.raises(ConfigError, match="detector"):
        load(tmp_path, text)


def test_example_file_is_valid():
    example = Path(__file__).parent.parent / "config.example.yaml"
    config = load_config(example)
    assert config.detector == Config().detector
    assert config.episode == Config().episode
