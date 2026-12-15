import pytest
from fastapi.testclient import TestClient
from test_runner import make_runner, run  # noqa: F401

from barkwatch.replay import load_labeled
from barkwatch.server import create_app, live_playlist
from barkwatch.store import utc_now

APP = {"X-BarkWatch": "1"}


@pytest.fixture
def recorded(make_runner):  # noqa: F811
    runner = make_runner(40, [(15, 20)])
    store, _ = run(runner)
    app = create_app(runner.config, store, None)
    return TestClient(app, base_url="http://localhost"), store


def test_browse_label_and_delete(recorded):
    client, store = recorded
    (episode,) = client.get("/api/episodes").json()
    url = f"/api/episodes/{episode['id']}"
    assert client.get("/api/status").json()["listening"] is True
    assert client.get(f"{url}/thumbnail.jpg").headers["content-type"] == "image/jpeg"
    part = client.get(f"{url}/clip.mp4", headers={"Range": "bytes=0-99"})
    assert (part.status_code, len(part.content)) == (206, 100)  # iPhones insist on this

    changed = client.put(f"{url}/label", json={"label": "false_alarm"}, headers=APP)
    assert changed.json()["label"] == "false_alarm"
    (sample,) = load_labeled(store.data_dir / "labeled")
    assert not sample.is_dog and sample.path.stat().st_size > 100_000
    client.put(f"{url}/label", json={"label": None}, headers=APP)
    assert load_labeled(store.data_dir / "labeled") == []

    assert client.delete(url, headers=APP).status_code == 204
    assert client.get("/api/episodes").json() == []
    assert not store.directory(episode["id"]).exists()


def test_other_sites_are_refused(recorded):
    client, store = recorded
    (episode,) = store.episodes()
    assert client.delete(f"/api/episodes/{episode['id']}").status_code == 403
    assert client.get("/api/episodes", headers={"Host": "evil.example"}).status_code == 400


def test_only_known_files_are_served(recorded):
    client, store = recorded
    (episode,) = store.episodes()
    assert client.get(f"/api/episodes/{episode['id']}/part-000.ts").status_code == 404
    assert client.get("/api/episodes/..%2F..%2Fbarkwatch.db/clip.mp4").status_code == 404
    assert client.get("/api/live/..%2Fbarkwatch.ts").status_code == 404
    assert client.get("/").status_code == 200


def test_unfinished_episode_cannot_be_deleted(recorded):
    client, store = recorded
    episode_id = store.create(utc_now())
    assert client.delete(f"/api/episodes/{episode_id}", headers=APP).status_code == 409


def test_live_playlist(recorded):
    client, store = recorded
    lines = client.get("/api/live.m3u8").text.splitlines()
    segments = [x for x in lines if x.endswith(".ts")]
    assert len(segments) == 5
    assert lines[3] == f"#EXT-X-MEDIA-SEQUENCE:{int(segments[0][5:13])}"
    assert client.get(f"/api/{segments[-1]}").status_code == 200
    assert live_playlist(store.data_dir / "nowhere") is None
