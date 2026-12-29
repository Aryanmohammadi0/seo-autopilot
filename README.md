# seo-autopilot

[![CI](https://github.com/Aryanmohammadi0/seo-autopilot/actions/workflows/ci.yml/badge.svg)](https://github.com/Aryanmohammadi0/seo-autopilot/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Production-safe, CMS-agnostic SEO automation engine in Python with dry-run diffs, per-item cooldowns, one-command SQLite rollbacks, and first-class English & Persian (`fa`) normalization.

---

## Why This Exists

Running LLM-generated metadata directly against a live e-commerce catalog is risky: prompts hallucinate specs, overwrite URL slugs, re-optimize the same products repeatedly, or leave no recovery path when a bad batch goes live.

`seo-autopilot` solves this with strict engineering guardrails:

- **Safe by default (`dry-run` first):** Every `run` previews Before/After diffs without touching the store unless `--apply` is explicitly passed.
- **One-command rollback (no LLM key required):** Every live update persists a before/after snapshot in local SQLite (WAL mode). `seo-autopilot rollback <run_id>` restores original metadata even if partial failures occur, and never calls an LLM API.
- **Per-item cooldown window:** Tracks optimization timestamps across both CMS metadata and local SQLite snapshots so recently optimized products are skipped (`--cooldown-days 30` by default).
- **Strict Pydantic v2 validation & slug protection:** Rejects blank/out-of-bounds metadata and raw HTML tags, isolates per-item LLM/HTTP failures without aborting the batch, and never overwrites live product slugs.
- **Hexagonal Architecture (Ports & Adapters):** The core engine depends strictly on `typing.Protocol` interfaces (`StoreAdapter`, `LLMProvider`, `StateStore`, `LocaleRuleSet`), keeping business logic 100% decoupled from HTTP clients, CMS schemas, and LLM SDKs.
- **First-class English (`en`) & Persian (`fa`) locale rules:** Pure-Python regex normalization converts Arabic Yeh/Kaf (`ي`/`ك` → `ی`/`ک`), fixes Persian half-space/ZWNJ boundaries (`می‌شود`, `گوشی‌ها`) without corrupting words like `قدیمی است` or `هایپرمارکت`, and preserves Latin product specs (`20W`, `iPhone 16`) verbatim.

---

## Architecture

```text
                        ┌──────────────────────────┐
                        │     CLI (Typer + Rich)   │
                        │  run | rollback | demo   │
                        └────────────┬─────────────┘
                                     │
                                     ▼
                        ┌──────────────────────────┐
                        │    OptimizationEngine    │
                        │   (src/seo_autopilot/    │
                        │         core/)           │
                        └────┬────┬────┬──────┬────┘
                             │    │    │      │
          ┌──────────────────┘    │    │      └───────────────────┐
          ▼                       ▼    ▼                          ▼
  ┌──────────────┐       ┌────────────┐ ┌────────────┐   ┌────────────────┐
  │ StoreAdapter │       │LLMProvider │ │ StateStore │   │ LocaleRuleSet  │
  │  (Protocol)  │       │ (Protocol) │ │ (Protocol) │   │   (Protocol)   │
  └──────┬───────┘       └─────┬──────┘ └─────┬──────┘   └───────┬────────┘
         │                     │              │                  │
         ▼                     ▼              ▼                  ▼
  ┌──────────────┐       ┌────────────┐ ┌────────────┐   ┌────────────────┐
  │ WooCommerce  │       │  OpenAI-   │ │   SQLite   │   │  English (en)  │
  │  (Rank Math  │       │ Compatible │ │  (WAL +    │   │  Persian (fa)  │
  │   & Yoast)   │       │  Provider  │ │ Snapshots) │   │  Pure Python   │
  └──────────────┘       └────────────┘ └────────────┘   └────────────────┘
```

---

## Try It Offline in 30 Seconds

No API keys, no store credentials, and no network access required:

```bash
git clone https://github.com/Aryanmohammadi0/seo-autopilot.git
cd seo-autopilot
uv sync

# English dry-run demo
uv run seo-autopilot demo

# Persian (fa) live demo with ZWNJ normalization + immediate rollback
uv run seo-autopilot demo --locale fa --apply --show-rollback
```

Sample output (`uv run seo-autopilot demo`):

```text
╭──────── SEO Autopilot Summary ────────╮
│  Run ID               a1b2c3d4e5f6    │
│  Mode                 DRY-RUN         │
│  Scanned              3               │
│  Updated              0               │
│  Skipped (Cooldown)   0               │
│  Skipped (No Change)  0               │
│  Skipped (Invalid)    0               │
│  Failed               0               │
╰───────────────────────────────────────╯
                          Before / After SEO Diffs
┏━━━━━━━━━━━┳━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Item ID   ┃ Field         ┃ Before                ┃ After                               ┃
┡━━━━━━━━━━━╇━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ demo-en-1 │ Title         │ charger               │ Apple 20W USB-C Power Adapter | ... │
│           │ Description   │ 20w charger buy now   │ Charge iPhone 16, iPad Pro, and ... │
│           │ Focus Keyword │ (none)                │ Apple 20W USB-C Power Adapter       │
│           │ Rationale     │                       │ Added full product model, device... │
└───────────┴───────────────┴───────────────────────┴─────────────────────────────────────┘
```

---

## Production Usage (WooCommerce)

### 1. Configure `.env`

Copy `.env.example` to `.env` and fill in your credentials:

```bash
cp .env.example .env
```

```dotenv
# OpenAI-compatible LLM provider (works with OpenAI, OpenRouter, Gemini, Ollama, proxies)
OPENAI_API_KEY=sk-...
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o-mini
OPENAI_JSON_MODE=true

# WooCommerce REST API v3
WC_BASE_URL=https://your-store.example.com
WC_CONSUMER_KEY=ck_...
WC_CONSUMER_SECRET=cs_...

# Local SQLite state & rollback snapshots
SEO_AUTOPILOT_DB=.seo_autopilot.db
```

### 2. Preview changes (dry-run default)

```bash
# Default: dry-run, WooCommerce + Rank Math, locale=en, limit=10
uv run seo-autopilot run

# Target Persian catalog with Yoast SEO
uv run seo-autopilot run --locale fa --seo-plugin yoast --limit 25
```

### 3. Apply live updates

```bash
uv run seo-autopilot run --apply --limit 10 --cooldown-days 30
```

Only SEO `meta_data` keys for the configured plugin (`rank_math_*` or `_yoast_wpseo_*`) are sent in the `PUT` payload—`slug`, `name`, `price`, and inventory fields are never touched.

### 4. Roll back a run

```bash
uv run seo-autopilot rollback <run_id>
```

Restores every applied item's original metadata from SQLite without needing `OPENAI_API_KEY`.

---

## Development & Testing

All tests are 100% offline (using `httpx.MockTransport`, in-memory SQLite, and fake LLM clients):

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

---

## Roadmap (v0.2)

- Shopify Admin API `StoreAdapter`
- Django ORM / REST `StoreAdapter`
- Scheduled batch runner & structured JSON/CSV report export

## License

MIT — see [LICENSE](LICENSE).
