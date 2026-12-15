"""Episode records in SQLite, and the files that belong to each one."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
    id          TEXT PRIMARY KEY,
    started_at  TEXT NOT NULL,              -- UTC, ISO 8601
    duration    REAL NOT NULL DEFAULT 0,    -- seconds from first to last bark
    barks       INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL,              -- recording, processing, ready, failed
    size        INTEGER NOT NULL DEFAULT 0,
    uploaded    INTEGER NOT NULL DEFAULT 0,
    local       INTEGER NOT NULL DEFAULT 1, -- files still on this computer
    label       TEXT                        -- bark, false_alarm, or not reviewed
);
CREATE INDEX IF NOT EXISTS episodes_started ON episodes (started_at);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

COLUMNS = {"duration", "barks", "status", "size", "uploaded", "local", "label"}


def utc_now() -> datetime:
    return datetime.now(UTC)


class Store:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(data_dir / "barkwatch.db", check_same_thread=False, timeout=30)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")  # the app reads while we write
        self._db.executescript(SCHEMA)

    def _run(self, sql: str, *values: Any) -> list[dict[str, Any]]:
        with self._lock, self._db:
            return [dict(row) for row in self._db.execute(sql, values).fetchall()]

    def directory(self, episode_id: str) -> Path:
        return self.data_dir / "episodes" / episode_id

    def clip(self, episode_id: str) -> Path:
        return self.directory(episode_id) / "clip.mp4"

    def thumbnail(self, episode_id: str) -> Path:
        return self.directory(episode_id) / "thumbnail.jpg"

    def create(self, started_at: datetime) -> str:
        started_at = started_at.astimezone(UTC)
        episode_id = started_at.strftime("%Y%m%dT%H%M%S%fZ")
        self._run(
            "INSERT INTO episodes (id, started_at, status) VALUES (?, ?, 'recording')",
            episode_id,
            started_at.isoformat(timespec="milliseconds"),
        )
        return episode_id

    def update(self, episode_id: str, **values: Any) -> None:
        if not values or not values.keys() <= COLUMNS:
            raise ValueError(f"cannot update {sorted(values)}")
        assignments = ", ".join(f"{name} = ?" for name in values)
        self._run(f"UPDATE episodes SET {assignments} WHERE id = ?", *values.values(), episode_id)

    def get(self, episode_id: str) -> dict[str, Any] | None:
        rows = self._run("SELECT * FROM episodes WHERE id = ?", episode_id)
        return rows[0] if rows else None

    def episodes(self, status: str | None = None) -> list[dict[str, Any]]:
        """Newest first."""
        return self._run(
            "SELECT * FROM episodes WHERE ? IS NULL OR status = ? ORDER BY started_at DESC",
            status,
            status,
        )

    def remove(self, episode_id: str) -> None:
        self._run("DELETE FROM episodes WHERE id = ?", episode_id)

    def set_state(self, key: str, value: str) -> None:
        self._run("INSERT OR REPLACE INTO state VALUES (?, ?)", key, value)

    def get_state(self, key: str) -> str | None:
        rows = self._run("SELECT value FROM state WHERE key = ?", key)
        return rows[0]["value"] if rows else None

    def clear_state(self, key: str) -> None:
        self._run("DELETE FROM state WHERE key = ?", key)

    def close(self) -> None:
        self._db.close()
