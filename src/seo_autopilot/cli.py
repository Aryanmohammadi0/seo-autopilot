from __future__ import annotations

from contextlib import AbstractContextManager, ExitStack
from pathlib import Path
from typing import Annotated, Literal, cast

import httpx
import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from seo_autopilot.adapters.llm import OpenAICompatibleLLMProvider
from seo_autopilot.adapters.stores import WooCommerceAdapter
from seo_autopilot.config import LLMSettings, WooCommerceSettings, get_default_db_path
from seo_autopilot.core import (
    LLMProvider,
    LocaleRuleSet,
    OptimizationEngine,
    RunConfig,
    RunResult,
    SEOProposal,
    StoreAdapter,
    StoreItem,
)
from seo_autopilot.demo import DemoLLMProvider, DemoStoreAdapter
from seo_autopilot.locales import EnglishLocaleRules, get_locale_rules
from seo_autopilot.reporting import build_run_report, write_json_report
from seo_autopilot.storage import SQLiteStateStore

app = typer.Typer(
    name="seo-autopilot",
    help="Production-safe, CMS-agnostic SEO automation engine.",
    no_args_is_help=True,
)


class _NoOpLLMProvider:
    """Placeholder LLMProvider for rollback commands that never generate SEO."""

    def generate_seo(self, item: StoreItem, locale_rules: LocaleRuleSet) -> SEOProposal:
        raise RuntimeError("LLM generation is not available during rollback.")


def _build_store_adapter(
    platform: str,
    *,
    locale: str,
    seo_plugin: str,
    env_file: Path | None,
) -> StoreAdapter:
    normalized = platform.strip().lower()
    if normalized != "woocommerce":
        raise ValueError(f"Unsupported platform '{platform}'. Supported: woocommerce.")
    if seo_plugin not in {"rank_math", "yoast"}:
        raise ValueError(f"Unsupported seo-plugin '{seo_plugin}'. Supported: rank_math, yoast.")
    settings = WooCommerceSettings.from_env(env_file=env_file)
    return WooCommerceAdapter(
        base_url=settings.base_url,
        consumer_key=settings.consumer_key,
        consumer_secret=settings.consumer_secret,
        locale=locale,
        seo_plugin=cast(Literal["rank_math", "yoast"], seo_plugin),
    )


def _build_llm_provider(*, env_file: Path | None) -> LLMProvider:
    settings = LLMSettings.from_env(env_file=env_file)
    return OpenAICompatibleLLMProvider(
        api_key=settings.api_key,
        model=settings.model,
        base_url=settings.base_url,
        use_json_mode=settings.use_json_mode,
    )


