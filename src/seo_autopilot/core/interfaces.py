from datetime import datetime
from typing import Protocol, runtime_checkable

from seo_autopilot.core.models import (
    RunRecord,
    SEODiff,
    SEOMetadata,
    SEOProposal,
    SnapshotRecord,
    SnapshotStatus,
    StoreItem,
)


@runtime_checkable
class LocaleRuleSet(Protocol):
    """Locale-specific text normalization and SEO metadata validation rules."""

    @property
    def locale_code(self) -> str: ...

    def normalize(self, text: str) -> str: ...

    def validate(self, metadata: SEOMetadata) -> list[str]:
        """Return validation warnings or errors for the given SEO metadata."""
        ...


@runtime_checkable
class StoreAdapter(Protocol):
    """CMS/e-commerce adapter for reading items and applying SEO updates."""

    @property
    def platform_name(self) -> str: ...

    def fetch_items(self, limit: int | None = None) -> list[StoreItem]: ...

    def update_seo(self, item_id: str, metadata: SEOMetadata) -> None: ...


@runtime_checkable
class LLMProvider(Protocol):
    """Provider interface for generating SEO metadata for a store item."""

    def generate_seo(self, item: StoreItem, locale_rules: LocaleRuleSet) -> SEOProposal: ...


@runtime_checkable
class StateStore(Protocol):
    """Persistence interface for optimization runs and rollback snapshots."""

    def create_run(self, platform: str, locale: str, dry_run: bool) -> str: ...

    def get_run(self, run_id: str) -> RunRecord | None: ...

    def save_snapshot(
        self,
        run_id: str,
        platform: str,
        diff: SEODiff,
        applied: bool,
        *,
        status: SnapshotStatus | None = None,
    ) -> int: ...

    def mark_applied(self, snapshot_id: int) -> None: ...

    def mark_failed(self, snapshot_id: int) -> None: ...

    def get_last_applied_at(self, platform: str, item_id: str) -> datetime | None: ...

    def get_run_snapshots(
        self,
        run_id: str,
        *,
        include_pending: bool = False,
    ) -> list[SnapshotRecord]: ...

    def mark_rolled_back(self, run_id: str, item_id: str) -> None: ...
