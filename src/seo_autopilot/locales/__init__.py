from seo_autopilot.core.interfaces import LocaleRuleSet
from seo_autopilot.locales.en import EnglishLocaleRules
from seo_autopilot.locales.fa import PersianLocaleRules

_LOCALE_REGISTRY: dict[str, type[EnglishLocaleRules] | type[PersianLocaleRules]] = {
    "en": EnglishLocaleRules,
    "fa": PersianLocaleRules,
}


def get_locale_rules(locale_code: str) -> LocaleRuleSet:
    """Return a LocaleRuleSet instance for the requested locale code."""
    normalized = locale_code.strip().lower()
    rule_cls = _LOCALE_REGISTRY.get(normalized)
    if rule_cls is None:
        supported = ", ".join(sorted(_LOCALE_REGISTRY))
        raise ValueError(f"Unsupported locale '{locale_code}'. Supported locales: {supported}.")
    return rule_cls()


__all__ = [
    "EnglishLocaleRules",
    "PersianLocaleRules",
    "get_locale_rules",
]
