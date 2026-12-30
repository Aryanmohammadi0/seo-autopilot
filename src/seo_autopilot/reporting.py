from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, Field

from seo_autopilot.core.engine import RunResult
from seo_autopilot.core.models import SEODiff


class RunReportSummary(BaseModel):
    """Aggregate item counters for a single optimization run."""

    scanned: int
    updated: int
    skipped_cooldown: int
    skipped_no_change: int
    skipped_invalid: int
    failed: int


class RunReport(BaseModel):
    """Versioned, secret-free machine-readable JSON report for CLI and CI pipelines."""

    schema_version: str = "1.0"
    generated_at: AwareDatetime
    run_id: str
    platform: str
    locale: str
    dry_run: bool
    summary: RunReportSummary
    diffs: list[SEODiff] = Field(default_factory=list)
    warnings: dict[str, list[str]] = Field(default_factory=dict)
    errors: dict[str, str] = Field(default_factory=dict)
    rolled_back_count: int | None = None


def build_run_report(
    result: RunResult,
    *,
    platform: str,
    locale: str,
    rolled_back_count: int | None = None,
) -> RunReport:
    """Build a versioned RunReport from a RunResult without any credential fields."""
    return RunReport(
        generated_at=datetime.now(UTC),
        run_id=result.run_id,
        platform=platform,
        locale=locale,
        dry_run=result.dry_run,
        summary=RunReportSummary(
            scanned=result.scanned,
            updated=result.updated,
            skipped_cooldown=result.skipped_cooldown,
            skipped_no_change=result.skipped_no_change,
            skipped_invalid=result.skipped_invalid,
            failed=result.failed,
        ),
        diffs=result.diffs,
        warnings=result.warnings,
        errors=result.errors,
        rolled_back_count=rolled_back_count,
    )


def write_json_report(report: RunReport, path: Path | str) -> Path:
    """Atomically write `report` as UTF-8 JSON into `path` using a same-directory temp file."""
    target = Path(path)
    if target.exists() and target.is_dir():
        raise IsADirectoryError(f"Report path '{target}' is a directory, not a file.")

    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise

    return target
