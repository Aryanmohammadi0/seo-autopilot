from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest

from seo_autopilot.adapters import RetryPolicy
from seo_autopilot.adapters.llm import OpenAICompatibleLLMProvider
from seo_autopilot.core import (
    LLMProvider,
    OptimizationEngine,
    RunConfig,
    SEOMetadata,
    StoreItem,
)
from seo_autopilot.locales import EnglishLocaleRules, PersianLocaleRules
from seo_autopilot.storage import SQLiteStateStore


class _FakeCompletions:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _FakeOpenAIClient:
    def __init__(self, responses: list[Any]) -> None:
        self.completions = _FakeCompletions(responses)
        self.chat = SimpleNamespace(completions=self.completions)


def _chat_response(content: str | None) -> Any:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _make_item(
    *,
    external_id: str = "prod-1",
    title: str = "Apple 20W USB-C Power Adapter",
    description: str = "Compact 20W USB-C charger for iPhone 16.",
    locale: str = "en",
    slug: str | None = "apple-20w-adapter",
) -> StoreItem:
    return StoreItem(
        external_id=external_id,
        platform="woocommerce",
        title=title,
        description=description,
        url=f"https://shop.example.com/products/{slug or external_id}",
        category="Chargers",
        locale=locale,
        current_seo=SEOMetadata(
            meta_title="Old Title",
            meta_description="Old meta description.",
            slug=slug,
        ),
    )


