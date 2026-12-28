from __future__ import annotations

from dataclasses import dataclass

from seo_autopilot.core.models import SEOMetadata
from seo_autopilot.locales._common import validate_seo_metadata

_CURLY_QUOTE_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)


@dataclass
class EnglishLocaleRules:
    """SEO normalization and validation rules for English (`en`) content."""

    min_title_length: int = 10
    max_title_length: int = 60
    min_description_length: int = 50
    max_description_length: int = 160

    @property
    def locale_code(self) -> str:
        return "en"

    def normalize(self, text: str) -> str:
        cleaned = text.translate(_CURLY_QUOTE_TRANSLATION)
        return " ".join(cleaned.split())

    def validate(self, metadata: SEOMetadata) -> list[str]:
        return validate_seo_metadata(
            metadata,
            min_title_length=self.min_title_length,
            max_title_length=self.max_title_length,
            min_description_length=self.min_description_length,
            max_description_length=self.max_description_length,
        )
