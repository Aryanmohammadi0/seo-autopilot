from __future__ import annotations

import re
from dataclasses import dataclass

from seo_autopilot.core.models import SEOMetadata
from seo_autopilot.locales._common import validate_seo_metadata

_ZWNJ = "\u200c"

_ARABIC_TO_PERSIAN = str.maketrans(
    {
        "\u064a": "\u06cc",  # ي -> ی
        "\u0643": "\u06a9",  # ك -> ک
    }
)

_PERSIAN_LETTER = (
    r"\u0621-\u0628\u062a-\u063a\u0641-\u0642\u0644-\u0648\u067e\u0686\u0698\u06a9\u06af\u06cc"
)
_ZWNJ_SPACES_RE = re.compile(r"[ \t]*\u200c[ \t]*")
_MULTI_ZWNJ_RE = re.compile(r"\u200c{2,}")
_MI_PREFIX_RE = re.compile(rf"(?<![\u0600-\u06ff\u200c\w])(ن?می)[ \t]+(?=[{_PERSIAN_LETTER}])")
_PLURAL_SUFFIX_RE = re.compile(
    rf"(?<=[{_PERSIAN_LETTER}])[ \t]+"
    rf"(ها(?:ی|یی|یم|یت|یش|یمان|یتان|یشان)?)(?![{_PERSIAN_LETTER}\u200c])"
)


@dataclass
class PersianLocaleRules:
    """Pure-Python SEO normalization and validation rules for Persian (`fa`) content."""

    min_title_length: int = 10
    max_title_length: int = 65
    min_description_length: int = 50
    max_description_length: int = 160

    @property
    def locale_code(self) -> str:
        return "fa"

    def normalize(self, text: str) -> str:
        cleaned = text.translate(_ARABIC_TO_PERSIAN)
        cleaned = _ZWNJ_SPACES_RE.sub(_ZWNJ, cleaned)
        cleaned = _MULTI_ZWNJ_RE.sub(_ZWNJ, cleaned)
        cleaned = _MI_PREFIX_RE.sub(rf"\1{_ZWNJ}", cleaned)
        cleaned = _PLURAL_SUFFIX_RE.sub(rf"{_ZWNJ}\1", cleaned)
        cleaned = _ZWNJ_SPACES_RE.sub(_ZWNJ, cleaned)
        cleaned = _MULTI_ZWNJ_RE.sub(_ZWNJ, cleaned)
        return " ".join(cleaned.split())

    def validate(self, metadata: SEOMetadata) -> list[str]:
        return validate_seo_metadata(
            metadata,
            min_title_length=self.min_title_length,
            max_title_length=self.max_title_length,
            min_description_length=self.min_description_length,
            max_description_length=self.max_description_length,
        )
