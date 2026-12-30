from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from typing import Any

from openai import OpenAI
from pydantic import BaseModel, ValidationError

from seo_autopilot.adapters._retry import (
    RetryPolicy,
    execute_with_retry,
    extract_openai_retry_after,
    is_retryable_openai_error,
)
from seo_autopilot.core.interfaces import LocaleRuleSet
from seo_autopilot.core.models import SEOMetadata, SEOProposal, StoreItem
from seo_autopilot.locales._common import HTML_TAG_RE

_MAX_DESCRIPTION_CHARS = 1500
_MARKDOWN_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


class _RawSEOOutput(BaseModel):
    meta_title: str
    meta_description: str
    focus_keyword: str | None = None
    rationale: str | None = ""


def _sanitize_description(text: str, max_chars: int = _MAX_DESCRIPTION_CHARS) -> str:
    without_tags = HTML_TAG_RE.sub(" ", text)
    cleaned = " ".join(html.unescape(without_tags).split())
    if len(cleaned) <= max_chars:
        return cleaned
    truncated = cleaned[: max_chars - 3].rsplit(" ", 1)[0].rstrip()
    if not truncated:
        truncated = cleaned[: max_chars - 3]
    return f"{truncated}..."


def _strip_markdown_fences(content: str) -> str:
    stripped = content.strip()
    match = _MARKDOWN_FENCE_RE.match(stripped)
    return match.group(1).strip() if match else stripped


class OpenAICompatibleLLMProvider:
    """OpenAI-compatible chat completions adapter implementing `LLMProvider`."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gpt-4o-mini",
        base_url: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 2,
        temperature: float = 0.3,
        use_json_mode: bool = True,
        client: Any | None = None,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.model = model
        self.temperature = temperature
        self.use_json_mode = use_json_mode
        self.retry_policy = (
            retry_policy if retry_policy is not None else RetryPolicy(max_retries=max_retries)
        )
        self._sleep = sleep
        self._client = (
            client
            if client is not None
            else OpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=timeout,
                # Retries are managed by `execute_with_retry` to avoid nested SDK retries.
                max_retries=0,
            )
        )

    def generate_seo(self, item: StoreItem, locale_rules: LocaleRuleSet) -> SEOProposal:
        min_title = int(getattr(locale_rules, "min_title_length", 10))
        max_title = int(getattr(locale_rules, "max_title_length", 60))
        min_desc = int(getattr(locale_rules, "min_description_length", 50))
        max_desc = int(getattr(locale_rules, "max_description_length", 160))

        system_prompt = (
            "You are an e-commerce SEO specialist. Return ONLY a valid JSON object with keys: "
            '"meta_title" (string), "meta_description" (string), "focus_keyword" (string or null), '
            'and "rationale" (1 short sentence). '
            f"Write strictly in locale '{locale_rules.locale_code}'. "
            f"Keep meta_title between {min_title} and {max_title} characters, and "
            f"meta_description between {min_desc} and {max_desc} characters. "
            "Preserve brand names and model numbers verbatim. "
            "Never invent specs, guarantees, or prices not present in the item details. "
            "Do not include HTML tags or markdown."
        )

        sanitized_description = _sanitize_description(item.description)
        user_payload = {
            "title": item.title,
            "category": item.category,
            "url": item.url,
            "description": sanitized_description,
            "current_meta_title": item.current_seo.meta_title,
            "current_meta_description": item.current_seo.meta_description,
            "current_focus_keyword": item.current_seo.focus_keyword,
        }
        user_prompt = (
            "Optimize SEO metadata for this store item:\n"
            f"{json.dumps(user_payload, ensure_ascii=False)}"
        )

        request_kwargs: dict[str, Any] = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.use_json_mode:
            request_kwargs["response_format"] = {"type": "json_object"}

        retry_kwargs: dict[str, Any] = {
            "policy": self.retry_policy,
            "is_retryable": lambda exc: is_retryable_openai_error(exc, self.retry_policy),
            "extract_retry_after": extract_openai_retry_after,
        }
        if self._sleep is not None:
            retry_kwargs["sleep"] = self._sleep

        response = execute_with_retry(
            lambda: self._client.chat.completions.create(**request_kwargs),
            **retry_kwargs,
        )
        content = self._extract_content(response)
        return self._parse_proposal(content, current_slug=item.current_seo.slug)

    @staticmethod
    def _extract_content(response: Any) -> str:
        choices = getattr(response, "choices", None)
        if not choices:
            raise ValueError("LLM returned no choices.")
        message = getattr(choices[0], "message", None)
        content = getattr(message, "content", None)
        if not isinstance(content, str) or not content.strip():
            raise ValueError("LLM returned empty content.")
        return content

    @staticmethod
    def _parse_proposal(content: str, *, current_slug: str | None) -> SEOProposal:
        cleaned = _strip_markdown_fences(content)
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise ValueError(f"LLM returned invalid JSON: {exc}") from exc

        if not isinstance(data, dict):
            raise ValueError("LLM response JSON must be an object.")

        try:
            raw = _RawSEOOutput.model_validate(data)
            return SEOProposal(
                metadata=SEOMetadata(
                    meta_title=raw.meta_title,
                    meta_description=raw.meta_description,
                    focus_keyword=raw.focus_keyword,
                    slug=current_slug,
                ),
                rationale=raw.rationale or "",
            )
        except ValidationError as exc:
            raise ValueError(f"LLM response failed schema validation: {exc}") from exc
