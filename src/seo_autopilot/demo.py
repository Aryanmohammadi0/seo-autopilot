from __future__ import annotations

from types import TracebackType

from seo_autopilot.core.interfaces import LocaleRuleSet
from seo_autopilot.core.models import SEOMetadata, SEOProposal, StoreItem

_DEMO_ITEMS: dict[str, list[StoreItem]] = {
    "en": [
        StoreItem(
            external_id="demo-en-1",
            platform="demo",
            title="Apple 20W USB-C Power Adapter",
            description=(
                "Compact 20W USB-C wall charger supporting fast charging for iPhone 16, "
                "iPad Pro, and AirPods with built-in overcurrent protection."
            ),
            url="https://demo-shop.example.com/products/apple-20w-usb-c-adapter",
            category="Chargers",
            locale="en",
            current_seo=SEOMetadata(
                meta_title="charger",
                meta_description="20w charger buy now",
                focus_keyword=None,
                slug="apple-20w-usb-c-adapter",
            ),
        ),
        StoreItem(
            external_id="demo-en-2",
            platform="demo",
            title="Hario V60 Ceramic Pour-Over Dripper 02",
            description=(
                "Spiral-ribbed ceramic pour-over coffee dripper in size 02 for 1 to 4 cups, "
                "engineered for steady heat retention and clean extraction."
            ),
            url="https://demo-shop.example.com/products/hario-v60-ceramic-dripper-02",
            category="Coffee Gear",
            locale="en",
            current_seo=SEOMetadata(
                meta_title="V60",
                meta_description="",
                focus_keyword=None,
                slug="hario-v60-ceramic-dripper-02",
            ),
        ),
        StoreItem(
            external_id="demo-en-3",
            platform="demo",
            title="Sony WH-1000XM5 Wireless Noise-Canceling Headphones",
            description=(
                "Over-ear Bluetooth headphones with multi-microphone active noise cancellation, "
                "up to 30 hours of battery life, and multipoint pairing."
            ),
            url="https://demo-shop.example.com/products/sony-wh-1000xm5-headphones",
            category="Audio",
            locale="en",
            current_seo=SEOMetadata(
                meta_title="Sony headphones wireless",
                meta_description="Good headphones with bluetooth.",
                focus_keyword="headphones",
                slug="sony-wh-1000xm5-headphones",
            ),
        ),
    ],
    "fa": [
        StoreItem(
            external_id="demo-fa-1",
            platform="demo",
            title="شارژر دیواری 20W اپل مدل USB-C مناسب iPhone 16",
            description=(
                "آداپتور شارژر سریع 20W اپل با درگاه USB-C، مناسب برای گوشی‌های iPhone 16 و آیپد "
                "با محافظت در برابر نوسان برق."
            ),
            url="https://demo-shop.example.ir/product/apple-20w-usb-c-charger",
            category="شارژر و کابل",
            locale="fa",
            current_seo=SEOMetadata(
                meta_title="شارژر اپل",
                meta_description="فروش شارژر 20W",
                focus_keyword=None,
                slug="apple-20w-usb-c-charger",
            ),
        ),
        StoreItem(
            external_id="demo-fa-2",
            platform="demo",
            title="قهوه‌ساز دمی سرامیکی Hario V60 سایز 02",
            description=(
                "دریپر سرامیکی Hario V60 سایز 02 با طراحی شیاردار مارپیچ برای دم‌آوری شفاف و "
                "حفظ دمای یکنواخت برای ۱ تا ۴ فنجان قهوه."
            ),
            url="https://demo-shop.example.ir/product/hario-v60-ceramic-02",
            category="تجهیزات قهوه",
            locale="fa",
            current_seo=SEOMetadata(
                meta_title="V60 سرامیکی",
                meta_description="",
                focus_keyword=None,
                slug="hario-v60-ceramic-02",
            ),
        ),
        StoreItem(
            external_id="demo-fa-3",
            platform="demo",
            title="هدفون بی‌سیم Sony WH-1000XM5 با حذف نویز فعال",
            description=(
                "هدفون بلوتوثی روگوشی Sony WH-1000XM5 با حذف نویز فعال، باتری تا 30 ساعت و "
                "اتصال همزمان به دو دستگاه."
            ),
            url="https://demo-shop.example.ir/product/sony-wh-1000xm5",
            category="هدفون و صدا",
            locale="fa",
            current_seo=SEOMetadata(
                meta_title="هدفون سونی",
                meta_description="هدفون بلوتوث خوب سونی.",
                focus_keyword="هدفون",
                slug="sony-wh-1000xm5",
            ),
        ),
    ],
}

