import json
import urllib.request
from datetime import timedelta

import boto3
import pytest
from moto import mock_aws

from barkwatch.cloud import Cloud
from barkwatch.config import Config, NotifyConfig, StorageConfig
from barkwatch.store import Store, utc_now
from barkwatch.upkeep import Upkeep, free_space


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def add(store, days_ago=0.0, size=1000, **values):
    episode_id = store.create(utc_now() - timedelta(days=days_ago))
    store.directory(episode_id).mkdir(parents=True)
    store.clip(episode_id).write_bytes(b"v" * size)
    store.thumbnail(episode_id).write_bytes(b"t")
    store.update(episode_id, **{"status": "ready", "size": size} | values)
    return episode_id


@pytest.fixture
def cloud(store, monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        cloud = Cloud(StorageConfig(bucket="dog", region="us-west-2"), store)
        cloud.create_bucket()
        yield cloud


def keys():
    listing = boto3.client("s3", region_name="us-west-2").list_objects_v2(Bucket="dog")
    return {o["Key"] for o in listing.get("Contents", [])}


def test_upload_replaces_parts_and_writes_index(store, cloud):
    episode_id = add(store)
    part = store.directory(episode_id) / "part-000.ts"
    part.write_bytes(b"p")
    cloud.upload_part(episode_id, part)
    assert keys() == {f"parts/{episode_id}/part-000.ts"}
    cloud.upload_pending()
    prefix = f"episodes/{episode_id}"
    assert keys() == {f"{prefix}/clip.mp4", f"{prefix}/thumbnail.jpg", "index.json"}
    assert store.get(episode_id)["uploaded"] == 1
    assert "X-Amz-Expires=3600" in cloud.link(episode_id, "clip.mp4")
    cloud.delete(episode_id)
    assert keys() == {"index.json"}


def test_bucket_is_private_and_expires(cloud):
    cloud.create_bucket()  # safe to repeat
    s3 = boto3.client("s3", region_name="us-west-2")
    block = s3.get_public_access_block(Bucket="dog")["PublicAccessBlockConfiguration"]
    assert all(block.values()) and len(block) == 4
    rules = s3.get_bucket_lifecycle_configuration(Bucket="dog")["Rules"]
    assert {r["Filter"]["Prefix"]: r["Expiration"]["Days"] for r in rules} == {
        "episodes/": 30,
        "parts/": 30,
    }
    assert "ListBucket" not in json.dumps(json.loads(cloud.user_policy()))


def test_old_clips_are_removed(store):
    expired = add(store, days_ago=31, uploaded=1)
    in_cloud = add(store, days_ago=5, uploaded=1)
    only_copy = add(store, days_ago=5)
    free_space(Config(), store, utc_now())
    assert store.get(expired) is None
    assert store.get(in_cloud)["local"] == 0 and not store.clip(in_cloud).exists()
    assert store.get(only_copy)["local"] == 1 and store.clip(only_copy).exists()


def test_disk_budget_spares_clips_with_no_other_copy(store):
    only_copy = add(store, days_ago=2)
    in_cloud = add(store, days_ago=1, uploaded=1)
    newest = add(store)
    busy = store.create(utc_now())
    config = Config(storage=StorageConfig(max_local_gb=2100 / 1e9))
    free_space(config, store, utc_now())
    assert [store.get(e)["local"] for e in (only_copy, in_cloud, newest)] == [1, 0, 1]
    assert store.get(busy)


def test_heartbeat_only_while_audio_arrives(store, monkeypatch):
    pings = []

    class Response:
        def close(self): ...

    monkeypatch.setattr(
        urllib.request, "urlopen", lambda url, timeout: pings.append(url) or Response()
    )
    upkeep = Upkeep(Config(notify=NotifyConfig(heartbeat_url="https://hc.example")), store, None)
    upkeep.run_once()
    store.set_state("last_seen", (utc_now() - timedelta(hours=1)).isoformat())
    upkeep.run_once()
    assert pings == []
    store.set_state("last_seen", utc_now().isoformat())
    upkeep.run_once()
    assert pings == ["https://hc.example"]
