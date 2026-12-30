from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from seo_autopilot.adapters import RetryPolicy
from seo_autopilot.adapters.stores import WooCommerceAdapter
from seo_autopilot.core import (
    LocaleRuleSet,
    OptimizationEngine,
    RunConfig,
    SEOMetadata,
    SEOProposal,
    StoreAdapter,
    StoreItem,
)
from seo_autopilot.locales import PersianLocaleRules
from seo_autopilot.storage import SQLiteStateStore

_BASE_URL = "https://shop.example.com"
_KEY = "ck_test_123"
_SECRET = "cs_test_456"


def _expected_basic_auth(key: str = _KEY, secret: str = _SECRET) -> str:
    token = base64.b64encode(f"{key}:{secret}".encode()).decode("ascii")
    return f"Basic {token}"


def _wc_product(
    product_id: int = 101,
    *,
    name: str = "Ceramic Pour-Over Dripper",
    slug: str = "ceramic-dripper",
    description: str = "<p>Handcrafted ceramic dripper.</p>",
    short_description: str = "<p>Short fallback description.</p>",
    categories: list[dict[str, Any]] | None = None,
    meta_data: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": product_id,
        "name": name,
        "slug": slug,
        "permalink": f"{_BASE_URL}/product/{slug}/",
        "description": description,
        "short_description": short_description,
        "categories": categories if categories is not None else [{"id": 7, "name": "Brewing"}],
        "meta_data": meta_data if meta_data is not None else [],
    }


def _make_adapter(
    handler: Any,
    *,
    seo_plugin: Any = "rank_math",
    locale: str = "en",
    per_page: int = 50,
    base_url: str = _BASE_URL,
    retry_policy: RetryPolicy | None = None,
    sleep: Any = None,
) -> tuple[WooCommerceAdapter, httpx.Client]:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = WooCommerceAdapter(
        base_url=base_url,
        consumer_key=_KEY,
        consumer_secret=_SECRET,
        locale=locale,
        seo_plugin=seo_plugin,
        per_page=per_page,
        client=client,
        retry_policy=retry_policy,
        sleep=sleep if sleep is not None else (lambda _delay: None),
    )
    return adapter, client


class TestWooCommerceAdapterInit:
    def test_protocol_compliance_and_normalization(self) -> None:
        adapter, client = _make_adapter(
            lambda _req: httpx.Response(200, json=[]),
            base_url="  https://shop.example.com///  ",
            per_page=500,
        )
        try:
            assert isinstance(adapter, StoreAdapter)
            assert adapter.platform_name == "woocommerce"
            assert adapter.base_url == "https://shop.example.com"
            assert adapter.per_page == 100
        finally:
            client.close()

        clamped_low, low_client = _make_adapter(
            lambda _req: httpx.Response(200, json=[]),
            per_page=0,
        )
        try:
            assert clamped_low.per_page == 1
        finally:
            low_client.close()

    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            (
                {"base_url": "   ", "consumer_key": _KEY, "consumer_secret": _SECRET},
                "base_url",
            ),
            (
                {
                    "base_url": "ftp://shop.example.com",
                    "consumer_key": _KEY,
                    "consumer_secret": _SECRET,
                },
                "base_url",
            ),
            (
                {"base_url": "https://", "consumer_key": _KEY, "consumer_secret": _SECRET},
                "base_url",
            ),
            (
                {"base_url": _BASE_URL, "consumer_key": "  ", "consumer_secret": _SECRET},
                "consumer_key",
            ),
            (
                {"base_url": _BASE_URL, "consumer_key": _KEY, "consumer_secret": ""},
                "consumer_secret",
            ),
            (
                {
                    "base_url": _BASE_URL,
                    "consumer_key": _KEY,
                    "consumer_secret": _SECRET,
                    "seo_plugin": "aioseo",
                },
                "Unsupported seo_plugin",
            ),
        ],
    )
    def test_constructor_validation(self, kwargs: dict[str, Any], match: str) -> None:
        with pytest.raises(ValueError, match=match):
            WooCommerceAdapter(**kwargs)

    def test_context_manager_does_not_close_injected_client(self) -> None:
        adapter, client = _make_adapter(lambda _req: httpx.Response(200, json=[]))
        try:
            with adapter as ctx:
                assert ctx is adapter
            assert client.is_closed is False
        finally:
            client.close()

    def test_context_manager_closes_internal_client(self) -> None:
        with WooCommerceAdapter(
            base_url=_BASE_URL,
            consumer_key=_KEY,
            consumer_secret=_SECRET,
        ) as adapter:
            assert adapter._client.is_closed is False
        assert adapter._client.is_closed is True


