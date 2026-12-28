import sqlite3
from datetime import UTC
from pathlib import Path

import pytest

from seo_autopilot.core import StateStore
from seo_autopilot.core.models import SEODiff, SEOMetadata
from seo_autopilot.storage import SQLiteStateStore


def _make_diff(item_id: str = "prod-1", rationale: str = "Improved clarity.") -> SEODiff:
    return SEODiff(
        item_id=item_id,
        url=f"https://shop.example.com/products/{item_id}",
        before=SEOMetadata(meta_title="Old Title", meta_description="Old description."),
        after=SEOMetadata(meta_title="New Title", meta_description="New description."),
        rationale=rationale,
    )


class TestSQLiteStateStore:
    def test_memory_store_run_and_snapshot_lifecycle(self) -> None:
        with SQLiteStateStore(":memory:") as store:
            assert store.get_run("missing") is None

            run_id = store.create_run(platform="woocommerce", locale="en", dry_run=False)
            run = store.get_run(run_id)
            assert run is not None
            assert run.id == run_id
            assert run.platform == "woocommerce"
            assert run.locale == "en"
            assert run.dry_run is False
            assert run.created_at.tzinfo is UTC

            diff_1 = _make_diff("prod-1", rationale="First rationale")
            diff_2 = _make_diff("prod-2", rationale="Second rationale")
            diff_dry = _make_diff("prod-3", rationale="Dry run only")

            store.save_snapshot(run_id, "woocommerce", diff_1, applied=True)
            store.save_snapshot(run_id, "woocommerce", diff_2, applied=True)
            store.save_snapshot(run_id, "woocommerce", diff_dry, applied=False)

            snapshots = store.get_run_snapshots(run_id)
            assert [snap.item_id for snap in snapshots] == ["prod-1", "prod-2"]
            assert snapshots[0].before == diff_1.before
            assert snapshots[0].after == diff_1.after
            assert snapshots[0].rationale == "First rationale"
            assert snapshots[0].applied is True
            assert snapshots[0].rolled_back_at is None
            assert snapshots[0].created_at.tzinfo is UTC

            store.mark_rolled_back(run_id, "prod-1")
            remaining = store.get_run_snapshots(run_id)
            assert [snap.item_id for snap in remaining] == ["prod-2"]

    def test_file_backed_persistence_creates_parents_and_enables_wal(self, tmp_path: Path) -> None:
        db_path = tmp_path / "nested" / "state" / "autopilot.sqlite3"
        diff = _make_diff("prod-42", rationale="Persisted across reopen.")

        with SQLiteStateStore(db_path) as store:
            journal_mode = store._conn.execute("PRAGMA journal_mode;").fetchone()[0]
            assert journal_mode.lower() == "wal"

            run_id = store.create_run(platform="shopify", locale="fa", dry_run=False)
            store.save_snapshot(run_id, "shopify", diff, applied=True)

        assert db_path.exists()

        with SQLiteStateStore(db_path) as reopened:
            run = reopened.get_run(run_id)
            assert run is not None
            assert run.platform == "shopify"
            assert run.locale == "fa"

            snapshots = reopened.get_run_snapshots(run_id)
            assert len(snapshots) == 1
            assert snapshots[0].item_id == "prod-42"
            assert snapshots[0].rationale == "Persisted across reopen."

            last_applied = reopened.get_last_applied_at("shopify", "prod-42")
            assert last_applied is not None
            assert last_applied.tzinfo is UTC

    def test_get_last_applied_at_ignores_dry_run_rolled_back_and_other_platforms(self) -> None:
        with SQLiteStateStore(":memory:") as store:
            dry_run_id = store.create_run(platform="woocommerce", locale="en", dry_run=True)
            store.save_snapshot(dry_run_id, "woocommerce", _make_diff("prod-1"), applied=False)
            assert store.get_last_applied_at("woocommerce", "prod-1") is None

            live_run_1 = store.create_run(platform="woocommerce", locale="en", dry_run=False)
            store.save_snapshot(live_run_1, "woocommerce", _make_diff("prod-1"), applied=True)
            first_ts = store.get_last_applied_at("woocommerce", "prod-1")
            assert first_ts is not None
            assert first_ts.tzinfo is UTC

            # Different platform should remain isolated.
            assert store.get_last_applied_at("django", "prod-1") is None

            live_run_2 = store.create_run(platform="woocommerce", locale="en", dry_run=False)
            store.save_snapshot(live_run_2, "woocommerce", _make_diff("prod-1"), applied=True)
            second_ts = store.get_last_applied_at("woocommerce", "prod-1")
            assert second_ts is not None
            assert second_ts >= first_ts

            # Rolling back run 2 falls back to run 1; rolling back run 1 returns None.
            store.mark_rolled_back(live_run_2, "prod-1")
            assert store.get_last_applied_at("woocommerce", "prod-1") == first_ts

            store.mark_rolled_back(live_run_1, "prod-1")
            assert store.get_last_applied_at("woocommerce", "prod-1") is None

    def test_foreign_key_constraint_enforced(self) -> None:
        with (
            SQLiteStateStore(":memory:") as store,
            pytest.raises(sqlite3.IntegrityError),
        ):
            store.save_snapshot("nonexistent-run", "woocommerce", _make_diff(), applied=True)

    def test_protocol_compliance(self) -> None:
        with SQLiteStateStore(":memory:") as store:
            assert isinstance(store, StateStore)

    def test_mark_rolled_back_ignores_dry_run_and_preserves_existing_timestamp(self) -> None:
        with SQLiteStateStore(":memory:") as store:
            run_id = store.create_run(platform="woocommerce", locale="en", dry_run=False)
            store.save_snapshot(run_id, "woocommerce", _make_diff("dry-item"), applied=False)
            store.save_snapshot(run_id, "woocommerce", _make_diff("live-item"), applied=True)

            store.mark_rolled_back(run_id, "dry-item")
            dry_row = store._conn.execute(
                "SELECT rolled_back_at FROM snapshots WHERE run_id = ? AND item_id = ?",
                (run_id, "dry-item"),
            ).fetchone()
            assert dry_row is not None
            assert dry_row["rolled_back_at"] is None

            store.mark_rolled_back(run_id, "live-item")
            first_row = store._conn.execute(
                "SELECT rolled_back_at FROM snapshots WHERE run_id = ? AND item_id = ?",
                (run_id, "live-item"),
            ).fetchone()
            assert first_row is not None
            first_rolled_back_at = first_row["rolled_back_at"]
            assert first_rolled_back_at is not None

            # Calling mark_rolled_back again must not overwrite the original timestamp.
            store.mark_rolled_back(run_id, "live-item")
            second_row = store._conn.execute(
                "SELECT rolled_back_at FROM snapshots WHERE run_id = ? AND item_id = ?",
                (run_id, "live-item"),
            ).fetchone()
            assert second_row is not None
            assert second_row["rolled_back_at"] == first_rolled_back_at