def _render_run_result(result: RunResult, console: Console) -> None:
    mode_label = (
        "[bold yellow]DRY-RUN[/bold yellow]" if result.dry_run else "[bold green]LIVE[/bold green]"
    )

    summary = Table(show_header=False, box=None, padding=(0, 2))
    summary.add_column("Metric", style="bold cyan")
    summary.add_column("Value")
    summary.add_row("Run ID", result.run_id)
    summary.add_row("Mode", mode_label)
    summary.add_row("Scanned", str(result.scanned))
    summary.add_row("Updated", str(result.updated))
    summary.add_row("Skipped (Cooldown)", str(result.skipped_cooldown))
    summary.add_row("Skipped (No Change)", str(result.skipped_no_change))
    summary.add_row("Skipped (Invalid)", str(result.skipped_invalid))
    summary.add_row("Failed", str(result.failed))
    console.print(Panel(summary, title="SEO Autopilot Summary", expand=False))

    if result.diffs:
        diff_table = Table(title="Before / After SEO Diffs", show_lines=True)
        diff_table.add_column("Item ID", style="bold cyan", no_wrap=True)
        diff_table.add_column("Field", style="bold", no_wrap=True)
        diff_table.add_column("Before", style="red")
        diff_table.add_column("After", style="green")

        for diff in result.diffs:
            diff_table.add_row(
                diff.item_id,
                "Title",
                diff.before.meta_title or "(empty)",
                diff.after.meta_title,
            )
            diff_table.add_row(
                "",
                "Description",
                diff.before.meta_description or "(empty)",
                diff.after.meta_description,
            )
            diff_table.add_row(
                "",
                "Focus Keyword",
                diff.before.focus_keyword or "(none)",
                diff.after.focus_keyword or "(none)",
            )
            if diff.rationale:
                diff_table.add_row("", "Rationale", "", f"[dim]{diff.rationale}[/dim]")

        console.print(diff_table)

    if result.warnings:
        warn_lines = [
            f"[bold]{item_id}[/bold]: {'; '.join(messages)}"
            for item_id, messages in result.warnings.items()
        ]
        console.print(
            Panel(
                "\n".join(warn_lines),
                title="Validation Warnings",
                border_style="yellow",
                expand=False,
            )
        )

    if result.errors:
        error_lines = [
            f"[bold]{item_id}[/bold]: {message}" for item_id, message in result.errors.items()
        ]
        console.print(
            Panel(
                "\n".join(error_lines),
                title="Item Errors",
                border_style="red",
                expand=False,
            )
        )

    if not result.dry_run and result.updated > 0:
        console.print(
            f"\n[bold]Rollback command:[/bold] [cyan]seo-autopilot rollback {result.run_id}[/cyan]"
        )


def _exit_with_error(exc: Exception) -> None:
    Console(stderr=True).print(f"[bold red]Error:[/bold red] {escape(str(exc))}")
    raise typer.Exit(code=1) from exc


@app.command()
def run(
    platform: Annotated[
        str,
        typer.Option("--platform", help="Store platform adapter (currently: woocommerce)."),
    ] = "woocommerce",
    locale: Annotated[
        str,
        typer.Option("--locale", help="Target locale rule set (en or fa)."),
    ] = "en",
    seo_plugin: Annotated[
        str,
        typer.Option("--seo-plugin", help="WooCommerce SEO plugin (rank_math or yoast)."),
    ] = "rank_math",
    limit: Annotated[
        int,
        typer.Option("--limit", min=1, help="Maximum number of items to scan."),
    ] = 10,
    cooldown_days: Annotated[
        int,
        typer.Option("--cooldown-days", min=0, help="Skip items optimized within N days."),
    ] = 30,
    apply: Annotated[
        bool,
        typer.Option("--apply", help="Apply live updates to the store (default is dry-run)."),
    ] = False,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite state database (defaults to SEO_AUTOPILOT_DB)."),
    ] = None,
    env_file: Annotated[
        Path,
        typer.Option("--env-file", help="Optional .env file to load credentials from."),
    ] = Path(".env"),
    report: Annotated[
        Path | None,
        typer.Option("--report", help="Optional path to write a machine-readable JSON report."),
    ] = None,
) -> None:
    """Scan store items, generate SEO improvements, and optionally apply them."""
    console = Console()
    try:
        rules = get_locale_rules(locale)
        db_path = db if db is not None else get_default_db_path(env_file=env_file)
        llm = _build_llm_provider(env_file=env_file)
        adapter = _build_store_adapter(
            platform,
            locale=rules.locale_code,
            seo_plugin=seo_plugin,
            env_file=env_file,
        )
        config = RunConfig(
            dry_run=not apply,
            cooldown_days=cooldown_days,
            locale=rules.locale_code,
            max_items=limit,
        )
        with ExitStack() as stack:
            store = stack.enter_context(SQLiteStateStore(db_path))
            if isinstance(adapter, AbstractContextManager):
                stack.enter_context(adapter)
            engine = OptimizationEngine(adapter=adapter, llm=llm, rules=rules, store=store)
            result = engine.run(config)
        _render_run_result(result, console)
        if report is not None:
            report_payload = build_run_report(
                result,
                platform=adapter.platform_name,
                locale=rules.locale_code,
            )
            written_path = write_json_report(report_payload, report)
            console.print(f"[bold]JSON report written:[/bold] [cyan]{written_path}[/cyan]")
    except (ValueError, httpx.HTTPError, OSError) as exc:
        _exit_with_error(exc)


@app.command()
def rollback(
    run_id: Annotated[str, typer.Argument(help="Run ID to roll back.")],
    platform: Annotated[
        str,
        typer.Option("--platform", help="Store platform adapter (currently: woocommerce)."),
    ] = "woocommerce",
    seo_plugin: Annotated[
        str,
        typer.Option("--seo-plugin", help="WooCommerce SEO plugin (rank_math or yoast)."),
    ] = "rank_math",
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Path to SQLite state database (defaults to SEO_AUTOPILOT_DB)."),
    ] = None,
    env_file: Annotated[
        Path,
        typer.Option("--env-file", help="Optional .env file to load credentials from."),
    ] = Path(".env"),
) -> None:
    """Restore original SEO metadata for all applied items in a previous run."""
    console = Console()
    try:
        db_path = db if db is not None else get_default_db_path(env_file=env_file)
        adapter = _build_store_adapter(
            platform,
            locale="en",
            seo_plugin=seo_plugin,
            env_file=env_file,
        )
        with ExitStack() as stack:
            store = stack.enter_context(SQLiteStateStore(db_path))
            if isinstance(adapter, AbstractContextManager):
                stack.enter_context(adapter)
            engine = OptimizationEngine(
                adapter=adapter,
                llm=_NoOpLLMProvider(),
                rules=EnglishLocaleRules(),
                store=store,
            )
            restored = engine.rollback(run_id)
        console.print(
            f"[bold green]Rollback complete:[/bold green] restored {restored} item(s) "
            f"for run [cyan]{run_id}[/cyan]."
        )
    except (ValueError, httpx.HTTPError, OSError) as exc:
        _exit_with_error(exc)


@app.command()
def demo(
    locale: Annotated[
        str,
        typer.Option("--locale", help="Demo locale (en or fa)."),
    ] = "en",
    apply: Annotated[
        bool,
        typer.Option("--apply", help="Apply updates to the in-memory demo store."),
    ] = False,
    show_rollback: Annotated[
        bool,
        typer.Option(
            "--show-rollback",
            help="Immediately roll back after --apply to demonstrate safe recovery.",
        ),
    ] = False,
    report: Annotated[
        Path | None,
        typer.Option("--report", help="Optional path to write a machine-readable JSON report."),
    ] = None,
) -> None:
    """Run a 100% offline end-to-end demo with sample products and Rich diff output."""
    console = Console()
    try:
        rules = get_locale_rules(locale)
        adapter = DemoStoreAdapter(locale=rules.locale_code)
        llm = DemoLLMProvider()
        config = RunConfig(dry_run=not apply, cooldown_days=30, locale=rules.locale_code)
        rolled_back_count: int | None = None
        with SQLiteStateStore(":memory:") as store, adapter:
            engine = OptimizationEngine(adapter=adapter, llm=llm, rules=rules, store=store)
            result = engine.run(config)
            _render_run_result(result, console)
            if apply and show_rollback:
                rolled_back_count = engine.rollback(result.run_id)
                console.print(
                    f"[bold green]Demo rollback complete:[/bold green] restored "
                    f"{rolled_back_count} item(s) for run [cyan]{result.run_id}[/cyan]."
                )
        if report is not None:
            report_payload = build_run_report(
                result,
                platform=adapter.platform_name,
                locale=rules.locale_code,
                rolled_back_count=rolled_back_count,
            )
            written_path = write_json_report(report_payload, report)
            console.print(f"[bold]JSON report written:[/bold] [cyan]{written_path}[/cyan]")
    except (ValueError, OSError) as exc:
        _exit_with_error(exc)


def main() -> None:
    """Console script entry point for `seo-autopilot`."""
    app()
