"""Persists validation outputs to disk: error report, passed records, summary report.

This is the boundary described in the UI/Backend Decoupling principle: the
persisted files here are the single source of truth. app.py must call
generate_reports() and then read these files back for preview/download rather
than holding a separate in-memory copy of what gets downloaded.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from core.models import ValidationProfile, ValidationResult
from core.validator import load_file_for_profile, validate_dataframe

DEFAULT_REPORTS_DIR = Path("reports")

ERROR_REPORT_COLUMNS = ["Row Number", "Column Name", "Actual Value", "Validation Rule", "Error Message"]


def write_error_report(result: ValidationResult, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "error_report.csv"
    rows = [
        {
            "Row Number": error.row,
            "Column Name": error.column,
            "Actual Value": error.value,
            "Validation Rule": error.validation,
            "Error Message": error.message,
        }
        for error in result.errors
    ]
    pd.DataFrame(rows, columns=ERROR_REPORT_COLUMNS).to_csv(path, index=False)
    return path


def write_passed_records(df: pd.DataFrame, result: ValidationResult, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "passed_records.csv"
    passed_df = df.drop(index=result.failed_row_indices, errors="ignore")
    passed_df.to_csv(path, index=False)
    return path


def write_summary_report(result: ValidationResult, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "summary_report.json"
    path.write_text(result.summary.model_dump_json(indent=2), encoding="utf-8")
    return path


def generate_reports(
    profile: ValidationProfile,
    file_path: str | Path,
    output_dir: Path = DEFAULT_REPORTS_DIR,
) -> dict[str, Path]:
    """Loads the file once, validates it, and persists all three reports.

    Returns the paths of the generated error report, passed records, and
    summary report.
    """

    path = Path(file_path)
    df = load_file_for_profile(profile, path)
    result = validate_dataframe(profile, df, path.name)

    return {
        "error_report": write_error_report(result, output_dir),
        "passed_records": write_passed_records(df, result, output_dir),
        "summary_report": write_summary_report(result, output_dir),
    }
