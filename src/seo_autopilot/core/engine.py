from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field

from seo_autopilot.core.interfaces import LLMProvider, LocaleRuleSet, StateStore, StoreAdapter
from seo_autopilot.core.models import RunConfig, SEODiff, SEOMetadata, StoreItem


class RunResult(BaseModel):
    """Summary of an optimization run's outcomes, diffs, warnings, and errors."""

    run_id: str
    dry_run: bool
    scanned: int = 0
    skipped_cooldown: int = 0
    skipped_no_change: int = 0
    skipped_invalid: int = 0
    failed: int = 0
    updated: int = 0
    diffs: list[SEODiff] = Field(default_factory=list)
    warnings: dict[str, list[str]] = Field(default_factory=dict)
    errors: dict[str, str] = Field(default_factory=dict)


class OptimizationEngine:
    """Coordinates store reads, LLM SEO generation, validation, persistence, and rollbacks."""

    def __init__(
        self,
        adapter: StoreAdapter,
        llm: LLMProvider,
        rules: LocaleRuleSet,
        store: StateStore,
    ) -> None:
        self.adapter = adapter
        self.llm = llm
        self.rules = rules
        self.store = store

    def run(self, config: RunConfig) -> RunResult:
        if config.locale != self.rules.locale_code:
            raise ValueError(
                f"Config locale '{config.locale}' does not match rules locale "
                f"'{self.rules.locale_code}'."
            )

        platform = self.adapter.platform_name
        run_id = self.store.create_run(
            platform=platform,
            locale=config.locale,
            dry_run=config.dry_run,
        )
        result = RunResult(run_id=run_id, dry_run=config.dry_run)
        now_utc = datetime.now(UTC)
        cooldown_window = timedelta(days=config.cooldown_days)

        for item in self.adapter.fetch_items(limit=config.max_items):
            result.scanned += 1

            if config.cooldown_days > 0 and self._is_in_cooldown(
                item=item,
                platform=platform,
                now_utc=now_utc,
                cooldown_window=cooldown_window,
            ):
                result.skipped_cooldown += 1
                continue

            try:
                proposal = self.llm.generate_seo(item, self.rules)
                candidate = SEOMetadata(
                    meta_title=self.rules.normalize(proposal.metadata.meta_title),
                    meta_description=self.rules.normalize(proposal.metadata.meta_description),
                    focus_keyword=(
                        self.rules.normalize(proposal.metadata.focus_keyword)
                        if proposal.metadata.focus_keyword is not None
                        else None
                    ),
                    slug=item.current_seo.slug,
                )

                validation_errors = self.rules.validate(candidate)
                if validation_errors:
                    result.warnings[item.external_id] = validation_errors
                    result.skipped_invalid += 1
                    continue

                diff = SEODiff(
                    item_id=item.external_id,
                    url=item.url,
                    before=item.current_seo,
                    after=candidate,
                    rationale=proposal.rationale,
                )
                if not diff.has_changes:
                    result.skipped_no_change += 1
                    continue

                if config.dry_run:
                    self.store.save_snapshot(
                        run_id=run_id,
                        platform=platform,
                        diff=diff,
                        applied=False,
                        status="dry_run",
                    )
                    result.diffs.append(diff)
                else:
                    snapshot_id = self.store.save_snapshot(
                        run_id=run_id,
                        platform=platform,
                        diff=diff,
                        applied=False,
                        status="pending",
                    )
                    try:
                        self.adapter.update_seo(item.external_id, candidate)
                    except Exception:
                        self.store.mark_failed(snapshot_id)
                        raise
                    self.store.mark_applied(snapshot_id)
                    result.updated += 1
                    result.diffs.append(diff)
            except Exception as exc:
                result.errors[item.external_id] = str(exc)
                result.failed += 1

        return result

    def rollback(self, run_id: str) -> int:
        run_record = self.store.get_run(run_id)
        if run_record is None:
            raise ValueError(f"Run '{run_id}' not found.")
        if run_record.platform != self.adapter.platform_name:
            raise ValueError(
                f"Run '{run_id}' belongs to platform '{run_record.platform}', "
                f"not '{self.adapter.platform_name}'."
            )

        restored = 0
        for snapshot in self.store.get_run_snapshots(run_id, include_pending=True):
            self.adapter.update_seo(snapshot.item_id, snapshot.before)
            self.store.mark_rolled_back(run_id, snapshot.item_id)
            restored += 1

        return restored

    def _is_in_cooldown(
        self,
        item: StoreItem,
        platform: str,
        now_utc: datetime,
        cooldown_window: timedelta,
    ) -> bool:
        timestamps = [
            ts
            for ts in (
                item.last_optimized_at,
                self.store.get_last_applied_at(platform, item.external_id),
            )
            if ts is not None
        ]
        if not timestamps:
            return False
        return (now_utc - max(timestamps)) < cooldown_window
