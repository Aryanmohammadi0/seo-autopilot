from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from uuid import uuid4

from seo_autopilot.core.models import (
    RunRecord,
    SEODiff,
    SEOMetadata,
    SnapshotRecord,
    SnapshotStatus,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    locale TEXT NOT NULL,
    dry_run INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    platform TEXT NOT NULL,
    item_id TEXT NOT NULL,
    url TEXT NOT NULL,
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL,
    rationale TEXT NOT NULL,
    applied INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'applied',
    rolled_back_at TEXT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_snapshots_platform_item
    ON snapshots(platform, item_id, applied, rolled_back_at, created_at, id);

CREATE INDEX IF NOT EXISTS idx_snapshots_run_id
    ON snapshots(run_id, applied, rolled_back_at, id);
"""


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


class SQLiteStateStore:
    """SQLite-backed state and rollback snapshot store."""

    def __init__(self, db_path: str | Path) -> None:
        raw_path = str(db_path)
        self._is_memory = raw_path == ":memory:"
        if not self._is_memory:
            path = Path(db_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            raw_path = str(path)

        self._conn = sqlite3.connect(raw_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._conn.execute("PRAGMA busy_timeout = 5000;")
        if not self._is_memory:
            self._conn.execute("PRAGMA journal_mode = WAL;")
        with self._conn:
            self._conn.executescript(_SCHEMA_SQL)
        self._ensure_schema_migrations()

    def _ensure_schema_migrations(self) -> None:
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(snapshots);").fetchall()
        }
        if "status" not in columns:
            with self._conn:
                self._conn.execute(
                    "ALTER TABLE snapshots ADD COLUMN status TEXT NOT NULL DEFAULT 'applied';"
                )
                self._conn.execute(
                    """
                    UPDATE snapshots
                    SET status = 'rolled_back'
                    WHERE rolled_back_at IS NOT NULL;
                    """
                )
                self._conn.execute(
                    """
                    UPDATE snapshots
                    SET status = 'dry_run'
                    WHERE applied = 0 AND rolled_back_at IS NULL;
                    """
                )

    def __enter__(self) -> SQLiteStateStore:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def create_run(self, platform: str, locale: str, dry_run: bool) -> str:
        run_id = uuid4().hex[:12]
        created_at = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO runs (id, platform, locale, dry_run, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, platform, locale, int(dry_run), created_at),
            )
        return run_id

    def get_run(self, run_id: str) -> RunRecord | None:
        row = self._conn.execute(
            """
            SELECT id, platform, locale, dry_run, created_at
            FROM runs
            WHERE id = ?
            """,
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return RunRecord(
            id=row["id"],
            platform=row["platform"],
            locale=row["locale"],
            dry_run=bool(row["dry_run"]),
            created_at=_parse_utc(row["created_at"]),
        )

    def save_snapshot(
        self,
        run_id: str,
        platform: str,
        diff: SEODiff,
        applied: bool,
        *,
        status: SnapshotStatus | None = None,
    ) -> int:
        resolved_status: SnapshotStatus = (
            status if status is not None else ("applied" if applied else "dry_run")
        )
        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO snapshots (
                    run_id,
                    platform,
                    item_id,
                    url,
                    before_json,
                    after_json,
                    rationale,
                    applied,
                    status,
                    rolled_back_at,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    run_id,
                    platform,
                    diff.item_id,
                    diff.url,
                    diff.before.model_dump_json(),
                    diff.after.model_dump_json(),
                    diff.rationale,
                    int(applied),
                    resolved_status,
                    _utc_now_iso(),
                ),
            )
        assert cursor.lastrowid is not None
        return int(cursor.lastrowid)

    def mark_applied(self, snapshot_id: int) -> None:
        with self._conn:
            self._conn.execute(
                """
                UPDATE snapshots
                SET applied = 1, status = 'applied'
                WHERE id = ?
                  AND rolled_back_at IS NULL
                """,
                (snapshot_id,),
            )

    def mark_failed(self, snapshot_id: int) -> None:
        with self._conn:
            self._conn.execute(
                """
                UPDATE snapshots
                SET applied = 0, status = 'failed'
                WHERE id = ?
                  AND status = 'pending'
                """,
                (snapshot_id,),
            )

    def get_last_applied_at(self, platform: str, item_id: str) -> datetime | None:
        row = self._conn.execute(
            """
            SELECT created_at
            FROM snapshots
            WHERE platform = ?
              AND item_id = ?
              AND applied = 1
              AND rolled_back_at IS NULL
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (platform, item_id),
        ).fetchone()
        if row is None:
            return None
        return _parse_utc(row["created_at"])

    def get_run_snapshots(
        self,
        run_id: str,
        *,
        include_pending: bool = False,
    ) -> list[SnapshotRecord]:
        state_clause = "(applied = 1 OR status = 'pending')" if include_pending else "applied = 1"
        rows = self._conn.execute(
            f"""
            SELECT
                id,
                run_id,
                platform,
                item_id,
                url,
                before_json,
                after_json,
                rationale,
                applied,
                status,
                rolled_back_at,
                created_at
            FROM snapshots
            WHERE run_id = ?
              AND {state_clause}
              AND rolled_back_at IS NULL
            ORDER BY id ASC
            """,
            (run_id,),
        ).fetchall()
        return [
            SnapshotRecord(
                id=row["id"],
                run_id=row["run_id"],
                platform=row["platform"],
                item_id=row["item_id"],
                url=row["url"],
                before=SEOMetadata.model_validate_json(row["before_json"]),
                after=SEOMetadata.model_validate_json(row["after_json"]),
                rationale=row["rationale"],
                applied=bool(row["applied"]),
                status=row["status"],
                rolled_back_at=(
                    _parse_utc(row["rolled_back_at"]) if row["rolled_back_at"] is not None else None
                ),
                created_at=_parse_utc(row["created_at"]),
            )
            for row in rows
        ]

    def mark_rolled_back(self, run_id: str, item_id: str) -> None:
        with self._conn:
            self._conn.execute(
                """
                UPDATE snapshots
                SET rolled_back_at = ?, status = 'rolled_back'
                WHERE run_id = ?
                  AND item_id = ?
                  AND (applied = 1 OR status = 'pending')
                  AND rolled_back_at IS NULL
                """,
                (_utc_now_iso(), run_id, item_id),
            )
