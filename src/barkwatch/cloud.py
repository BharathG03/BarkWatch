"""Copies clips to a private S3 bucket and makes short-lived links to them."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from .config import StorageConfig
from .store import Store

log = logging.getLogger(__name__)

LINK_SECONDS = 3600


class Cloud:
    """Object layout: episodes/ID/{clip.mp4,thumbnail.jpg}, parts/ID/*.ts, index.json."""

    def __init__(self, config: StorageConfig, store: Store) -> None:
        self._config = config
        self._store = store
        session = boto3.Session(
            profile_name=config.aws_profile or None, region_name=config.region or None
        )
        options = BotoConfig(
            signature_version="s3v4",
            connect_timeout=10,
            read_timeout=60,
            retries={"max_attempts": 3, "mode": "standard"},
        )
        self._s3 = session.client("s3", config=options)

    def _put(self, path: Path, key: str, content_type: str) -> None:
        self._s3.upload_file(
            str(path), self._config.bucket, key, ExtraArgs={"ContentType": content_type}
        )

    def upload_part(self, episode_id: str, part: Path) -> None:
        """Save a minute of an unfinished episode, in case the power goes out."""
        self._put(part, f"parts/{episode_id}/{part.name}", "video/mp2t")
        uploaded = self._parts(episode_id)
        self._store.set_state(f"parts:{episode_id}", json.dumps([*uploaded, part.name]))

    def _parts(self, episode_id: str) -> list[str]:
        return json.loads(self._store.get_state(f"parts:{episode_id}") or "[]")

    def _delete_parts(self, episode_id: str) -> None:
        for name in self._parts(episode_id):
            self._s3.delete_object(Bucket=self._config.bucket, Key=f"parts/{episode_id}/{name}")
        self._store.clear_state(f"parts:{episode_id}")

    def upload_pending(self) -> None:
        """Upload every finished clip that is not in S3 yet, oldest first."""
        pending = [e for e in self._store.episodes("ready") if e["local"] and not e["uploaded"]]
        for episode in reversed(pending):
            episode_id = episode["id"]
            prefix = f"episodes/{episode_id}"
            self._put(self._store.clip(episode_id), f"{prefix}/clip.mp4", "video/mp4")
            self._put(self._store.thumbnail(episode_id), f"{prefix}/thumbnail.jpg", "image/jpeg")
            self._store.update(episode_id, uploaded=1)
            self._delete_parts(episode_id)
            log.info("uploaded %s", episode_id)
        if pending:
            self.write_index()

    def write_index(self) -> None:
        """A plain list of clips, so the bucket makes sense without this computer."""
        episodes = [e for e in self._store.episodes("ready") if e["uploaded"]]
        self._s3.put_object(
            Bucket=self._config.bucket,
            Key="index.json",
            Body=json.dumps({"episodes": episodes}, indent=1).encode(),
            ContentType="application/json",
        )

    def link(self, episode_id: str, name: str) -> str:
        return self._s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": self._config.bucket, "Key": f"episodes/{episode_id}/{name}"},
            ExpiresIn=LINK_SECONDS,
        )

    def delete(self, episode_id: str) -> None:
        for name in ("clip.mp4", "thumbnail.jpg"):
            self._s3.delete_object(Bucket=self._config.bucket, Key=f"episodes/{episode_id}/{name}")
        self._delete_parts(episode_id)

    def create_bucket(self) -> None:
        """One-time setup. Needs broader AWS rights than the detector should have."""
        bucket, region = self._config.bucket, self._s3.meta.region_name
        where = {}
        if region != "us-east-1":
            where = {"CreateBucketConfiguration": {"LocationConstraint": region}}
        try:
            self._s3.create_bucket(Bucket=bucket, **where)
        except ClientError as e:
            if e.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                raise
        blocked = ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy")
        self._s3.put_public_access_block(
            Bucket=bucket,
            PublicAccessBlockConfiguration=dict.fromkeys((*blocked, "RestrictPublicBuckets"), True),
        )

        def expire(prefix: str, days: int) -> dict:
            return {
                "ID": f"expire-{prefix.strip('/')}",
                "Filter": {"Prefix": prefix},
                "Status": "Enabled",
                "Expiration": {"Days": days},
                "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
            }

        keep = self._config.keep_days
        self._s3.put_bucket_lifecycle_configuration(
            Bucket=bucket,
            LifecycleConfiguration={"Rules": [expire("episodes/", keep), expire("parts/", keep)]},
        )

    def user_policy(self) -> str:
        """The only rights the detector's own AWS user needs."""
        statement = {
            "Effect": "Allow",
            "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
            "Resource": f"arn:aws:s3:::{self._config.bucket}/*",
        }
        return json.dumps({"Version": "2012-10-17", "Statement": [statement]}, indent=2)
