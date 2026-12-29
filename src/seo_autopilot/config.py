from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


def load_env(env_file: Path | str | None = None) -> None:
    """Load environment variables from `env_file` if it exists without overriding process env."""
    if env_file is None:
        return
    path = Path(env_file)
    if path.is_file():
        load_dotenv(dotenv_path=path, override=False)


def _parse_bool(raw: str | None, *, var_name: str, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise ValueError(f"Invalid boolean value for {var_name}: '{raw}'. Use 'true' or 'false'.")


def _require_env(var_names: tuple[str, ...]) -> dict[str, str]:
    values: dict[str, str] = {}
    missing: list[str] = []
    for name in var_names:
        raw = os.getenv(name)
        if raw is None or not raw.strip():
            missing.append(name)
        else:
            values[name] = raw.strip()
    if missing:
        joined = ", ".join(missing)
        raise ValueError(f"Missing required environment variable(s): {joined}.")
    return values


class WooCommerceSettings(BaseModel):
    """Configuration required to connect to a WooCommerce REST API v3 store."""

    base_url: str
    consumer_key: str
    consumer_secret: str

    @classmethod
    def from_env(cls, env_file: Path | str | None = None) -> WooCommerceSettings:
        load_env(env_file)
        values = _require_env(("WC_BASE_URL", "WC_CONSUMER_KEY", "WC_CONSUMER_SECRET"))
        return cls(
            base_url=values["WC_BASE_URL"],
            consumer_key=values["WC_CONSUMER_KEY"],
            consumer_secret=values["WC_CONSUMER_SECRET"],
        )


class LLMSettings(BaseModel):
    """Configuration for the OpenAI-compatible LLM provider."""

    api_key: str
    base_url: str | None = None
    model: str = "gpt-4o-mini"
    use_json_mode: bool = True

    @classmethod
    def from_env(cls, env_file: Path | str | None = None) -> LLMSettings:
        load_env(env_file)
        values = _require_env(("OPENAI_API_KEY",))
        raw_base_url = os.getenv("OPENAI_BASE_URL")
        base_url = raw_base_url.strip() if raw_base_url and raw_base_url.strip() else None
        raw_model = os.getenv("OPENAI_MODEL")
        model = raw_model.strip() if raw_model and raw_model.strip() else "gpt-4o-mini"
        use_json_mode = _parse_bool(
            os.getenv("OPENAI_JSON_MODE"),
            var_name="OPENAI_JSON_MODE",
            default=True,
        )
        return cls(
            api_key=values["OPENAI_API_KEY"],
            base_url=base_url,
            model=model,
            use_json_mode=use_json_mode,
        )


def get_default_db_path(env_file: Path | str | None = None) -> Path:
    """Return the SQLite state DB path from `SEO_AUTOPILOT_DB` or default `.seo_autopilot.db`."""
    load_env(env_file)
    raw = os.getenv("SEO_AUTOPILOT_DB")
    if raw and raw.strip():
        return Path(raw.strip())
    return Path(".seo_autopilot.db")
