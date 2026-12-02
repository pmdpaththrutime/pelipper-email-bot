"""Persistent state (SQLite) and a run lock, both stored in the data directory."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    route      TEXT NOT NULL,
    message_id TEXT NOT NULL,
    status     TEXT NOT NULL,   -- 'forwarded' or 'skipped' (arrived before the baseline)
    at         REAL NOT NULL,
    PRIMARY KEY (route, message_id)
);
"""


class State:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    # -- meta ---------------------------------------------------------------

    def _get_meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set_meta(self, key: str, value: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def _delete_meta(self, key: str) -> None:
        with self._db:
            self._db.execute("DELETE FROM meta WHERE key = ?", (key,))

    # -- baseline: only emails received at/after this moment are forwarded ----

    def baseline(self, route: str, now: datetime, *, create: bool = True) -> datetime | None:
        """Return the route's baseline, creating it as ``now`` on the first run.

        With ``create=False`` (dry runs) nothing is written and None is returned if unset.
        """
        key = f"baseline:{route}"
        stored = self._get_meta(key)
        if stored is not None:
            return datetime.fromtimestamp(float(stored), UTC)
        if not create:
            return None
        self._set_meta(key, str(now.timestamp()))
        return now

    # -- per-message dedupe ---------------------------------------------------

    def status(self, route: str, message_id: str) -> str | None:
        row = self._db.execute(
            "SELECT status FROM messages WHERE route = ? AND message_id = ?", (route, message_id)
        ).fetchone()
        return row[0] if row else None

    def mark(self, route: str, message_id: str, status: str, now: datetime) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO messages (route, message_id, status, at) VALUES (?, ?, ?, ?)",
                (route, message_id, status, now.timestamp()),
            )

    # -- rate-limited "the bot is broken" notices -----------------------------

    def should_notify_failure(self, route: str, now: datetime, cooldown_seconds: float) -> bool:
        """True (and records it) if no failure notice was sent for this route within the cooldown."""
        key = f"failure_notice:{route}"
        last = self._get_meta(key)
        if last is not None and now.timestamp() - float(last) < cooldown_seconds:
            return False
        self._set_meta(key, str(now.timestamp()))
        return True

    def clear_failure_notice(self, route: str) -> None:
        self._delete_meta(f"failure_notice:{route}")


@contextmanager
def run_lock(path: Path, stale_after_seconds: float = 600) -> Iterator[bool]:
    """Best-effort guard against overlapping runs (Disco's cron overlap behavior is undocumented).

    Yields True if this process holds the lock, False if another run is still active.
    A lock older than ``stale_after_seconds`` is assumed to belong to a killed run and is taken over.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd: int | None = None
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                age = time.time() - path.stat().st_mtime
            except FileNotFoundError:
                continue  # released between our two calls; try again
            if age < stale_after_seconds:
                yield False
                return
            path.unlink(missing_ok=True)

    if fd is None:
        yield False
        return
    try:
        yield True
    finally:
        os.close(fd)
        path.unlink(missing_ok=True)
