"""Local SQLite operation history store."""

from __future__ import annotations

import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path


def _data_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "purify"


def default_history_db() -> Path:
    return _data_dir() / "history.db"


@dataclass(frozen=True)
class HistoryEntry:
    operation_id: str
    operation_type: str
    timestamp: float
    target: str
    result: str  # "success" | "failed" | "skipped" | "cancelled" | "scan"
    estimated_bytes: int
    actual_bytes: int | None
    duration_seconds: float
    error_summary: str = ""
    details: str = ""


class HistoryStore:
    """Privacy-respecting local-only SQLite operation log."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or default_history_db()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS operations (
                    operation_id TEXT PRIMARY KEY,
                    operation_type TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    target TEXT NOT NULL,
                    result TEXT NOT NULL,
                    estimated_bytes INTEGER NOT NULL DEFAULT 0,
                    actual_bytes INTEGER,
                    duration_seconds REAL NOT NULL DEFAULT 0.0,
                    error_summary TEXT NOT NULL DEFAULT '',
                    details TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_operations_ts ON operations(timestamp DESC)"
            )

    def record(
        self,
        *,
        operation_type: str,
        target: str,
        result: str,
        estimated_bytes: int = 0,
        actual_bytes: int | None = None,
        duration_seconds: float = 0.0,
        error_summary: str = "",
        details: str = "",
        timestamp: float | None = None,
    ) -> HistoryEntry:
        entry = HistoryEntry(
            operation_id=uuid.uuid4().hex[:12],
            operation_type=operation_type,
            timestamp=timestamp if timestamp is not None else time.time(),
            target=target,
            result=result,
            estimated_bytes=max(0, int(estimated_bytes)),
            actual_bytes=int(actual_bytes) if actual_bytes is not None else None,
            duration_seconds=max(0.0, float(duration_seconds)),
            error_summary=error_summary,
            details=details,
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO operations (
                    operation_id, operation_type, timestamp, target, result,
                    estimated_bytes, actual_bytes, duration_seconds, error_summary, details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.operation_id,
                    entry.operation_type,
                    entry.timestamp,
                    entry.target,
                    entry.result,
                    entry.estimated_bytes,
                    entry.actual_bytes,
                    entry.duration_seconds,
                    entry.error_summary,
                    entry.details,
                ),
            )
        return entry

    def list_entries(self, *, result_filter: str | None = None, limit: int = 200) -> list[HistoryEntry]:
        query = "SELECT * FROM operations"
        params: list[object] = []
        if result_filter and result_filter != "all":
            query += " WHERE result = ?"
            params.append(result_filter)
        query += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [
            HistoryEntry(
                operation_id=row["operation_id"],
                operation_type=row["operation_type"],
                timestamp=row["timestamp"],
                target=row["target"],
                result=row["result"],
                estimated_bytes=row["estimated_bytes"],
                actual_bytes=row["actual_bytes"],
                duration_seconds=row["duration_seconds"],
                error_summary=row["error_summary"],
                details=row["details"],
            )
            for row in rows
        ]

    def last_cleanup(self) -> HistoryEntry | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM operations
                WHERE operation_type != 'scan'
                ORDER BY timestamp DESC LIMIT 1
                """
            ).fetchone()
        if not row:
            return None
        return HistoryEntry(
            operation_id=row["operation_id"],
            operation_type=row["operation_type"],
            timestamp=row["timestamp"],
            target=row["target"],
            result=row["result"],
            estimated_bytes=row["estimated_bytes"],
            actual_bytes=row["actual_bytes"],
            duration_seconds=row["duration_seconds"],
            error_summary=row["error_summary"],
            details=row["details"],
        )

    def clear(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM operations")
