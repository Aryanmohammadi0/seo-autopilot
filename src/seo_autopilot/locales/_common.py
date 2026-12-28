from __future__ import annotations

import re

from seo_autopilot.core.models import SEOMetadata

HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")


def validate_seo_metadata(
    metadata: SEOMetadata,
    *,
    min_title_length: int,
    max_title_length: int,
    min_description_length: int,
    max_description_length: int,
) -> list[str]:
    """Validate required fields, length bounds, and absence of raw HTML tags."""
    errors: list[str] = []

    if not metadata.meta_title:
        errors.append("meta_title must not be empty.")
    else:
        if metadata.title_length < min_title_length:
            errors.append(
                f"meta_title is too short ({metadata.title_length} < {min_title_length} chars)."
            )
        elif metadata.title_length > max_title_length:
            errors.append(
                f"meta_title is too long ({metadata.title_length} > {max_title_length} chars)."
            )
        if HTML_TAG_RE.search(metadata.meta_title):
            errors.append("meta_title must not contain HTML tags.")

    if not metadata.meta_description:
        errors.append("meta_description must not be empty.")
    else:
        if metadata.description_length < min_description_length:
            errors.append(
                f"meta_description is too short "
                f"({metadata.description_length} < {min_description_length} chars)."
            )
        elif metadata.description_length > max_description_length:
            errors.append(
                f"meta_description is too long "
                f"({metadata.description_length} > {max_description_length} chars)."
            )
        if HTML_TAG_RE.search(metadata.meta_description):
            errors.append("meta_description must not contain HTML tags.")

    if metadata.focus_keyword and HTML_TAG_RE.search(metadata.focus_keyword):
        errors.append("focus_keyword must not contain HTML tags.")

    return errors
