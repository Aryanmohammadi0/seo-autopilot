from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from seo_autopilot.core import (
    LocaleRuleSet,
    OptimizationEngine,
    RunConfig,
    SEOMetadata,
    SEOProposal,
    StoreItem,
)
from seo_autopilot.storage import SQLiteStateStore


class FakeLocaleRules:
    def __init__(
        self,
        locale_code: str = "en",
        normalizer: Callable[[str], str] | None = None,
        validator: Callable[[SEOMetadata], list[str]] | None = None,
    ) -> None:
        self.locale_code = locale_code
        self._normalizer = normalizer or (lambda text: text.strip())
        self._validator = validator or (lambda _metadata: [])

    def normalize(self, text: str) -> str:
        return self._normalizer(text)

    def validate(self, metadata: SEOMetadata) -> list[str]:
        return self._validator(metadata)


class FakeStoreAdapter:
    def __init__(
        self,
        items: list[StoreItem],
        platform_name: str = "fake-cms",
        failing_update_ids: set[str] | None = None,
    ) -> None:
        self.platform_name = platform_name
        self._items = {item.external_id: item.model_copy(deep=True) for item in items}
        self._order = [item.external_id for item in items]
        self.failing_update_ids = set(failing_update_ids or set())
        self.fetch_limits: list[int | None] = []
        self.update_calls: list[tuple[str, SEOMetadata]] = []

    def fetch_items(self, limit: int | None = None) -> list[StoreItem]:
        self.fetch_limits.append(limit)
        ids = self._order if limit is None else self._order[:limit]
        return [self._items[item_id].model_copy(deep=True) for item_id in ids]

    def update_seo(self, item_id: str, metadata: SEOMetadata) -> None:
        if item_id in self.failing_update_ids:
            raise RuntimeError(f"Adapter write failed for {item_id}")
        self.update_calls.append((item_id, metadata))
        self._items[item_id].current_seo = metadata

    def current_seo(self, item_id: str) -> SEOMetadata:
        return self._items[item_id].current_seo


class FakeLLMProvider:
    def __init__(
        self,
        handler: Callable[[StoreItem, LocaleRuleSet], SEOProposal],
    ) -> None:
        self._handler = handler
        self.calls: list[str] = []

    def generate_seo(self, item: StoreItem, locale_rules: LocaleRuleSet) -> SEOProposal:
        self.calls.append(item.external_id)
        return self._handler(item, locale_rules)


def _make_item(
    external_id: str = "prod-1",
    meta_title: str = "Old Title",
    meta_description: str = "Old description.",
    slug: str | None = "prod-1",
    last_optimized_at: datetime | None = None,
) -> StoreItem:
    return StoreItem(
        external_id=external_id,
        platform="fake-cms",
        title=f"Product {external_id}",
        description="Product description.",
        url=f"https://shop.example.com/products/{external_id}",
        locale="en",
        current_seo=SEOMetadata(
            meta_title=meta_title,
            meta_description=meta_description,
            slug=slug,
        ),
        last_optimized_at=last_optimized_at,
    )


def _default_proposal(item: StoreItem, _rules: LocaleRuleSet) -> SEOProposal:
    return SEOProposal(
        metadata=SEOMetadata(
            meta_title=f"Optimized {item.external_id}",
            meta_description=f"Better description for {item.external_id}.",
            focus_keyword=f"keyword {item.external_id}",
            slug=item.current_seo.slug,
        ),
        rationale=f"Improved CTR for {item.external_id}.",
    )


