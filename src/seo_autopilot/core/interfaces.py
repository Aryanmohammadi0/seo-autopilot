from typing import Protocol, runtime_checkable

from seo_autopilot.core.models import SEOMetadata, SEOProposal, StoreItem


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
