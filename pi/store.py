"""Lightweight SQLite WAL persistence for VanGogh Box state and event history.

Stores:
- `kv_state`: persisted latched flags (`cochlear`, `in_meeting`, `roger`, `aux_relay`)
  restored on daemon startup before initializing relays, pixels, or the web API.
- `events`: append-only log of meaningful transitions (auto-pruned to keep at most
  `retention_days` (default 30) and `max_rows` (default 10,000)).
"""

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from state import BoxState

OnStoreLog = Callable[[str], None]

PERSISTED_FLAG_KEYS: tuple[str, ...] = (
    "cochlear",
    "in_meeting",
    "roger",
    "aux_relay",
)
_PERSISTED_SET: frozenset[str] = frozenset(PERSISTED_FLAG_KEYS)


@dataclass(frozen=True)
class StoreConfig:
    """Configuration for local SQLite persistence."""

    db_path: str = "/var/lib/vangogh-box/state.db"
    retention_days: int = 30
    max_rows: int = 10_000
    dry_run: bool = False


class StateStore:
    """Thread-safe SQLite WAL store for latched flags and recent event logs."""

    def __init__(
        self,
        config: StoreConfig | None = None,
        on_log: OnStoreLog | None = None,
    ) -> None:
        self.config = config or StoreConfig()
        self.on_log = on_log
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        self.status: str = "disabled"

    def open(self) -> str:
        """Open the SQLite database, create tables, and prune expired rows."""
        if self.config.dry_run:
            self.status = "disabled(env)"
            return self.status
        with self._lock:
            if self._conn is not None:
                return self.status
            try:
                path = Path(self.config.db_path)
                path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(path), check_same_thread=False)
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS kv_state (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts REAL NOT NULL,
                        source TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        meta_json TEXT
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts)"
                )
                conn.commit()
                self._conn = conn
                self.status = f"sqlite({path})"
            except Exception as exc:
                self._conn = None
                self.status = f"disabled({type(exc).__name__})"
                self._log(f"SQLite unavailable at {self.config.db_path}: {exc}")
                return self.status

        pruned = self.prune()
        if pruned > 0:
            self._log(f"Pruned {pruned} old event rows")
        return self.status

    def load_flags(self, state: BoxState) -> dict[str, bool]:
        """Restore persisted flags from `kv_state` into `state`."""
        with self._lock:
            if self._conn is None:
                return {}
            try:
                rows = self._conn.execute("SELECT key, value FROM kv_state").fetchall()
            except Exception as exc:
                self._log(f"Failed loading kv_state: {exc}")
                return {}

        patch: dict[str, bool] = {}
        for key, raw_val in rows:
            if key not in _PERSISTED_SET:
                continue
            try:
                parsed = json.loads(raw_val)
            except Exception:
                continue
            if isinstance(parsed, bool):
                patch[key] = parsed
        return state.apply_flags(patch) if patch else {}

    def save_flags(self, changed: dict[str, bool]) -> None:
        """Persist any changed keys that belong to PERSISTED_FLAG_KEYS."""
        items = [
            (k, json.dumps(bool(v)))
            for k, v in changed.items()
            if k in _PERSISTED_SET
        ]
        if not items:
            return
        now = time.time()
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.executemany(
                    """
                    INSERT INTO kv_state (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    [(k, v, now) for k, v in items],
                )
                self._conn.commit()
            except Exception as exc:
                self._log(f"Failed saving kv_state: {exc}")

    def record_event(
        self,
        source: str,
        kind: str,
        summary: str,
        meta: dict[str, Any] | None = None,
        ts: float | None = None,
    ) -> None:
        """Append a single event row to the `events` log."""
        event_ts = time.time() if ts is None else ts
        meta_json = json.dumps(meta) if meta is not None else None
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.execute(
                    """
                    INSERT INTO events (ts, source, kind, summary, meta_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (event_ts, source, kind, summary, meta_json),
                )
                self._conn.commit()
            except Exception as exc:
                self._log(f"Failed recording event: {exc}")

    def prune(self, now: float | None = None) -> int:
        """Delete rows older than retention_days and cap total rows at max_rows."""
        ts_now = time.time() if now is None else now
        cutoff = ts_now - max(1, self.config.retention_days) * 86400.0
        max_rows = max(1, self.config.max_rows)
        removed = 0
        with self._lock:
            if self._conn is None:
                return 0
            try:
                cur_age = self._conn.execute(
                    "DELETE FROM events WHERE ts < ?",
                    (cutoff,),
                )
                removed += max(0, cur_age.rowcount or 0)
                cur_cap = self._conn.execute(
                    """
                    DELETE FROM events
                    WHERE id NOT IN (
                        SELECT id FROM events ORDER BY id DESC LIMIT ?
                    )
                    """,
                    (max_rows,),
                )
                removed += max(0, cur_cap.rowcount or 0)
                if removed > 0:
                    self._conn.commit()
            except Exception as exc:
                self._log(f"Failed pruning events: {exc}")
        return removed

    def close(self) -> None:
        """Close the SQLite connection cleanly."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass
