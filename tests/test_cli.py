from __future__ import annotations

import json
import re
from pathlib import Path
from types import TracebackType

import pytest
from typer.testing import CliRunner

from seo_autopilot import cli
from seo_autopilot.config import LLMSettings, WooCommerceSettings, get_default_db_path
from seo_autopilot.core import LocaleRuleSet, SEOMetadata, SEOProposal, StoreItem

runner = CliRunner()


class _FakeWooStore:
    platform_name = "woocommerce"

    def __init__(self, items: list[StoreItem]) -> None:
        self._items = {item.external_id: item.model_copy(deep=True) for item in items}
        self._order = [item.external_id for item in items]
        self.update_calls: list[tuple[str, SEOMetadata]] = []

    def __enter__(self) -> _FakeWooStore:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        return None

    def fetch_items(self, limit: int | None = None) -> list[StoreItem]:
        ids = self._order if limit is None else self._order[:limit]
        return [self._items[item_id].model_copy(deep=True) for item_id in ids]

    def update_seo(self, item_id: str, metadata: SEOMetadata) -> None:
        self.update_calls.append((item_id, metadata))
        self._items[item_id].current_seo = metadata.model_copy(deep=True)

    def current_seo(self, item_id: str) -> SEOMetadata:
        return self._items[item_id].current_seo


class _FakeLLM:
    def generate_seo(self, item: StoreItem, locale_rules: LocaleRuleSet) -> SEOProposal:
        return SEOProposal(
            metadata=SEOMetadata(
                meta_title="Optimized Apple 20W USB-C Power Adapter",
                meta_description=(
                    "Fast and reliable Apple 20W USB-C Power Adapter built for everyday "
                    "charging across iPhone 16 and iPad devices."
                ),
                focus_keyword="Apple 20W USB-C Power Adapter",
                slug=item.current_seo.slug,
            ),
            rationale="Improved clarity and included product model specs.",
        )


def _sample_item() -> StoreItem:
    return StoreItem(
        external_id="wc-101",
        platform="woocommerce",
        title="Apple 20W USB-C Power Adapter",
        description="Compact 20W USB-C wall charger.",
        url="https://shop.example.com/product/apple-20w-adapter/",
        locale="en",
        current_seo=SEOMetadata(
            meta_title="Old Charger Title",
            meta_description="Old short description.",
            focus_keyword="charger",
            slug="apple-20w-adapter",
        ),
    )


class TestDemoCommand:
    def test_demo_en_dry_run(self) -> None:
        result = runner.invoke(cli.app, ["demo", "--locale", "en"])

        assert result.exit_code == 0
        assert "DRY-RUN" in result.output
        assert "Before / After SEO Diffs" in result.output
        assert "demo-en-1" in result.output
        assert "seo-autopilot rollback" not in result.output

    def test_demo_fa_applies_persian_normalization(self) -> None:
        result = runner.invoke(cli.app, ["demo", "--locale", "fa"])

        assert result.exit_code == 0
        assert "DRY-RUN" in result.output
        assert "demo-fa-1" in result.output
        assert "\u064a" not in result.output
        assert "\u0643" not in result.output
        assert "می\u200cکند" in result.output

    def test_demo_apply_and_show_rollback(self) -> None:
        result = runner.invoke(cli.app, ["demo", "--locale", "en", "--apply", "--show-rollback"])

        assert result.exit_code == 0
        assert "LIVE" in result.output
        assert "seo-autopilot rollback" in result.output
        assert "Demo rollback complete: restored 3 item(s)" in result.output


class TestRunAndRollbackCommands:
    def test_run_defaults_to_dry_run_without_mutating_store(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake_store = _FakeWooStore([_sample_item()])
        monkeypatch.setattr(cli, "_build_store_adapter", lambda *_a, **_kw: fake_store)
        monkeypatch.setattr(cli, "_build_llm_provider", lambda **_kw: _FakeLLM())

        db_path = tmp_path / "state.db"
        result = runner.invoke(cli.app, ["run", "--db", str(db_path)])

        assert result.exit_code == 0
        assert "DRY-RUN" in result.output
        assert "wc-101" in result.output
        assert "seo-autopilot rollback" not in result.output
        assert fake_store.update_calls == []
        assert fake_store.current_seo("wc-101").meta_title == "Old Charger Title"

    def test_run_apply_updates_store_and_rollback_works_without_openai_key(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake_store = _FakeWooStore([_sample_item()])
        monkeypatch.setattr(cli, "_build_store_adapter", lambda *_a, **_kw: fake_store)
        monkeypatch.setattr(cli, "_build_llm_provider", lambda **_kw: _FakeLLM())

        db_path = tmp_path / "state.db"
        run_res = runner.invoke(cli.app, ["run", "--apply", "--db", str(db_path)])

        assert run_res.exit_code == 0
        assert "LIVE" in run_res.output
        assert fake_store.current_seo("wc-101").meta_title == (
            "Optimized Apple 20W USB-C Power Adapter"
        )

        match = re.search(r"seo-autopilot rollback ([0-9a-f]+)", run_res.output)
        assert match is not None
        run_id = match.group(1)

        # Rollback must succeed even when OPENAI_API_KEY is absent from the environment.
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setattr(
            cli,
            "_build_llm_provider",
            lambda **_kw: pytest.fail("rollback must not initialize LLM provider"),
        )

        rb_res = runner.invoke(cli.app, ["rollback", run_id, "--db", str(db_path)])
        assert rb_res.exit_code == 0
        assert f"restored 1 item(s) for run {run_id}" in rb_res.output
        assert fake_store.current_seo("wc-101").meta_title == "Old Charger Title"
        assert fake_store.current_seo("wc-101").meta_description == "Old short description."

    def test_rollback_unknown_run_id_exits_cleanly(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake_store = _FakeWooStore([])
        monkeypatch.setattr(cli, "_build_store_adapter", lambda *_a, **_kw: fake_store)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        db_path = tmp_path / "state.db"
        result = runner.invoke(cli.app, ["rollback", "missing-run-id", "--db", str(db_path)])

        assert result.exit_code == 1
        assert "missing-run-id" in result.output
        assert "Traceback" not in result.output

    def test_run_missing_openai_key_fails_before_building_store_adapter(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setattr(
            cli,
            "_build_store_adapter",
            lambda *_a, **_kw: pytest.fail(
                "_build_store_adapter must not be called when LLM config fails"
            ),
        )

        missing_env = tmp_path / "does-not-exist.env"
        result = runner.invoke(
            cli.app,
            ["run", "--env-file", str(missing_env), "--db", str(tmp_path / "state.db")],
        )

        assert result.exit_code == 1
        assert "OPENAI_API_KEY" in result.output
        assert "Traceback" not in result.output

    def test_run_missing_wc_env_vars_exits_cleanly_listing_names(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        for var in ("WC_BASE_URL", "WC_CONSUMER_KEY", "WC_CONSUMER_SECRET"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-placeholder")

        missing_env = tmp_path / "does-not-exist.env"
        result = runner.invoke(
            cli.app,
            ["run", "--env-file", str(missing_env), "--db", str(tmp_path / "state.db")],
        )

        assert result.exit_code == 1
        assert "WC_BASE_URL" in result.output
        assert "WC_CONSUMER_KEY" in result.output
        assert "WC_CONSUMER_SECRET" in result.output
        assert "Traceback" not in result.output

    def test_error_message_escapes_rich_markup_brackets(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def _boom(**_kw: object) -> object:
            raise ValueError("Upstream [400] error: [invalid_token]")

        monkeypatch.setattr(cli, "_build_llm_provider", _boom)

        result = runner.invoke(cli.app, ["run", "--db", str(tmp_path / "state.db")])

        assert result.exit_code == 1
        assert "[400]" in result.output
        assert "[invalid_token]" in result.output
        assert "Traceback" not in result.output

    @pytest.mark.parametrize(
        "args",
        [
            ["run", "--locale", "de"],
            ["run", "--platform", "shopify"],
            ["rollback", "abc123", "--platform", "shopify"],
            ["demo", "--locale", "de"],
        ],
    )
    def test_invalid_locale_or_platform_returns_exit_code_1(
        self,
        args: list[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-placeholder")
        result = runner.invoke(cli.app, args)

        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Traceback" not in result.output


class TestConfigLoader:
    def test_loads_from_env_file_without_overriding_process_env(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        for var in (
            "WC_BASE_URL",
            "WC_CONSUMER_KEY",
            "WC_CONSUMER_SECRET",
            "OPENAI_API_KEY",
            "OPENAI_BASE_URL",
            "OPENAI_MODEL",
            "OPENAI_JSON_MODE",
            "SEO_AUTOPILOT_DB",
        ):
            monkeypatch.delenv(var, raising=False)

        env_file = tmp_path / ".env.test"
        env_file.write_text(
            "\n".join(
                [
                    "WC_BASE_URL=https://store.example.com",
                    "WC_CONSUMER_KEY=ck_from_file",
                    "WC_CONSUMER_SECRET=cs_from_file",
                    "OPENAI_API_KEY=sk_from_file",
                    "OPENAI_MODEL=gpt-4o",
                    "OPENAI_JSON_MODE=false",
                    "SEO_AUTOPILOT_DB=custom.db",
                ]
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("OPENAI_MODEL", "override-model")

        wc = WooCommerceSettings.from_env(env_file=env_file)
        llm = LLMSettings.from_env(env_file=env_file)
        db_path = get_default_db_path(env_file=env_file)

        assert wc.base_url == "https://store.example.com"
        assert wc.consumer_key == "ck_from_file"
        assert llm.api_key == "sk_from_file"
        assert llm.model == "override-model"
        assert llm.use_json_mode is False
        assert db_path == Path("custom.db")


class TestJsonReportExport:
    def test_demo_fa_report_creates_parents_writes_utf8_and_includes_rollback(
        self,
        tmp_path: Path,
    ) -> None:
        report_path = tmp_path / "reports" / "audit" / "fa_demo.json"
        result = runner.invoke(
            cli.app,
            [
                "demo",
                "--locale",
                "fa",
                "--apply",
                "--show-rollback",
                "--report",
                str(report_path),
            ],
        )

        assert result.exit_code == 0
        assert report_path.is_file()
        # No leftover temporary files from atomic write.
        assert list(report_path.parent.glob("*.tmp")) == []

        raw_text = report_path.read_text(encoding="utf-8")
        assert "خرید" in raw_text  # ensure_ascii=False preserves readable Persian text
        assert "OPENAI_API_KEY" not in raw_text
        assert "WC_CONSUMER_SECRET" not in raw_text

        data = json.loads(raw_text)
        assert data["schema_version"] == "1.0"
        assert data["platform"] == "demo"
        assert data["locale"] == "fa"
        assert data["dry_run"] is False
        assert data["summary"]["scanned"] == 3
        assert data["summary"]["updated"] == 3
        assert data["rolled_back_count"] == 3
        assert len(data["diffs"]) == 3

    def test_run_report_with_non_context_manager_adapter_and_no_secrets(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class _PlainAdapter:
            platform_name = "woocommerce"

            def __init__(self, item: StoreItem) -> None:
                self._item = item

            def fetch_items(self, limit: int | None = None) -> list[StoreItem]:
                return [self._item.model_copy(deep=True)]

            def update_seo(self, item_id: str, metadata: SEOMetadata) -> None:
                self._item.current_seo = metadata

        monkeypatch.setenv("OPENAI_API_KEY", "sk-super-secret-value")
        monkeypatch.setenv("WC_CONSUMER_SECRET", "cs-super-secret-value")
        monkeypatch.setattr(
            cli,
            "_build_store_adapter",
            lambda *_a, **_kw: _PlainAdapter(_sample_item()),
        )
        monkeypatch.setattr(cli, "_build_llm_provider", lambda **_kw: _FakeLLM())

        report_path = tmp_path / "run_report.json"
        db_path = tmp_path / "state.db"
        result = runner.invoke(
            cli.app,
            ["run", "--db", str(db_path), "--report", str(report_path)],
        )

        assert result.exit_code == 0
        raw_text = report_path.read_text(encoding="utf-8")
        assert "sk-super-secret-value" not in raw_text
        assert "cs-super-secret-value" not in raw_text

        data = json.loads(raw_text)
        assert data["schema_version"] == "1.0"
        assert data["platform"] == "woocommerce"
        assert data["dry_run"] is True
        assert data["summary"]["scanned"] == 1
        assert data["summary"]["updated"] == 0
        assert len(data["diffs"]) == 1
        assert data["rolled_back_count"] is None

    def test_report_pointing_to_directory_exits_cleanly_without_traceback(
        self,
        tmp_path: Path,
    ) -> None:
        result = runner.invoke(cli.app, ["demo", "--report", str(tmp_path)])

        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Traceback" not in result.output
