"""Orchestrator for the PartnerFiles Schema Monitor — ties Requirements 1 & 2 together.

check_schema() is the in-memory function: resolve the target file, locate a
baseline FIRST (existing config, else bootstrap by walking backward through
prior months — itself a cold-start read, since no signature exists yet
either), then read the current file's schema USING that baseline's header
token signature to relocate the header (core/preamble_detector.py), diff the
two, and always persist the current snapshot as the new baseline. Baseline
lookup happens before reading the current file (not after, as it would
without header-drift detection) because locating this month's header needs
last month's token signature as an input, not just something to compare
against afterwards.

run_schema_check_report() wraps it and writes diff.json + summary.txt to
disk, mirroring report_writer.generate_reports (core/report_writer.py) — "the
one function that ties the flow together end-to-end" for this feature, the
same role generate_reports plays for SFVF's Flow B. It also catches
HeaderNotFoundError/LowConfidenceHeaderError to still write an explanatory
report (including candidate lines, for the low-confidence case) before
re-raising, rather than losing that detail to an uncaught exception.
"""

from __future__ import annotations

from pathlib import Path

from core.partner_config import resolve_encoding_hint, resolve_file_format, resolve_header_override
from core.partner_models import HeaderDetectionOutcome, PartnerFilesConfig, SchemaCheckResult
from core.partner_paths import list_matching_files, resolve_et_dir, walk_back_yymm
from core.schema_baseline_manager import (
    DEFAULT_BASELINES_DIR,
    BaselineNotFoundError,
    load_baseline,
    save_baseline,
)
from core.schema_diff import compare_schemas, format_diff_summary
from core.schema_readers import HeaderNotFoundError, LowConfidenceHeaderError, read_partner_schema

DEFAULT_OUTPUT_DIR = Path("reports/partner_schema")


class NoMatchingFilesError(Exception):
    """Raised when no file matches the resolved pattern for the target YYMM."""


def check_schema(
    config: PartnerFilesConfig,
    market: str,
    partner_code: str,
    et: str,
    pattern: str,
    target_yymm: str,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
) -> SchemaCheckResult:
    """In-memory schema check — no report files written.

    Always persists the current snapshot as the new baseline, regardless of
    whether a diff could be computed, per the spec's "every read becomes the
    next baseline." Raises HeaderNotFoundError (SCHEMA_MISMATCH) or
    LowConfidenceHeaderError (LOW_CONFIDENCE_STOP) instead of persisting a
    guess — "preamble moved" (harmless, auto-recovered) is a different signal
    from "columns changed" (real drift) and the two are never conflated.
    """

    et_dir = resolve_et_dir(config.partnerfiles_root, market, partner_code, et)
    file_format = resolve_file_format(config, market, partner_code, et)
    encoding_hint = resolve_encoding_hint(config, market, partner_code, et)
    header_override = resolve_header_override(config, market, partner_code, et)

    current_files = list_matching_files(et_dir, pattern, target_yymm)
    if not current_files:
        raise NoMatchingFilesError(
            f"No files matched {pattern!r} for {market}/{partner_code}/{et} {target_yymm}"
        )
    # First sorted match is canonical for v1 — a real multi-match scenario
    # would need explicit handling (see plan's Phase 4, deferred).
    ignored_current_files = [f.name for f in current_files[1:]]

    baseline = None
    baseline_status = "unavailable"
    is_bootstrap = False
    ignored_baseline_files: list[str] = []
    try:
        baseline = load_baseline(market, partner_code, et, baselines_dir)
        baseline_status = "existing_config"
    except BaselineNotFoundError:
        for prior_yymm in walk_back_yymm(target_yymm, config.bootstrap_lookback_months):
            prior_files = list_matching_files(et_dir, pattern, prior_yymm)
            if prior_files:
                # Cold start on this prior file too — no signature exists yet either.
                baseline, _bootstrap_detection = read_partner_schema(
                    prior_files[0],
                    market,
                    partner_code,
                    et,
                    prior_yymm,
                    file_format,
                    encoding_hint=encoding_hint,
                    header_override=header_override,
                )
                baseline_status = "bootstrapped"
                is_bootstrap = True
                ignored_baseline_files = [f.name for f in prior_files[1:]]
                break

    current_snapshot, detection = read_partner_schema(
        current_files[0],
        market,
        partner_code,
        et,
        target_yymm,
        file_format,
        encoding_hint=encoding_hint,
        baseline_tokens=[c.name for c in baseline.columns] if baseline is not None else None,
        baseline_header_line_index=baseline.preamble_line_count if baseline is not None else None,
        header_override=header_override,
    )

    diff = None
    if baseline is not None:
        diff = compare_schemas(baseline, current_snapshot)
        if is_bootstrap:
            diff = diff.model_copy(update={"is_bootstrap_baseline": True})
        if detection.outcome == HeaderDetectionOutcome.PREAMBLE_DRIFT:
            diff = diff.model_copy(update={"preamble_drift_note": detection.message})

    save_baseline(current_snapshot, baselines_dir)

    return SchemaCheckResult(
        snapshot=current_snapshot,
        baseline=baseline,
        diff=diff,
        baseline_status=baseline_status,
        ignored_current_files=ignored_current_files,
        ignored_baseline_files=ignored_baseline_files,
    )


def run_schema_check_report(
    config: PartnerFilesConfig,
    market: str,
    partner_code: str,
    et: str,
    pattern: str,
    target_yymm: str,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    diff_path = output_dir / "diff.json"
    summary_path = output_dir / "summary.txt"

    try:
        result = check_schema(config, market, partner_code, et, pattern, target_yymm, baselines_dir)
    except (HeaderNotFoundError, LowConfidenceHeaderError) as exc:
        # Still write a report explaining exactly what happened (including
        # candidate lines, for the low-confidence case) before re-raising —
        # a human needs this on disk, same as any other report in this repo.
        diff_path.write_text(exc.result.model_dump_json(indent=2), encoding="utf-8")
        summary_lines = [
            f"Schema check for {market}/{partner_code}/{et} {target_yymm}: "
            f"{exc.result.outcome.value}",
            exc.result.message,
        ]
        if exc.result.candidate_lines:
            summary_lines.append("Candidate header lines:")
            summary_lines += [
                f"  [{i}] {line!r}" for i, line in enumerate(exc.result.candidate_lines)
            ]
        summary_path.write_text("\n".join(summary_lines), encoding="utf-8")
        raise

    notes = []
    if result.ignored_current_files:
        notes.append(
            f"Note: {len(result.ignored_current_files) + 1} files matched the pattern for "
            f"{target_yymm}; using {result.snapshot.source_file_name}, ignoring: "
            f"{', '.join(result.ignored_current_files)} (first-sorted-match-wins, v1 "
            f"simplification — these were not checked)."
        )
    if result.ignored_baseline_files:
        notes.append(
            f"Note: multiple files matched the pattern for the bootstrapped baseline month "
            f"({result.baseline.captured_yymm}); using {result.baseline.source_file_name}, "
            f"ignoring: {', '.join(result.ignored_baseline_files)} (first-sorted-match-wins — "
            f"these were not checked)."
        )

    diff_path.write_text(
        result.diff.model_dump_json(indent=2) if result.diff else "null", encoding="utf-8"
    )
    summary_body = (
        format_diff_summary(result.diff)
        if result.diff
        else f"No baseline available for {market}/{partner_code}/{et} — nothing to compare "
        f"(searched back {config.bootstrap_lookback_months} month(s))."
    )
    summary_path.write_text("\n".join(notes + [summary_body]), encoding="utf-8")

    return {"diff_report": diff_path, "summary_report": summary_path}