class TestOptimizationEngine:
    def test_locale_mismatch_raises_value_error(self) -> None:
        adapter = FakeStoreAdapter([_make_item()])
        llm = FakeLLMProvider(_default_proposal)
        rules = FakeLocaleRules(locale_code="fa")

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(adapter=adapter, llm=llm, rules=rules, store=store)
            with pytest.raises(ValueError, match="does not match rules locale"):
                engine.run(RunConfig(locale="en"))

        assert llm.calls == []
        assert adapter.update_calls == []

    def test_dry_run_does_not_update_adapter_or_trigger_cooldown(self) -> None:
        adapter = FakeStoreAdapter([_make_item("prod-1")])
        llm = FakeLLMProvider(_default_proposal)
        rules = FakeLocaleRules(locale_code="en")

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(adapter=adapter, llm=llm, rules=rules, store=store)

            dry_result = engine.run(RunConfig(dry_run=True, cooldown_days=30, locale="en"))
            assert dry_result.dry_run is True
            assert dry_result.scanned == 1
            assert dry_result.updated == 0
            assert len(dry_result.diffs) == 1
            assert dry_result.diffs[0].rationale == "Improved CTR for prod-1."
            assert adapter.update_calls == []
            assert store.get_last_applied_at("fake-cms", "prod-1") is None
            assert store.get_run_snapshots(dry_result.run_id) == []

            # Dry-run must not block a subsequent live run via cooldown.
            live_result = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="en"))
            assert live_result.updated == 1
            assert live_result.skipped_cooldown == 0
            assert len(adapter.update_calls) == 1
            assert adapter.current_seo("prod-1").meta_title == "Optimized prod-1"

            snapshots = store.get_run_snapshots(live_result.run_id)
            assert len(snapshots) == 1
            assert snapshots[0].rationale == "Improved CTR for prod-1."

    def test_cooldown_from_item_timestamp_and_prior_applied_run(self) -> None:
        now = datetime.now(UTC)
        items = [
            _make_item("recent-item", last_optimized_at=now - timedelta(days=5)),
            _make_item("stale-item", last_optimized_at=now - timedelta(days=45)),
            _make_item("never-optimized", last_optimized_at=None),
        ]
        adapter = FakeStoreAdapter(items)
        llm = FakeLLMProvider(_default_proposal)
        rules = FakeLocaleRules(locale_code="en")

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(adapter=adapter, llm=llm, rules=rules, store=store)

            first = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="en"))
            assert first.scanned == 3
            assert first.skipped_cooldown == 1
            assert first.updated == 2
            assert [diff.item_id for diff in first.diffs] == ["stale-item", "never-optimized"]

            # Second run should skip all 3 due to item timestamp + SQLite applied snapshots.
            second = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="en"))
            assert second.scanned == 3
            assert second.skipped_cooldown == 3
            assert second.updated == 0

    def test_cooldown_zero_disables_cooldown(self) -> None:
        recent = datetime.now(UTC) - timedelta(hours=1)
        adapter = FakeStoreAdapter([_make_item("prod-1", last_optimized_at=recent)])
        counter = 0

        def incrementing_llm(item: StoreItem, _rules: LocaleRuleSet) -> SEOProposal:
            nonlocal counter
            counter += 1
            return SEOProposal(
                metadata=SEOMetadata(
                    meta_title=f"Title v{counter}",
                    meta_description=f"Description v{counter}",
                ),
                rationale=f"Pass {counter}",
            )

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(
                adapter=adapter,
                llm=FakeLLMProvider(incrementing_llm),
                rules=FakeLocaleRules(locale_code="en"),
                store=store,
            )

            first = engine.run(RunConfig(dry_run=False, cooldown_days=0, locale="en"))
            second = engine.run(RunConfig(dry_run=False, cooldown_days=0, locale="en"))

            assert first.updated == 1
            assert first.skipped_cooldown == 0
            assert second.updated == 1
            assert second.skipped_cooldown == 0

    def test_normalization_preserves_slug_and_validation_blocks_invalid_items(self) -> None:
        items = [_make_item("valid-item", slug="keep-me"), _make_item("invalid-item")]
        adapter = FakeStoreAdapter(items)

        def llm_handler(item: StoreItem, _rules: LocaleRuleSet) -> SEOProposal:
            if item.external_id == "valid-item":
                return SEOProposal(
                    metadata=SEOMetadata(
                        meta_title="  normalized_title  ",
                        meta_description="normalized_desc",
                        focus_keyword="normalized_kw",
                        slug="llm-tried-to-change-slug",
                    ),
                    rationale="Cleanly normalized.",
                )
            return SEOProposal(
                metadata=SEOMetadata(meta_title="TOO SHORT", meta_description="Bad"),
                rationale="Will fail validation.",
            )

        rules = FakeLocaleRules(
            locale_code="en",
            normalizer=lambda text: text.replace("_", " ").strip(),
            validator=lambda meta: ["title too short"] if meta.meta_title == "TOO SHORT" else [],
        )

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(
                adapter=adapter,
                llm=FakeLLMProvider(llm_handler),
                rules=rules,
                store=store,
            )
            result = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="en"))

            assert result.scanned == 2
            assert result.updated == 1
            assert result.skipped_invalid == 1
            assert result.warnings == {"invalid-item": ["title too short"]}

            updated_seo = adapter.current_seo("valid-item")
            assert updated_seo.meta_title == "normalized title"
            assert updated_seo.meta_description == "normalized desc"
            assert updated_seo.focus_keyword == "normalized kw"
            assert updated_seo.slug == "keep-me"
            assert store.get_last_applied_at("fake-cms", "invalid-item") is None

    def test_no_op_diffs_are_skipped(self) -> None:
        adapter = FakeStoreAdapter([_make_item("prod-1")])
        llm = FakeLLMProvider(
            lambda item, _rules: SEOProposal(
                metadata=SEOMetadata(
                    meta_title=item.current_seo.meta_title,
                    meta_description=item.current_seo.meta_description,
                    focus_keyword="different keyword only",
                ),
                rationale="No real title/description change.",
            )
        )

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(
                adapter=adapter,
                llm=llm,
                rules=FakeLocaleRules(locale_code="en"),
                store=store,
            )
            result = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="en"))

            assert result.scanned == 1
            assert result.skipped_no_change == 1
            assert result.updated == 0
            assert result.diffs == []
            assert adapter.update_calls == []
            assert store.get_run_snapshots(result.run_id) == []

    def test_per_item_llm_and_adapter_errors_are_isolated(self) -> None:
        items = [_make_item("llm-boom"), _make_item("adapter-boom"), _make_item("ok-item")]
        adapter = FakeStoreAdapter(items, failing_update_ids={"adapter-boom"})

        def llm_handler(item: StoreItem, rules: LocaleRuleSet) -> SEOProposal:
            if item.external_id == "llm-boom":
                raise RuntimeError("LLM timeout")
            return _default_proposal(item, rules)

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(
                adapter=adapter,
                llm=FakeLLMProvider(llm_handler),
                rules=FakeLocaleRules(locale_code="en"),
                store=store,
            )
            result = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="en"))

            assert result.scanned == 3
            assert result.failed == 2
            assert result.updated == 1
            assert result.errors == {
                "llm-boom": "LLM timeout",
                "adapter-boom": "Adapter write failed for adapter-boom",
            }
            assert [diff.item_id for diff in result.diffs] == ["ok-item"]
            assert store.get_last_applied_at("fake-cms", "llm-boom") is None
            assert store.get_last_applied_at("fake-cms", "adapter-boom") is None
            assert store.get_last_applied_at("fake-cms", "ok-item") is not None

    def test_rollback_restores_metadata_and_is_idempotent(self) -> None:
        original_1 = SEOMetadata(meta_title="Orig 1", meta_description="Orig desc 1", slug="p1")
        original_2 = SEOMetadata(meta_title="Orig 2", meta_description="Orig desc 2", slug="p2")
        items = [
            _make_item("p1", meta_title="Orig 1", meta_description="Orig desc 1", slug="p1"),
            _make_item("p2", meta_title="Orig 2", meta_description="Orig desc 2", slug="p2"),
        ]
        adapter = FakeStoreAdapter(items, platform_name="woocommerce")
        llm = FakeLLMProvider(_default_proposal)
        rules = FakeLocaleRules(locale_code="en")

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(adapter=adapter, llm=llm, rules=rules, store=store)

            with pytest.raises(ValueError, match="not found"):
                engine.rollback("unknown-run")

            run_result = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="en"))
            assert adapter.current_seo("p1").meta_title == "Optimized p1"
            assert adapter.current_seo("p2").meta_title == "Optimized p2"

            # Wrong platform adapter must be rejected.
            other_adapter = FakeStoreAdapter([], platform_name="shopify")
            other_engine = OptimizationEngine(
                adapter=other_adapter, llm=llm, rules=rules, store=store
            )
            with pytest.raises(ValueError, match="belongs to platform"):
                other_engine.rollback(run_result.run_id)

            restored = engine.rollback(run_result.run_id)
            assert restored == 2
            assert adapter.current_seo("p1") == original_1
            assert adapter.current_seo("p2") == original_2

            # Repeat rollback is a safe no-op.
            assert engine.rollback(run_result.run_id) == 0

            # Rolled-back snapshots no longer enforce cooldown.
            assert store.get_last_applied_at("woocommerce", "p1") is None

    def test_partial_rollback_marks_succeeded_items_before_failure(self) -> None:
        items = [_make_item("p1"), _make_item("p2")]
        adapter = FakeStoreAdapter(items)
        llm = FakeLLMProvider(_default_proposal)
        rules = FakeLocaleRules(locale_code="en")

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(adapter=adapter, llm=llm, rules=rules, store=store)
            run_result = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="en"))

            adapter.failing_update_ids.add("p2")
            with pytest.raises(RuntimeError, match="Adapter write failed for p2"):
                engine.rollback(run_result.run_id)

            # p1 was already restored and marked rolled back; only p2 remains.
            remaining = store.get_run_snapshots(run_result.run_id)
            assert [snap.item_id for snap in remaining] == ["p2"]

            adapter.failing_update_ids.clear()
            assert engine.rollback(run_result.run_id) == 1
            assert engine.rollback(run_result.run_id) == 0

    def test_max_items_forwarded_to_adapter_fetch_items(self) -> None:
        items = [_make_item("p1"), _make_item("p2"), _make_item("p3")]
        adapter = FakeStoreAdapter(items)
        llm = FakeLLMProvider(_default_proposal)
        rules = FakeLocaleRules(locale_code="en")

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(adapter=adapter, llm=llm, rules=rules, store=store)
            result = engine.run(RunConfig(dry_run=True, locale="en", max_items=2))

        assert adapter.fetch_limits == [2]
        assert result.scanned == 2
        assert [diff.item_id for diff in result.diffs] == ["p1", "p2"]

    def test_mid_batch_crash_records_pending_snapshot_and_rollback_restores_both(self) -> None:
        orig_1 = SEOMetadata(meta_title="Orig 1", meta_description="Orig desc 1", slug="p1")
        orig_2 = SEOMetadata(meta_title="Orig 2", meta_description="Orig desc 2", slug="p2")
        orig_3 = SEOMetadata(meta_title="Orig 3", meta_description="Orig desc 3", slug="p3")
        items = [
            _make_item("p1", meta_title="Orig 1", meta_description="Orig desc 1", slug="p1"),
            _make_item("p2", meta_title="Orig 2", meta_description="Orig desc 2", slug="p2"),
            _make_item("p3", meta_title="Orig 3", meta_description="Orig desc 3", slug="p3"),
        ]

        class _CrashingMidUpdateAdapter(FakeStoreAdapter):
            def __init__(self, store_items: list[StoreItem]) -> None:
                super().__init__(store_items, platform_name="woocommerce")
                self.crash_on_p2 = True

            def update_seo(self, item_id: str, metadata: SEOMetadata) -> None:
                super().update_seo(item_id, metadata)
                if item_id == "p2" and self.crash_on_p2:
                    # Simulate process crash AFTER remote CMS committed item 2.
                    raise SystemExit(137)

        adapter = _CrashingMidUpdateAdapter(items)
        llm = FakeLLMProvider(_default_proposal)
        rules = FakeLocaleRules(locale_code="en")

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(adapter=adapter, llm=llm, rules=rules, store=store)
            with pytest.raises(SystemExit):
                engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="en"))

            run_row = store._conn.execute("SELECT id FROM runs LIMIT 1").fetchone()
            assert run_row is not None
            run_id = run_row["id"]

            # p1 was committed as applied; p2 was durably written as pending before remote PUT.
            assert adapter.current_seo("p1").meta_title == "Optimized p1"
            assert adapter.current_seo("p2").meta_title == "Optimized p2"
            assert adapter.current_seo("p3") == orig_3

            assert store.get_last_applied_at("woocommerce", "p1") is not None
            assert store.get_last_applied_at("woocommerce", "p2") is None

            snapshots = store.get_run_snapshots(run_id, include_pending=True)
            assert [(snap.item_id, snap.status) for snap in snapshots] == [
                ("p1", "applied"),
                ("p2", "pending"),
            ]

            # Rollback must restore BOTH applied (p1) and crashed pending (p2) items.
            adapter.crash_on_p2 = False
            restored = engine.rollback(run_id)
            assert restored == 2
            assert adapter.current_seo("p1") == orig_1
            assert adapter.current_seo("p2") == orig_2
            assert adapter.current_seo("p3") == orig_3
            assert engine.rollback(run_id) == 0
