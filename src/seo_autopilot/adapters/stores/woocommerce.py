from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from seo_autopilot.adapters._retry import (
    RetryPolicy,
    execute_with_retry,
    extract_httpx_retry_after,
    is_retryable_httpx_error,
)
from seo_autopilot.core.models import SEOMetadata, StoreItem

SEOPlugin = Literal["rank_math", "yoast"]


@dataclass(frozen=True, slots=True)
class _SEOPluginKeys:
    title: str
    description: str
    focus_keyword: str


_SEO_PLUGIN_KEYS: dict[str, _SEOPluginKeys] = {
    "rank_math": _SEOPluginKeys(
        title="rank_math_title",
        description="rank_math_description",
        focus_keyword="rank_math_focus_keyword",
    ),
    "yoast": _SEOPluginKeys(
        title="_yoast_wpseo_title",
        description="_yoast_wpseo_metadesc",
        focus_keyword="_yoast_wpseo_focuskw",
    ),
}


def _as_str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _parse_total_pages(header_value: str | None) -> int | None:
    if header_value is None:
        return None
    try:
        parsed = int(header_value.strip())
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


class WooCommerceAdapter:
    """WooCommerce REST API v3 adapter supporting Rank Math and Yoast SEO metadata."""

    def __init__(
        self,
        base_url: str,
        consumer_key: str,
        consumer_secret: str,
        locale: str = "en",
        seo_plugin: SEOPlugin = "rank_math",
        status: str = "publish",
        timeout: float = 30.0,
        per_page: int = 50,
        client: httpx.Client | None = None,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        cleaned_url = base_url.strip().rstrip("/")
        parsed_url = urlparse(cleaned_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError("base_url must be a valid http:// or https:// URL.")

        cleaned_key = consumer_key.strip()
        cleaned_secret = consumer_secret.strip()
        if not cleaned_key or not cleaned_secret:
            raise ValueError("consumer_key and consumer_secret must not be empty.")

        cleaned_locale = locale.strip()
        if not cleaned_locale:
            raise ValueError("locale must not be empty.")

        plugin_keys = _SEO_PLUGIN_KEYS.get(seo_plugin)
        if plugin_keys is None:
            supported = ", ".join(sorted(_SEO_PLUGIN_KEYS))
            raise ValueError(f"Unsupported seo_plugin '{seo_plugin}'. Supported: {supported}.")

        self.base_url = cleaned_url
        self._auth = (cleaned_key, cleaned_secret)
        self.locale = cleaned_locale
        self.seo_plugin = seo_plugin
        self._meta_keys = plugin_keys
        self.status = status.strip() or "publish"
        self.per_page = max(1, min(per_page, 100))
        self.retry_policy = retry_policy if retry_policy is not None else RetryPolicy()
        self._sleep = sleep
        self._owns_client = client is None
        self._client = client if client is not None else httpx.Client(timeout=timeout)

    @property
    def platform_name(self) -> str:
        return "woocommerce"

    def __enter__(self) -> WooCommerceAdapter:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _request_with_retry(self, operation: Callable[[], httpx.Response]) -> httpx.Response:
        def _run() -> httpx.Response:
            response = operation()
            response.raise_for_status()
            return response

        kwargs: dict[str, Any] = {
            "policy": self.retry_policy,
            "is_retryable": lambda exc: is_retryable_httpx_error(exc, self.retry_policy),
            "extract_retry_after": extract_httpx_retry_after,
        }
        if self._sleep is not None:
            kwargs["sleep"] = self._sleep
        return execute_with_retry(_run, **kwargs)

    def fetch_items(self, limit: int | None = 50) -> list[StoreItem]:
        if limit is not None and limit <= 0:
            return []

        items: list[StoreItem] = []
        page = 1
        endpoint = f"{self.base_url}/wp-json/wc/v3/products"

        while True:
            page_size = self.per_page if limit is None else min(self.per_page, limit - len(items))
            response = self._request_with_retry(
                lambda ps=page_size, pg=page: self._client.get(
                    endpoint,
                    params={
                        "status": self.status,
                        "per_page": ps,
                        "page": pg,
                    },
                    auth=self._auth,
                )
            )

            raw_products = response.json()
            if not isinstance(raw_products, list) or not raw_products:
                break

            for product in raw_products:
                items.append(self._map_product(product))
                if limit is not None and len(items) >= limit:
                    return items

            total_pages = _parse_total_pages(response.headers.get("X-WP-TotalPages"))
            if total_pages is not None and page >= total_pages:
                break

            page += 1

        return items

    def update_seo(self, item_id: str, metadata: SEOMetadata) -> None:
        cleaned_id = item_id.strip()
        if not cleaned_id:
            raise ValueError("item_id must not be empty.")
        if any(char in cleaned_id for char in ("/", "\\", "?", "#")) or ".." in cleaned_id:
            raise ValueError(f"Invalid item_id '{item_id}': contains path/URL-unsafe characters.")

        payload = {
            "meta_data": [
                {"key": self._meta_keys.title, "value": metadata.meta_title},
                {"key": self._meta_keys.description, "value": metadata.meta_description},
                {"key": self._meta_keys.focus_keyword, "value": metadata.focus_keyword or ""},
            ]
        }
        url = f"{self.base_url}/wp-json/wc/v3/products/{cleaned_id}"
        self._request_with_retry(lambda: self._client.put(url, json=payload, auth=self._auth))

    def _map_product(self, product: dict[str, Any]) -> StoreItem:
        meta_lookup: dict[str, Any] = {}
        raw_meta = product.get("meta_data")
        if isinstance(raw_meta, list):
            for entry in raw_meta:
                if isinstance(entry, dict) and isinstance(entry.get("key"), str):
                    meta_lookup[entry["key"]] = entry.get("value")

        raw_categories = product.get("categories")
        category: str | None = None
        if isinstance(raw_categories, list) and raw_categories:
            first_cat = raw_categories[0]
            if isinstance(first_cat, dict) and isinstance(first_cat.get("name"), str):
                category = first_cat["name"].strip() or None

        focus_kw = _as_str(meta_lookup.get(self._meta_keys.focus_keyword)).strip() or None
        raw_slug = product.get("slug")
        slug = raw_slug.strip() or None if isinstance(raw_slug, str) else None

        return StoreItem(
            external_id=str(product["id"]),
            platform=self.platform_name,
            title=_as_str(product.get("name")),
            description=_as_str(product.get("description"))
            or _as_str(product.get("short_description")),
            url=_as_str(product.get("permalink")),
            category=category,
            locale=self.locale,
            current_seo=SEOMetadata(
                meta_title=_as_str(meta_lookup.get(self._meta_keys.title)),
                meta_description=_as_str(meta_lookup.get(self._meta_keys.description)),
                focus_keyword=focus_kw,
                slug=slug,
            ),
        )
