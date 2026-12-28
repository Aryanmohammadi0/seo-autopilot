import pytest

from seo_autopilot.core.interfaces import LocaleRuleSet
from seo_autopilot.core.models import SEOMetadata
from seo_autopilot.locales import EnglishLocaleRules, PersianLocaleRules, get_locale_rules


class TestLocaleRegistry:
    def test_protocol_compliance_and_lookup(self) -> None:
        en = get_locale_rules("en")
        fa = get_locale_rules("  FA ")

        assert isinstance(en, EnglishLocaleRules)
        assert isinstance(fa, PersianLocaleRules)
        assert isinstance(en, LocaleRuleSet)
        assert isinstance(fa, LocaleRuleSet)
        assert en.locale_code == "en"
        assert fa.locale_code == "fa"

    def test_unsupported_locale_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="Unsupported locale"):
            get_locale_rules("de")


class TestEnglishLocaleRules:
    def test_normalize_collapses_whitespace_and_curly_quotes(self) -> None:
        rules = EnglishLocaleRules()
        raw = "  \u201cPremium\u201d   Chef\u2019s\n\tKnife   Set  "

        assert rules.normalize(raw) == '"Premium" Chef\'s Knife Set'

    def test_validate_valid_metadata_including_math_comparison(self) -> None:
        rules = EnglishLocaleRules()
        meta = SEOMetadata(
            meta_title="Fast Charger 20W (< 30 min Boost) | TechShop",
            meta_description=(
                "Charge from 0 to 50% in < 30 minutes with our compact 20W USB-C charger "
                "built for everyday travel and safe power delivery."
            ),
        )

        assert rules.validate(meta) == []

    def test_validate_rejects_empty_too_short_too_long_and_html(self) -> None:
        rules = EnglishLocaleRules()

        empty_errors = rules.validate(SEOMetadata(meta_title="", meta_description=""))
        assert len(empty_errors) == 2

        short_errors = rules.validate(
            SEOMetadata(meta_title="Short", meta_description="Too short.")
        )
        assert any("meta_title is too short" in err for err in short_errors)
        assert any("meta_description is too short" in err for err in short_errors)

        long_errors = rules.validate(SEOMetadata(meta_title="A" * 61, meta_description="B" * 161))
        assert any("meta_title is too long" in err for err in long_errors)
        assert any("meta_description is too long" in err for err in long_errors)

        html_errors = rules.validate(
            SEOMetadata(
                meta_title="Organic <b>Coffee</b> Beans",
                meta_description=(
                    "Freshly roasted single-origin beans with <script>alert(1)</script> "
                    "rich chocolate notes and smooth finish."
                ),
            )
        )
        assert any("meta_title must not contain HTML tags" in err for err in html_errors)
        assert any("meta_description must not contain HTML tags" in err for err in html_errors)


class TestPersianLocaleRules:
    def test_normalize_arabic_chars_zwnj_and_preserves_latin_digits(self) -> None:
        rules = PersianLocaleRules()
        raw = (
            "  خريد شارژر 20W اپل iPhone 16 كه سريع می شود و خراب نمی شود "
            "برای گوشی ها و کابل های اصلی  "
        )

        normalized = rules.normalize(raw)

        assert "\u064a" not in normalized
        assert "\u0643" not in normalized
        assert "20W" in normalized
        assert "iPhone 16" in normalized
        assert "می\u200cشود" in normalized
        assert "نمی\u200cشود" in normalized
        assert "گوشی\u200cها" in normalized
        assert "کابل\u200cهای" in normalized
        assert normalized.startswith("خرید")

    def test_normalize_does_not_corrupt_words_ending_in_mi_or_starting_with_ha(self) -> None:
        rules = PersianLocaleRules()

        assert rules.normalize("این مدل قدیمی است") == "این مدل قدیمی است"
        assert rules.normalize("فروشگاه هایپرمارکت آنلاین") == "فروشگاه هایپرمارکت آنلاین"
        assert rules.normalize("کتاب هادی منتشر شد") == "کتاب هادی منتشر شد"
        assert rules.normalize("می \u200c  رود") == "می\u200cرود"

    def test_validate_persian_bounds_and_html(self) -> None:
        rules = PersianLocaleRules()

        valid = SEOMetadata(
            meta_title="خرید شارژر 20W اپل iPhone 16 با گارانتی اصالت کالا و ارسال سریع",
            meta_description=(
                "شارژر اصلی 20W اپل مناسب iPhone 16 با شارژ سریع در کمتر از 30 دقیقه "
                "(< 30 min) همراه با گارانتی معتبر و ارسال فوری به سراسر کشور."
            ),
        )
        assert 60 < valid.title_length <= 65
        assert rules.validate(valid) == []

        too_long = SEOMetadata(
            meta_title="خ" * 66,
            meta_description="ت" * 161,
        )
        errors = rules.validate(too_long)
        assert any("meta_title is too long" in err for err in errors)
        assert any("meta_description is too long" in err for err in errors)

        html_meta = SEOMetadata(
            meta_title="خرید <span>گوشی</span> هوشمند جدید",
            meta_description=(
                "توضیحات کامل محصول با <b>کیفیت عالی</b> و گارانتی رسمی برای خرید آنلاین مطمئن."
            ),
        )
        html_errors = rules.validate(html_meta)
        assert any("meta_title must not contain HTML tags" in err for err in html_errors)
        assert any("meta_description must not contain HTML tags" in err for err in html_errors)
