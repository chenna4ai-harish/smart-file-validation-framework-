"""Orchestrator for the PartnerFiles Schema Monitor — ties Requirements 1 & 2 together.

check_schema() is the in-memory function: resolve the target file, read its
current schema, locate a baseline (existing config, else bootstrap by walking
backward through prior months), diff the two, and always persist the current
snapshot as the new baseline. run_schema_check_report() wraps it and writes
diff.json + summary.txt to disk, mirroring report_writer.generate_reports
(core/report_writer.py) — "the one function that ties the flow together
end-to-end" for this feature, the same role generate_reports plays for SFVF's
Flow B.
"""

from __future__ import annotations

from pathlib import Path

from core.partner_config import resolve_file_format
from core.partner_models import PartnerFilesConfig, SchemaCheckResult
from core.partner_paths import list_matching_files, resolve_et_dir, walk_back_yymm
from core.schema_baseline_manager import (
    DEFAULT_BASELINES_DIR,
    BaselineNotFoundError,
    load_baseline,
    save_baseline,
)
from core.schema_diff import compare_schemas, format_diff_summary
from core.schema_readers import read_partner_schema

DEFAULT_OUTPUT_DIR = Path("reports/partner_schema")


class NoMatchingFilesError(Exception):
    """Raised when no file matches the resolved pattern for the target YYMM."""


def check_schema(
    config: PartnerFilesConfig,
    market: str,
    et: str,
    pattern: str,
    target_yymm: str,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
) -> SchemaCheckResult:
    """In-memory schema check — no report files written.

    Always persists the current snapshot as the new baseline, regardless of
    whether a diff could be computed, per the spec's "every read becomes the
    next baseline."
    """

    et_dir = resolve_et_dir(config.partnerfiles_root, market, et)
    file_format = resolve_file_format(config, market, et)

    current_files = list_matching_files(et_dir, pattern, target_yymm)
    if not current_files:
        raise NoMatchingFilesError(
            f"No files matched {pattern!r} for {market}/{et} {target_yymm}"
        )
    # First sorted match is canonical for v1 — a real multi-match scenario
    # would need explicit handling (see plan's Phase 4, deferred).
    current_snapshot = read_partner_schema(current_files[0], market, et, target_yymm, file_format)

    baseline = None
    baseline_status = "unavailable"
    is_bootstrap = False
    try:
        baseline = load_baseline(market, et, baselines_dir)
        baseline_status = "existing_config"
    except BaselineNotFoundError:
        for prior_yymm in walk_back_yymm(target_yymm, config.bootstrap_lookback_months):
            prior_files = list_matching_files(et_dir, pattern, prior_yymm)
            if prior_files:
                baseline = read_partner_schema(prior_files[0], market, et, prior_yymm, file_format)
                baseline_status = "bootstrapped"
                is_bootstrap = True
                break

    diff = None
    if baseline is not None:
        diff = compare_schemas(baseline, current_snapshot)
        if is_bootstrap:
            diff = diff.model_copy(update={"is_bootstrap_baseline": True})

    save_baseline(current_snapshot, baselines_dir)

    return SchemaCheckResult(
        snapshot=current_snapshot,
        baseline=baseline,
        diff=diff,
        baseline_status=baseline_status,
    )


def run_schema_check_report(
    config: PartnerFilesConfig,
    market: str,
    et: str,
    pattern: str,
    target_yymm: str,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
) -> dict[str, Path]:
    result = check_schema(config, market, et, pattern, target_yymm, baselines_dir)

    output_dir.mkdir(parents=True, exist_ok=True)
    diff_path = output_dir / "diff.json"
    summary_path = output_dir / "summary.txt"

    diff_path.write_text(
        result.diff.model_dump_json(indent=2) if result.diff else "null", encoding="utf-8"
    )
    summary_path.write_text(
        format_diff_summary(result.diff)
        if result.diff
        else f"No baseline available for {market}/{et} — nothing to compare "
        f"(searched back {config.bootstrap_lookback_months} month(s)).",
        encoding="utf-8",
    )

    return {"diff_report": diff_path, "summary_report": summary_path}