_DEMO_PROPOSALS: dict[str, SEOProposal] = {
    "demo-en-1": SEOProposal(
        metadata=SEOMetadata(
            meta_title="Apple 20W USB-C Power Adapter | Fast iPhone 16 Charger",
            meta_description=(
                "Charge iPhone 16, iPad Pro, and AirPods fast with the compact Apple 20W "
                "USB-C Power Adapter featuring built-in overcurrent protection."
            ),
            focus_keyword="Apple 20W USB-C Power Adapter",
            slug="apple-20w-usb-c-adapter",
        ),
        rationale="Added full product model, device compatibility, and key safety benefit.",
    ),
    "demo-en-2": SEOProposal(
        metadata=SEOMetadata(
            meta_title="Hario V60 Ceramic Pour-Over Dripper 02 (1-4 Cups)",
            meta_description=(
                "Brew clean, balanced coffee with the Hario V60 Ceramic Pour-Over Dripper 02. "
                "Spiral ribs and ceramic heat retention serve 1 to 4 cups."
            ),
            focus_keyword="Hario V60 Ceramic Dripper 02",
            slug="hario-v60-ceramic-dripper-02",
        ),
        rationale="Replaced sparse title and empty description with size and brewing details.",
    ),
    "demo-en-3": SEOProposal(
        metadata=SEOMetadata(
            meta_title="Sony WH-1000XM5 Wireless Noise-Canceling Headphones",
            meta_description=(
                "Experience Sony WH-1000XM5 over-ear wireless headphones with multi-mic active "
                "noise cancellation, 30-hour battery life, and multipoint pairing."
            ),
            focus_keyword="Sony WH-1000XM5 headphones",
            slug="sony-wh-1000xm5-headphones",
        ),
        rationale="Included exact model identifier and core noise-canceling and battery specs.",
    ),
    # Persian proposals intentionally include raw Arabic ي/ك and space-separated می / ها
    # so the engine demonstrates PersianLocaleRules normalization live.
    "demo-fa-1": SEOProposal(
        metadata=SEOMetadata(
            meta_title="خريد شارژر 20W اپل USB-C مناسب iPhone 16 و آیپد",
            meta_description=(
                "شارژر دیواری 20W اپل با درگاه USB-C كه گوشی ها و آیپد را سریع شارژ می كند "
                "و محافظت در برابر نوسان برق دارد."
            ),
            focus_keyword="شارژر 20W اپل",
            slug="apple-20w-usb-c-charger",
        ),
        rationale="مدل دقیق 20W، سازگاری با iPhone 16 و مزیت ایمنی به عنوان و توضیحات اضافه شد.",
    ),
    "demo-fa-2": SEOProposal(
        metadata=SEOMetadata(
            meta_title="قهوه ساز دمی سراميكی Hario V60 سایز 02 (1 تا 4 فنجان)",
            meta_description=(
                "دریپر سراميكی Hario V60 سایز 02 با طراحی شیاردار مارپیچ كه دمای قهوه ها را "
                "یکنواخت حفظ می كند و عصاره گيری شفافی می دهد."
            ),
            focus_keyword="دریپر Hario V60 سایز 02",
            slug="hario-v60-ceramic-02",
        ),
        rationale="توضیحات متا خالی تکمیل شد و برند، سایز 02 و کاربرد محصول مشخص گردید.",
    ),
    "demo-fa-3": SEOProposal(
        metadata=SEOMetadata(
            meta_title="خريد هدفون بی سیم Sony WH-1000XM5 با حذف نویز فعال",
            meta_description=(
                "هدفون روگوشی Sony WH-1000XM5 با حذف نویز فعال و باتری 30 ساعته كه همزمان "
                "به دو دستگاه متصل می شود و صدای شفافی ارائه می دهد."
            ),
            focus_keyword="هدفون Sony WH-1000XM5",
            slug="sony-wh-1000xm5",
        ),
        rationale="مدل دقیق Sony WH-1000XM5، حذف نویز فعال و شارژدهی 30 ساعته برجسته شد.",
    ),
}


class DemoStoreAdapter:
    """In-memory offline StoreAdapter with realistic EN and FA e-commerce products."""

    def __init__(self, locale: str = "en") -> None:
        normalized = locale.strip().lower()
        if normalized not in _DEMO_ITEMS:
            supported = ", ".join(sorted(_DEMO_ITEMS))
            raise ValueError(f"Unsupported demo locale '{locale}'. Supported: {supported}.")
        self.locale = normalized
        self._items = {
            item.external_id: item.model_copy(deep=True) for item in _DEMO_ITEMS[normalized]
        }
        self._order = [item.external_id for item in _DEMO_ITEMS[normalized]]

    @property
    def platform_name(self) -> str:
        return "demo"

    def __enter__(self) -> DemoStoreAdapter:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        return None

    def fetch_items(self, limit: int | None = None) -> list[StoreItem]:
        if limit is not None and limit <= 0:
            return []
        ids = self._order if limit is None else self._order[:limit]
        return [self._items[item_id].model_copy(deep=True) for item_id in ids]

    def update_seo(self, item_id: str, metadata: SEOMetadata) -> None:
        if item_id not in self._items:
            raise ValueError(f"Demo item '{item_id}' not found.")
        self._items[item_id].current_seo = metadata.model_copy(deep=True)


class DemoLLMProvider:
    """Deterministic offline LLMProvider returning curated proposals for demo products."""

    def generate_seo(self, item: StoreItem, locale_rules: LocaleRuleSet) -> SEOProposal:
        proposal = _DEMO_PROPOSALS.get(item.external_id)
        if proposal is None:
            raise ValueError(f"No demo proposal configured for item '{item.external_id}'.")
        return proposal.model_copy(deep=True)
