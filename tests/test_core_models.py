from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from seo_autopilot.core import (
    LLMProvider,
    LocaleRuleSet,
    RunConfig,
    SEODiff,
    SEOMetadata,
    SEOProposal,
    StoreAdapter,
    StoreItem,
)


def _make_store_item(**overrides: object) -> StoreItem:
    payload: dict[str, object] = {
        "external_id": "sku-101",
        "platform": "django",
        "title": "Espresso Tamper",
        "description": "58mm stainless steel tamper.",
        "url": "https://shop.example.com/products/espresso-tamper",
        "current_seo": SEOMetadata(meta_title="Espresso Tamper", meta_description="58mm tamper."),
    }
    payload.update(overrides)
    return StoreItem.model_validate(payload)


class TestSEOMetadata:
    def test_normalizes_whitespace_and_computes_lengths(self) -> None:
        meta = SEOMetadata(
            meta_title="  Organic   Coffee\nBeans  ",
            meta_description="\tFreshly roasted\n\t single-origin   coffee beans.  ",
            focus_keyword="  organic   coffee ",
            slug="  organic-coffee-beans  ",
        )

        assert meta.meta_title == "Organic Coffee Beans"
        assert meta.meta_description == "Freshly roasted single-origin coffee beans."
        assert meta.focus_keyword == "organic coffee"
        assert meta.slug == "organic-coffee-beans"
        assert meta.title_length == 20
        assert meta.description_length == 43

    def test_blank_optional_fields_normalize_to_none(self) -> None:
        meta = SEOMetadata(
            meta_title="Title",
            meta_description="Description",
            focus_keyword="   \t\n ",
            slug="   ",
        )

        assert meta.focus_keyword is None
        assert meta.slug is None


class TestSEOProposal:
    def test_strips_rationale_whitespace_and_defaults_empty(self) -> None:
        metadata = SEOMetadata(meta_title="Title", meta_description="Description")

        proposal = SEOProposal(metadata=metadata, rationale="  Added brand and benefit. \n")
        default_proposal = SEOProposal(metadata=metadata)

        assert proposal.rationale == "Added brand and benefit."
        assert default_proposal.rationale == ""


class TestSEODiff:
    def test_has_changes_false_when_identical(self) -> None:
        before = SEOMetadata(meta_title="Same Title", meta_description="Same Description")
        after = SEOMetadata(meta_title="  Same   Title ", meta_description="Same\nDescription")

        diff = SEODiff(
            item_id="prod-1",
            url="https://example.com/products/1",
            before=before,
            after=after,
        )

        assert diff.has_changes is False
        assert diff.model_dump()["has_changes"] is False

    def test_has_changes_false_when_only_focus_keyword_changes(self) -> None:
        before = SEOMetadata(
            meta_title="Same Title",
            meta_description="Same Description",
            focus_keyword="old keyword",
        )
        after = SEOMetadata(
            meta_title="Same Title",
            meta_description="Same Description",
            focus_keyword="new keyword",
        )

        diff = SEODiff(
            item_id="prod-1",
            url="https://example.com/products/1",
            before=before,
            after=after,
        )

        assert diff.has_changes is False

    def test_has_changes_false_when_only_slug_changes(self) -> None:
        before = SEOMetadata(
            meta_title="Same Title",
            meta_description="Same Description",
            slug="old-slug",
        )
        after = SEOMetadata(
            meta_title="Same Title",
            meta_description="Same Description",
            slug="new-slug",
        )

        diff = SEODiff(
            item_id="prod-1",
            url="https://example.com/products/1",
            before=before,
            after=after,
        )

        assert diff.has_changes is False

    @pytest.mark.parametrize(
        ("after_title", "after_description"),
        [
            ("Updated Title", "Original Description"),
            ("Original Title", "Updated Description"),
            ("Updated Title", "Updated Description"),
        ],
    )
    def test_has_changes_true_when_title_or_description_differs(
        self,
        after_title: str,
        after_description: str,
    ) -> None:
        diff = SEODiff(
            item_id="prod-2",
            url="https://example.com/products/2",
            before=SEOMetadata(
                meta_title="Original Title",
                meta_description="Original Description",
            ),
            after=SEOMetadata(
                meta_title=after_title,
                meta_description=after_description,
            ),
            rationale="  Improved click-through wording.  ",
        )

        assert diff.has_changes is True
        assert diff.rationale == "Improved click-through wording."
        assert diff.model_dump()["has_changes"] is True

    @pytest.mark.parametrize(("field_name", "bad_value"), [("item_id", "   "), ("url", "\t\n ")])
    def test_rejects_blank_identifiers(self, field_name: str, bad_value: str) -> None:
        meta = SEOMetadata(meta_title="Title", meta_description="Description")
        payload: dict[str, object] = {
            "item_id": "prod-1",
            "url": "https://example.com/products/1",
            "before": meta,
            "after": meta,
        }
        payload[field_name] = bad_value

        with pytest.raises(ValidationError):
            SEODiff.model_validate(payload)