class TestWooCommerceFetchItems:
    def test_rank_math_mapping_fallbacks_and_limit_zero(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            assert request.headers["Authorization"] == _expected_basic_auth()
            return httpx.Response(
                200,
                headers={"X-WP-TotalPages": "1"},
                json=[
                    _wc_product(
                        101,
                        description="",
                        short_description="<p>Fallback short desc</p>",
                        categories=[{"id": 1, "name": "Coffee Gear"}, {"id": 2, "name": "Other"}],
                        meta_data=[
                            {"key": "rank_math_title", "value": "Ceramic Dripper | Shop"},
                            {"key": "rank_math_description", "value": None},
                            {"key": "rank_math_focus_keyword", "value": "   "},
                        ],
                    ),
                    _wc_product(
                        102,
                        slug="",
                        categories=[],
                        meta_data=[
                            {"key": "rank_math_title", "value": ["unexpected-list"]},
                            {"key": "rank_math_description", "value": "Valid desc"},
                            {"key": "rank_math_focus_keyword", "value": "pour over"},
                        ],
                    ),
                ],
            )

        adapter, client = _make_adapter(handler, seo_plugin="rank_math", locale="en")
        try:
            assert adapter.fetch_items(limit=0) == []
            assert adapter.fetch_items(limit=-5) == []
            assert requests == []

            items = adapter.fetch_items(limit=10)
            assert len(requests) == 1
            assert len(items) == 2

            first, second = items
            assert first.external_id == "101"
            assert first.platform == "woocommerce"
            assert first.category == "Coffee Gear"
            assert first.description == "<p>Fallback short desc</p>"
            assert first.current_seo.meta_title == "Ceramic Dripper | Shop"
            assert first.current_seo.meta_description == ""
            assert first.current_seo.focus_keyword is None
            assert first.current_seo.slug == "ceramic-dripper"

            assert second.external_id == "102"
            assert second.category is None
            assert second.current_seo.meta_title == ""
            assert second.current_seo.meta_description == "Valid desc"
            assert second.current_seo.focus_keyword == "pour over"
            assert second.current_seo.slug is None
        finally:
            client.close()

    def test_yoast_mapping(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"X-WP-TotalPages": "1"},
                json=[
                    _wc_product(
                        201,
                        meta_data=[
                            {"key": "_yoast_wpseo_title", "value": "Yoast Title"},
                            {"key": "_yoast_wpseo_metadesc", "value": "Yoast Meta Description"},
                            {"key": "_yoast_wpseo_focuskw", "value": "yoast keyword"},
                        ],
                    )
                ],
            )

        adapter, client = _make_adapter(handler, seo_plugin="yoast")
        try:
            items = adapter.fetch_items(limit=5)
            assert len(items) == 1
            assert items[0].current_seo.meta_title == "Yoast Title"
            assert items[0].current_seo.meta_description == "Yoast Meta Description"
            assert items[0].current_seo.focus_keyword == "yoast keyword"
        finally:
            client.close()

    def test_pagination_respects_limit_and_total_pages(self) -> None:
        seen_params: list[dict[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            seen_params.append(params)
            page = int(params["page"])
            per_page = int(params["per_page"])
            start_id = (page - 1) * 2 + 1
            products = [
                _wc_product(start_id + idx, slug=f"p-{start_id + idx}") for idx in range(per_page)
            ]
            return httpx.Response(200, headers={"X-WP-TotalPages": "5"}, json=products)

        adapter, client = _make_adapter(handler, per_page=2)
        try:
            items = adapter.fetch_items(limit=3)
            assert [item.external_id for item in items] == ["1", "2", "3"]
            assert seen_params == [
                {"status": "publish", "per_page": "2", "page": "1"},
                {"status": "publish", "per_page": "1", "page": "2"},
            ]
        finally:
            client.close()

    def test_pagination_stops_at_total_pages_and_empty_page(self) -> None:
        pages_requested: list[int] = []

        def total_pages_handler(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params["page"])
            pages_requested.append(page)
            return httpx.Response(
                200,
                headers={"X-WP-TotalPages": "2"},
                json=[_wc_product(page, slug=f"item-{page}")],
            )

        adapter, client = _make_adapter(total_pages_handler, per_page=2)
        try:
            items = adapter.fetch_items(limit=None)
            assert [item.external_id for item in items] == ["1", "2"]
            assert pages_requested == [1, 2]
        finally:
            client.close()

        empty_stop_pages: list[int] = []

        def empty_page_handler(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params["page"])
            empty_stop_pages.append(page)
            if page == 1:
                return httpx.Response(200, json=[_wc_product(10, slug="item-10")])
            return httpx.Response(200, json=[])

        adapter2, client2 = _make_adapter(empty_page_handler, per_page=2)
        try:
            items = adapter2.fetch_items(limit=10)
            assert [item.external_id for item in items] == ["10"]
            assert empty_stop_pages == [1, 2]
        finally:
            client2.close()


class TestWooCommerceUpdateAndErrors:
    @pytest.mark.parametrize(
        ("seo_plugin", "expected_keys"),
        [
            (
                "rank_math",
                ("rank_math_title", "rank_math_description", "rank_math_focus_keyword"),
            ),
            (
                "yoast",
                ("_yoast_wpseo_title", "_yoast_wpseo_metadesc", "_yoast_wpseo_focuskw"),
            ),
        ],
    )
    def test_update_seo_sends_only_meta_data_with_basic_auth(
        self,
        seo_plugin: Any,
        expected_keys: tuple[str, str, str],
    ) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json={"id": 42})

        adapter, client = _make_adapter(handler, seo_plugin=seo_plugin)
        try:
            adapter.update_seo(
                "42",
                SEOMetadata(
                    meta_title="New SEO Title",
                    meta_description="New SEO Description",
                    focus_keyword=None,
                    slug="must-never-be-sent",
                ),
            )
        finally:
            client.close()

        assert len(captured) == 1
        req = captured[0]
        assert req.method == "PUT"
        assert req.url.path == "/wp-json/wc/v3/products/42"
        assert req.headers["Authorization"] == _expected_basic_auth()

        body = json.loads(req.content.decode("utf-8"))
        assert list(body.keys()) == ["meta_data"]
        assert body["meta_data"] == [
            {"key": expected_keys[0], "value": "New SEO Title"},
            {"key": expected_keys[1], "value": "New SEO Description"},
            {"key": expected_keys[2], "value": ""},
        ]

    def test_update_seo_rejects_blank_item_id(self) -> None:
        called = False

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(200, json={})

        adapter, client = _make_adapter(handler)
        try:
            with pytest.raises(ValueError, match="item_id must not be empty"):
                adapter.update_seo(
                    "   ",
                    SEOMetadata(meta_title="Title", meta_description="Description"),
                )
            assert called is False
        finally:
            client.close()

    @pytest.mark.parametrize(
        "bad_item_id",
        ["42/extra", "42\\extra", "42?force=true", "42#section", "../orders", "42..43"],
    )
    def test_update_seo_rejects_path_unsafe_item_id(self, bad_item_id: str) -> None:
        called = False

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(200, json={})

        adapter, client = _make_adapter(handler)
        try:
            with pytest.raises(ValueError, match="path/URL-unsafe"):
                adapter.update_seo(
                    bad_item_id,
                    SEOMetadata(meta_title="Title", meta_description="Description"),
                )
            assert called is False
        finally:
            client.close()

    @pytest.mark.parametrize("status_code", [400, 401, 403, 404, 422])
    def test_non_transient_4xx_does_not_retry(self, status_code: int) -> None:
        attempts = 0
        sleeps: list[float] = []

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            return httpx.Response(status_code, json={"message": "client error"})

        adapter, client = _make_adapter(
            handler,
            retry_policy=RetryPolicy(max_retries=3, base_delay=0.5, jitter_ratio=0.0),
            sleep=sleeps.append,
        )
        try:
            with pytest.raises(httpx.HTTPStatusError):
                adapter.fetch_items(limit=5)
            assert attempts == 1
            assert sleeps == []
        finally:
            client.close()

    def test_retries_429_with_retry_after_and_503_timeout_then_succeeds(self) -> None:
        get_attempts = 0
        put_attempts = 0
        sleeps: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal get_attempts, put_attempts
            if request.method == "GET":
                get_attempts += 1
                if get_attempts == 1:
                    return httpx.Response(429, headers={"Retry-After": "2"}, json={})
                return httpx.Response(
                    200,
                    headers={"X-WP-TotalPages": "1"},
                    json=[_wc_product(42, slug="item-42")],
                )
            put_attempts += 1
            if put_attempts == 1:
                return httpx.Response(503, json={"message": "busy"})
            if put_attempts == 2:
                raise httpx.ReadTimeout("timeout", request=request)
            return httpx.Response(200, json={"id": 42})

        adapter, client = _make_adapter(
            handler,
            retry_policy=RetryPolicy(max_retries=3, base_delay=1.0, jitter_ratio=0.0),
            sleep=sleeps.append,
        )
        try:
            items = adapter.fetch_items(limit=5)
            assert [item.external_id for item in items] == ["42"]
            assert get_attempts == 2

            adapter.update_seo(
                "42",
                SEOMetadata(meta_title="Recovered Title", meta_description="Recovered Description"),
            )
            assert put_attempts == 3
            assert sleeps == [2.0, 1.0, 2.0]
        finally:
            client.close()

    @pytest.mark.parametrize("status_code", [401, 404, 500])
    def test_http_errors_raise_status_error(self, status_code: int) -> None:
        adapter, client = _make_adapter(
            lambda _req: httpx.Response(status_code, json={"message": "error"})
        )
        try:
            with pytest.raises(httpx.HTTPStatusError):
                adapter.fetch_items(limit=5)
            with pytest.raises(httpx.HTTPStatusError):
                adapter.update_seo(
                    "42",
                    SEOMetadata(meta_title="Title", meta_description="Description"),
                )
        finally:
            client.close()


class TestWooCommerceEndToEnd:
    def test_engine_live_update_and_rollback_with_persian_rules(self) -> None:
        store_db: dict[str, dict[str, Any]] = {
            "501": _wc_product(
                501,
                name="شارژر 20W اپل iPhone 16",
                slug="apple-20w-charger",
                description="<p>شارژر اصلی 20W اپل مناسب iPhone 16</p>",
                meta_data=[
                    {"key": "rank_math_title", "value": "عنوان قبلی محصول"},
                    {"key": "rank_math_description", "value": "توضیحات قبلی محصول در فروشگاه."},
                    {"key": "rank_math_focus_keyword", "value": "شارژر قبلی"},
                ],
            )
        }
        put_payloads: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "GET" and request.url.path == "/wp-json/wc/v3/products":
                return httpx.Response(
                    200,
                    headers={"X-WP-TotalPages": "1"},
                    json=list(store_db.values()),
                )
            if request.method == "PUT" and request.url.path.startswith("/wp-json/wc/v3/products/"):
                product_id = request.url.path.rsplit("/", 1)[-1]
                payload = json.loads(request.content.decode("utf-8"))
                put_payloads.append(payload)
                store_db[product_id]["meta_data"] = payload["meta_data"]
                return httpx.Response(200, json=store_db[product_id])
            return httpx.Response(404)

        class _FakePersianLLM:
            def generate_seo(self, item: StoreItem, locale_rules: LocaleRuleSet) -> SEOProposal:
                assert locale_rules.locale_code == "fa"
                return SEOProposal(
                    metadata=SEOMetadata(
                        meta_title="خريد شارژر 20W اپل iPhone 16 برای گوشی ها",
                        meta_description=(
                            "شارژر اصلی 20W اپل مناسب iPhone 16 كه سريع شارژ می شود "
                            "و برای گوشی ها و تبلت های اپل گزينه عالی است."
                        ),
                        focus_keyword="شارژر 20W اپل",
                        slug="llm-must-not-change-slug",
                    ),
                    rationale="بهینه‌سازی عنوان و توضیحات متا برای جستجوی فارسی.",
                )

        adapter, client = _make_adapter(handler, seo_plugin="rank_math", locale="fa")
        try:
            with SQLiteStateStore(":memory:") as state_store:
                engine = OptimizationEngine(
                    adapter=adapter,
                    llm=_FakePersianLLM(),
                    rules=PersianLocaleRules(),
                    store=state_store,
                )

                result = engine.run(RunConfig(dry_run=False, cooldown_days=30, locale="fa"))
                assert result.scanned == 1
                assert result.updated == 1
                assert result.failed == 0
                assert len(put_payloads) == 1
                assert list(put_payloads[0].keys()) == ["meta_data"]

                updated_meta = {m["key"]: m["value"] for m in store_db["501"]["meta_data"]}
                assert "خرید" in updated_meta["rank_math_title"]
                assert "گوشی\u200cها" in updated_meta["rank_math_title"]
                assert "می\u200cشود" in updated_meta["rank_math_description"]
                assert store_db["501"]["slug"] == "apple-20w-charger"

                restored = engine.rollback(result.run_id)
                assert restored == 1
                assert len(put_payloads) == 2

                restored_meta = {m["key"]: m["value"] for m in store_db["501"]["meta_data"]}
                assert restored_meta == {
                    "rank_math_title": "عنوان قبلی محصول",
                    "rank_math_description": "توضیحات قبلی محصول در فروشگاه.",
                    "rank_math_focus_keyword": "شارژر قبلی",
                }
        finally:
            client.close()
