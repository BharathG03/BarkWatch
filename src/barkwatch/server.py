"""The phone app and its API.

There is no sign-in: the server listens on this computer only, and Tailscale
decides which devices can reach it.
"""

from __future__ import annotations

import csv
import logging
import shutil
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .capture import SEGMENT_SECONDS
from .cloud import Cloud
from .config import Config
from .labels import forget_sample, save_sample
from .push import WebPushSender
from .store import Store, utc_now
from .upkeep import is_listening

log = logging.getLogger(__name__)

WEB = Path(__file__).parent / "web"
LIVE_SEGMENTS = 5
FILES = {"clip.mp4": "video/mp4", "thumbnail.jpg": "image/jpeg"}


class Label(BaseModel):
    label: Literal["bark", "false_alarm"] | None


class PushKeys(BaseModel):
    p256dh: str
    auth: str


class Subscription(BaseModel):
    endpoint: str = Field(pattern="^https://", max_length=2000)
    keys: PushKeys


def from_app(x_barkwatch: str = Header("")) -> None:
    """Other websites cannot send this header, so they cannot change anything."""
    if not x_barkwatch:
        raise HTTPException(403, "missing X-BarkWatch header")


def live_playlist(directory: Path) -> str | None:
    """An HLS playlist of the newest segments the capture has written."""
    try:
        rows = list(csv.reader((directory / "segments.csv").read_text().splitlines()))
    except OSError:
        return None
    rows = [r for r in rows if len(r) == 3 and (directory / r[0]).exists()][-LIVE_SEGMENTS:]
    if not rows:
        return None
    longest = max(float(end) - float(start) for _, start, end in rows)
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{max(SEGMENT_SECONDS, round(longest))}",
        f"#EXT-X-MEDIA-SEQUENCE:{int(Path(rows[0][0]).stem)}",
    ]
    for name, start, end in rows:
        lines += [f"#EXTINF:{float(end) - float(start):.3f},", f"live/{name}"]
    return "\n".join(lines) + "\n"


def create_app(
    config: Config, store: Store, cloud: Cloud | None, push: WebPushSender | None = None
) -> FastAPI:
    app = FastAPI(title="BarkWatch", docs_url=None, redoc_url=None, openapi_url=None)
    hosts = ["localhost", "127.0.0.1"]
    if config.notify.app_url:
        hosts.append(urlparse(config.notify.app_url).hostname or "")
    # Refusing unknown host names stops other websites from reading the API.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    live = store.data_dir / "live"

    def find(episode_id: str) -> dict[str, Any]:
        episode = store.get(episode_id)
        if episode is None:
            raise HTTPException(404, "no such episode")
        return episode

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        return {
            "listening": is_listening(store, utc_now()),
            "last_seen": store.get_state("last_seen"),
        }

    @app.get("/api/episodes")
    def episodes() -> list[dict[str, Any]]:
        return store.episodes()

    @app.get("/api/episodes/{episode_id}/{name}")
    def file(episode_id: str, name: str) -> Response:
        episode = find(episode_id)
        if name not in FILES:
            raise HTTPException(404)
        path = store.directory(episode_id) / name
        if path.exists():
            return FileResponse(path, media_type=FILES[name])
        if cloud and episode["uploaded"]:
            return RedirectResponse(cloud.link(episode_id, name), 307)
        raise HTTPException(404, "this clip is not available")

    @app.put("/api/episodes/{episode_id}/label", dependencies=[Depends(from_app)])
    def label(episode_id: str, body: Label, tasks: BackgroundTasks) -> dict[str, Any]:
        episode = find(episode_id)
        if episode["status"] != "ready":
            raise HTTPException(409, "this clip is not ready yet")
        store.update(episode_id, label=body.label)
        source = str(store.clip(episode_id))
        if not episode["local"] and cloud:
            source = cloud.link(episode_id, "clip.mp4")
        tasks.add_task(save_sample, store.data_dir, episode_id, body.label, source)
        return find(episode_id)

    @app.delete("/api/episodes/{episode_id}", dependencies=[Depends(from_app)], status_code=204)
    def delete(episode_id: str) -> None:
        episode = find(episode_id)
        if episode["status"] in ("recording", "processing"):
            raise HTTPException(409, "this clip is still being made")
        if cloud:
            try:
                cloud.delete(episode_id)
            except Exception as e:
                log.warning("could not delete %s from S3: %s", episode_id, e)
                raise HTTPException(502, "could not reach S3; nothing was deleted") from e
        shutil.rmtree(store.directory(episode_id), ignore_errors=True)
        forget_sample(store.data_dir, episode_id)
        store.remove(episode_id)

    @app.get("/api/push")
    def push_key() -> dict[str, str | None]:
        return {"key": push.public_key if push else None}

    if push:

        @app.put("/api/push", dependencies=[Depends(from_app)], status_code=204)
        def subscribe(body: Subscription) -> None:
            push.subscribe(body.model_dump())

        @app.delete("/api/push", dependencies=[Depends(from_app)], status_code=204)
        def unsubscribe(body: Subscription) -> None:
            push.unsubscribe(body.endpoint)

    @app.get("/api/live.m3u8")
    def playlist() -> Response:
        text = live_playlist(live) if is_listening(store, utc_now()) else None
        if text is None:
            raise HTTPException(404, "the camera is not running")
        return Response(
            text, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-store"}
        )

    @app.get("/api/live/{index}.ts")
    def segment(index: str) -> Response:
        path = live / f"{index}.ts"
        if not index.isdigit() or not path.exists():
            raise HTTPException(404)
        return FileResponse(path, media_type="video/mp2t")

    app.mount("/", StaticFiles(directory=WEB, html=True))
    return app
