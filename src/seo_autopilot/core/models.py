from datetime import UTC, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, computed_field, field_validator


def _normalize_whitespace(value: str) -> str:
    return " ".join(value.split())


class SEOMetadata(BaseModel):
    """Normalized SEO metadata fields for a store item."""

    meta_title: str
    meta_description: str
    focus_keyword: str | None = None
    slug: str | None = None

    @field_validator("meta_title", "meta_description", mode="after")
    @classmethod
    def _clean_required_text(cls, value: str) -> str:
        return _normalize_whitespace(value)

    @field_validator("focus_keyword", "slug", mode="after")
    @classmethod
    def _clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _normalize_whitespace(value)
        return cleaned or None

    @property
    def title_length(self) -> int:
        return len(self.meta_title)

    @property
    def description_length(self) -> int:
        return len(self.meta_description)


class SEOProposal(BaseModel):
    """LLM-generated SEO metadata paired with a brief rationale."""

    model_config = ConfigDict(str_strip_whitespace=True)

    metadata: SEOMetadata
    rationale: str = ""


class StoreItem(BaseModel):
    """Platform-agnostic representation of an optimizable store item."""

    model_config = ConfigDict(str_strip_whitespace=True)

    external_id: str = Field(min_length=1)
    platform: str = Field(min_length=1)
    title: str
    description: str
    url: str = Field(min_length=1)
    category: str | None = None
    locale: str = Field(default="en", min_length=1)
    current_seo: SEOMetadata
    last_optimized_at: AwareDatetime | None = None

    @field_validator("category", mode="after")
    @classmethod
    def _blank_category_to_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("last_optimized_at", mode="after")
    @classmethod
    def _normalize_last_optimized_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value.astimezone(UTC)


class SEODiff(BaseModel):
    """Proposed before/after SEO metadata change for a single item."""

    model_config = ConfigDict(str_strip_whitespace=True)

    item_id: str = Field(min_length=1)
    url: str = Field(min_length=1)
    before: SEOMetadata
    after: SEOMetadata
    rationale: str = ""

    @computed_field
    @property
    def has_changes(self) -> bool:
        """Return True if meta_title or meta_description actually changed."""
        # Exclude slug (breaks URLs) and focus_keyword (CMS-specific, not supported on Shopify).
        return (
            self.before.meta_title != self.after.meta_title
            or self.before.meta_description != self.after.meta_description
        )


class RunConfig(BaseModel):
    """Execution safeguards and limits for an optimization run."""

    model_config = ConfigDict(str_strip_whitespace=True)

    dry_run: bool = True
    cooldown_days: int = Field(default=30, ge=0)
    locale: str = Field(default="en", min_length=1)
    max_items: int | None = Field(default=None, ge=1)


class RunRecord(BaseModel):
    """Persisted metadata for a single optimization run."""

    id: str
    platform: str
    locale: str
    dry_run: bool
    created_at: AwareDatetime


SnapshotStatus = Literal["dry_run", "pending", "applied", "failed", "rolled_back"]


class SnapshotRecord(BaseModel):
    """Persisted before/after SEO snapshot for a single item in a run."""

    id: int
    run_id: str
    platform: str
    item_id: str
    url: str
    before: SEOMetadata
    after: SEOMetadata
    rationale: str
    applied: bool
    status: SnapshotStatus = "applied"
    rolled_back_at: AwareDatetime | None = None
    created_at: AwareDatetime