class TestRunConfig:
    def test_defaults(self) -> None:
        config = RunConfig()

        assert config.dry_run is True
        assert config.cooldown_days == 30
        assert config.locale == "en"
        assert config.max_items is None

    def test_accepts_zero_cooldown_and_positive_max_items(self) -> None:
        config = RunConfig(dry_run=False, cooldown_days=0, locale="fa", max_items=25)

        assert config.dry_run is False
        assert config.cooldown_days == 0
        assert config.locale == "fa"
        assert config.max_items == 25

    def test_rejects_negative_cooldown_days(self) -> None:
        with pytest.raises(ValidationError):
            RunConfig(cooldown_days=-1)

    @pytest.mark.parametrize("invalid_max_items", [0, -10])
    def test_rejects_non_positive_max_items(self, invalid_max_items: int) -> None:
        with pytest.raises(ValidationError):
            RunConfig(max_items=invalid_max_items)

    def test_rejects_blank_locale(self) -> None:
        with pytest.raises(ValidationError):
            RunConfig(locale="   ")


class TestStoreItem:
    def test_serialization_round_trip(self) -> None:
        optimized_at = datetime(2026, 12, 1, 12, 30, 0, tzinfo=UTC)
        item = StoreItem(
            external_id="sku-100",
            platform="woocommerce",
            title="Ceramic Pour-Over Dripper",
            description="Handcrafted ceramic dripper for clean pour-over coffee.",
            url="https://shop.example.com/products/ceramic-dripper",
            category="Brewing Gear",
            locale="en",
            current_seo=SEOMetadata(
                meta_title="Ceramic Pour-Over Dripper | Example Shop",
                meta_description=(
                    "Brew clean pour-over coffee with our handcrafted ceramic dripper."
                ),
                focus_keyword="ceramic pour-over dripper",
                slug="ceramic-dripper",
            ),
            last_optimized_at=optimized_at,
        )

        raw_json = item.model_dump_json()
        restored = StoreItem.model_validate_json(raw_json)

        assert restored == item
        assert restored.last_optimized_at == optimized_at
        assert restored.current_seo.focus_keyword == "ceramic pour-over dripper"

    def test_defaults_and_unoptimized_empty_seo(self) -> None:
        item = _make_store_item(
            category="   ",
            current_seo=SEOMetadata(meta_title="   ", meta_description=""),
            last_optimized_at=None,
        )

        dumped = item.model_dump()
        assert dumped["locale"] == "en"
        assert dumped["category"] is None
        assert dumped["last_optimized_at"] is None
        assert item.current_seo.meta_title == ""
        assert item.current_seo.meta_description == ""
        assert item.current_seo.title_length == 0
        assert item.current_seo.description_length == 0

    def test_normalizes_non_utc_last_optimized_at_to_utc(self) -> None:
        tehran_tz = timezone(timedelta(hours=3, minutes=30))
        local_dt = datetime(2026, 12, 1, 15, 30, 0, tzinfo=tehran_tz)

        item_from_dt = _make_store_item(last_optimized_at=local_dt)
        item_from_iso = _make_store_item(last_optimized_at="2026-12-01T15:30:00+03:30")

        expected = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
        assert item_from_dt.last_optimized_at == expected
        assert item_from_dt.last_optimized_at is not None
        assert item_from_dt.last_optimized_at.tzinfo is UTC
        assert item_from_iso.last_optimized_at == expected
        assert item_from_iso.last_optimized_at is not None
        assert item_from_iso.last_optimized_at.tzinfo is UTC

    @pytest.mark.parametrize(
        "naive_value",
        [
            datetime(2026, 12, 1, 12, 0, 0),
            "2026-12-01T12:00:00",
        ],
    )
    def test_rejects_naive_last_optimized_at(self, naive_value: datetime | str) -> None:
        with pytest.raises(ValidationError):
            _make_store_item(last_optimized_at=naive_value)

    @pytest.mark.parametrize("field_name", ["external_id", "platform", "url", "locale"])
    def test_rejects_blank_required_identifiers(self, field_name: str) -> None:
        with pytest.raises(ValidationError):
            _make_store_item(**{field_name: "   \t  "})


class TestProtocols:
    def test_runtime_checkable_protocols(self) -> None:
        class DummyLocaleRules:
            locale_code = "en"

            def normalize(self, text: str) -> str:
                return text.strip()

            def validate(self, metadata: SEOMetadata) -> list[str]:
                return []

        class DummyAdapter:
            platform_name = "dummy"

            def fetch_items(self, limit: int | None = None) -> list[StoreItem]:
                return []

            def update_seo(self, item_id: str, metadata: SEOMetadata) -> None:
                return None

        class DummyLLM:
            def generate_seo(self, item: StoreItem, locale_rules: LocaleRuleSet) -> SEOProposal:
                return SEOProposal(metadata=item.current_seo)

        assert isinstance(DummyLocaleRules(), LocaleRuleSet)
        assert isinstance(DummyAdapter(), StoreAdapter)
        assert isinstance(DummyLLM(), LLMProvider)

    def test_incomplete_implementations_fail_protocol_checks(self) -> None:
        class MissingValidate:
            locale_code = "en"

            def normalize(self, text: str) -> str:
                return text

        class MissingUpdate:
            platform_name = "dummy"

            def fetch_items(self, limit: int | None = None) -> list[StoreItem]:
                return []

        class EmptyLLM:
            pass

        assert not isinstance(MissingValidate(), LocaleRuleSet)
        assert not isinstance(MissingUpdate(), StoreAdapter)
        assert not isinstance(EmptyLLM(), LLMProvider)