class TestOpenAICompatibleLLMProvider:
    def test_protocol_compliance(self) -> None:
        provider = OpenAICompatibleLLMProvider(client=_FakeOpenAIClient([]))
        assert isinstance(provider, LLMProvider)

    def test_valid_json_response_preserves_item_slug(self) -> None:
        payload = json.dumps(
            {
                "meta_title": "Apple 20W USB-C Power Adapter | Fast Charger",
                "meta_description": (
                    "Shop the Apple 20W USB-C Power Adapter for fast, reliable charging "
                    "with iPhone 16 at home, office, or on the go."
                ),
                "focus_keyword": "Apple 20W USB-C Power Adapter",
                "slug": "llm-should-not-override-slug",
                "rationale": "Added clear product benefit and preserved model specs.",
            }
        )
        client = _FakeOpenAIClient([_chat_response(payload)])
        provider = OpenAICompatibleLLMProvider(client=client, model="gpt-4o-mini")

        proposal = provider.generate_seo(_make_item(slug="original-slug"), EnglishLocaleRules())

        assert proposal.metadata.meta_title == "Apple 20W USB-C Power Adapter | Fast Charger"
        assert proposal.metadata.focus_keyword == "Apple 20W USB-C Power Adapter"
        assert proposal.metadata.slug == "original-slug"
        assert proposal.rationale == "Added clear product benefit and preserved model specs."
        assert client.completions.calls[0]["response_format"] == {"type": "json_object"}

    def test_markdown_fenced_json_and_json_mode_disabled(self) -> None:
        fenced = (
            "```json\n"
            + json.dumps(
                {
                    "meta_title": "Apple 20W USB-C Charger for iPhone 16",
                    "meta_description": (
                        "Compact Apple 20W USB-C charger delivering fast everyday power "
                        "for iPhone 16 devices."
                    ),
                    "focus_keyword": None,
                    "rationale": "Clarified compatibility.",
                }
            )
            + "\n```"
        )
        client = _FakeOpenAIClient([_chat_response(fenced)])
        provider = OpenAICompatibleLLMProvider(client=client, use_json_mode=False)

        proposal = provider.generate_seo(_make_item(), EnglishLocaleRules())

        assert proposal.metadata.meta_title == "Apple 20W USB-C Charger for iPhone 16"
        assert proposal.metadata.focus_keyword is None
        assert "response_format" not in client.completions.calls[0]

    def test_null_rationale_coerced_to_empty_string(self) -> None:
        payload = json.dumps(
            {
                "meta_title": "Apple 20W USB-C Charger for iPhone 16",
                "meta_description": (
                    "Compact Apple 20W USB-C charger delivering fast everyday power "
                    "for iPhone 16 devices."
                ),
                "focus_keyword": "Apple 20W charger",
                "rationale": None,
            }
        )
        client = _FakeOpenAIClient([_chat_response(payload)])
        provider = OpenAICompatibleLLMProvider(client=client)

        proposal = provider.generate_seo(_make_item(), EnglishLocaleRules())

        assert proposal.rationale == ""
        assert proposal.metadata.meta_title == "Apple 20W USB-C Charger for iPhone 16"

    def test_prompt_sanitizes_html_truncates_description_and_uses_dynamic_rule_limits(self) -> None:
        long_html_description = (
            "<div><h2>Overview</h2><p>High-grade &amp; durable charger.</p>"
            + (" word" * 600)
            + "</div>"
        )
        payload = json.dumps(
            {
                "meta_title": "Valid Title Within Custom Bounds",
                "meta_description": (
                    "A valid meta description that comfortably fits inside the custom "
                    "validation range for this test."
                ),
                "focus_keyword": "charger",
                "rationale": "Optimized.",
            }
        )
        client = _FakeOpenAIClient([_chat_response(payload)])
        provider = OpenAICompatibleLLMProvider(client=client)
        custom_rules = EnglishLocaleRules(
            min_title_length=15,
            max_title_length=55,
            min_description_length=60,
            max_description_length=145,
        )

        provider.generate_seo(_make_item(description=long_html_description), custom_rules)

        messages = client.completions.calls[0]["messages"]
        system_prompt = messages[0]["content"]
        user_prompt = messages[1]["content"]

        assert "between 15 and 55 characters" in system_prompt
        assert "between 60 and 145 characters" in system_prompt
        assert "<div>" not in user_prompt
        assert "<h2>" not in user_prompt
        assert "High-grade & durable charger." in user_prompt

        sent_json = json.loads(user_prompt.split("\n", 1)[1])
        assert len(sent_json["description"]) <= 1500
        assert sent_json["description"].endswith("...")

    @pytest.mark.parametrize(
        "bad_response",
        [
            SimpleNamespace(choices=[]),
            _chat_response(None),
            _chat_response("   "),
            _chat_response("{not valid json"),
            _chat_response('["not", "an", "object"]'),
            _chat_response(json.dumps({"meta_title": "Missing description"})),
            _chat_response(json.dumps({"meta_title": 123, "meta_description": ["bad"]})),
        ],
    )
    def test_invalid_responses_raise_value_error(self, bad_response: Any) -> None:
        client = _FakeOpenAIClient([bad_response])
        provider = OpenAICompatibleLLMProvider(client=client)

        with pytest.raises(ValueError):
            provider.generate_seo(_make_item(), EnglishLocaleRules())

    def test_end_to_end_engine_with_persian_rules_and_sqlite_store(self) -> None:
        class _InMemoryAdapter:
            platform_name = "woocommerce"

            def __init__(self, item: StoreItem) -> None:
                self._item = item
                self.updated_metadata: SEOMetadata | None = None

            def fetch_items(self, limit: int | None = None) -> list[StoreItem]:
                return [self._item.model_copy(deep=True)]

            def update_seo(self, item_id: str, metadata: SEOMetadata) -> None:
                assert item_id == self._item.external_id
                self.updated_metadata = metadata
                self._item.current_seo = metadata

        item = _make_item(
            external_id="fa-100",
            title="شارژر 20W اپل iPhone 16",
            description="<p>شارژر اصلی 20W اپل مناسب iPhone 16 با شارژ سریع.</p>",
            locale="fa",
            slug="apple-20w-charger",
        )
        llm_payload = json.dumps(
            {
                "meta_title": "خريد شارژر 20W اپل iPhone 16 برای گوشی ها",
                "meta_description": (
                    "شارژر اصلی 20W اپل مناسب iPhone 16 كه سريع شارژ می شود "
                    "و برای گوشی ها و تبلت های اپل گزينه عالی است."
                ),
                "focus_keyword": "شارژر 20W اپل",
                "rationale": "عنوان و توضیحات متا با کلیدواژه اصلی بهینه شد.",
            },
            ensure_ascii=False,
        )
        client = _FakeOpenAIClient([_chat_response(llm_payload)])
        adapter = _InMemoryAdapter(item)
        provider = OpenAICompatibleLLMProvider(client=client)
        rules = PersianLocaleRules()

        with SQLiteStateStore(":memory:") as store:
            engine = OptimizationEngine(
                adapter=adapter,
                llm=provider,
                rules=rules,
                store=store,
            )
            result = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="fa"))

            assert result.scanned == 1
            assert result.updated == 1
            assert result.failed == 0
            assert result.skipped_invalid == 0
            assert adapter.updated_metadata is not None
            assert adapter.updated_metadata.slug == "apple-20w-charger"
            assert "خرید" in adapter.updated_metadata.meta_title
            assert "گوشی\u200cها" in adapter.updated_metadata.meta_title
            assert "می\u200cشود" in adapter.updated_metadata.meta_description
            assert "20W" in adapter.updated_metadata.meta_title
            assert "iPhone 16" in adapter.updated_metadata.meta_title

            snapshots = store.get_run_snapshots(result.run_id)
            assert len(snapshots) == 1
            assert snapshots[0].rationale == "عنوان و توضیحات متا با کلیدواژه اصلی بهینه شد."

    def test_retries_transient_openai_errors_and_respects_retry_after(self) -> None:
        req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        rate_limit_resp = httpx.Response(429, headers={"Retry-After": "3"}, request=req)
        rate_limit_err = openai.RateLimitError(
            "rate limited",
            response=rate_limit_resp,
            body=None,
        )
        timeout_err = openai.APITimeoutError(request=req)
        ok_payload = json.dumps(
            {
                "meta_title": "Apple 20W USB-C Power Adapter | Fast Charger",
                "meta_description": (
                    "Compact Apple 20W USB-C charger delivering fast everyday power "
                    "for iPhone 16 devices."
                ),
                "focus_keyword": "Apple 20W USB-C",
                "rationale": "Recovered after transient errors.",
            }
        )
        client = _FakeOpenAIClient([rate_limit_err, timeout_err, _chat_response(ok_payload)])
        sleeps: list[float] = []
        provider = OpenAICompatibleLLMProvider(
            client=client,
            retry_policy=RetryPolicy(max_retries=3, base_delay=0.5, jitter_ratio=0.0),
            sleep=sleeps.append,
        )

        proposal = provider.generate_seo(_make_item(), EnglishLocaleRules())

        assert proposal.rationale == "Recovered after transient errors."
        assert len(client.completions.calls) == 3
        assert sleeps == [3.0, 1.0]

    def test_non_transient_openai_4xx_does_not_retry_and_internal_client_disables_sdk_retries(
        self,
    ) -> None:
        req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        auth_err = openai.AuthenticationError(
            "bad key",
            response=httpx.Response(401, request=req),
            body=None,
        )
        client = _FakeOpenAIClient([auth_err])
        sleeps: list[float] = []
        provider = OpenAICompatibleLLMProvider(
            client=client,
            retry_policy=RetryPolicy(max_retries=3, base_delay=0.5, jitter_ratio=0.0),
            sleep=sleeps.append,
        )

        with pytest.raises(openai.AuthenticationError):
            provider.generate_seo(_make_item(), EnglishLocaleRules())

        assert len(client.completions.calls) == 1
        assert sleeps == []

        # Default OpenAI client must set max_retries=0 so retries never double.
        real_provider = OpenAICompatibleLLMProvider(api_key="test-key")
        assert real_provider._client.max_retries == 0
