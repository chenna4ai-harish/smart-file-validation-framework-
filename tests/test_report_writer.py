"""Tests for core.report_writer — persisted files match the in-memory validation result."""

import json
from pathlib import Path

import pandas as pd

from core.report_writer import generate_reports
from tests.test_validator import SAMPLE_FILE, _build_json_profile, _build_orders_profile


def test_generate_reports_writes_three_files(tmp_path):
    paths = generate_reports(_build_orders_profile(), SAMPLE_FILE, output_dir=tmp_path)

    assert set(paths) == {"error_report", "passed_records", "summary_report"}
    for path in paths.values():
        assert path.exists()


def test_error_report_matches_known_error_count(tmp_path):
    paths = generate_reports(_build_orders_profile(), SAMPLE_FILE, output_dir=tmp_path)

    error_df = pd.read_csv(paths["error_report"])

    assert len(error_df) == 7  # 1 Length + 2 AllowedValues + 1 Mandatory + 1 Datatype + 2 Unique
    assert list(error_df.columns) == [
        "Row Number",
        "Column Name",
        "Actual Value",
        "Validation Rule",
        "Error Message",
    ]


def test_passed_records_excludes_failed_rows(tmp_path):
    paths = generate_reports(_build_orders_profile(), SAMPLE_FILE, output_dir=tmp_path)

    passed_df = pd.read_csv(paths["passed_records"], dtype=str)

    assert len(passed_df) == 1
    assert passed_df.iloc[0]["Order_ID"] == "ORD0001"


def test_summary_report_matches_expected_counts(tmp_path):
    paths = generate_reports(_build_orders_profile(), SAMPLE_FILE, output_dir=tmp_path)

    summary = json.loads(paths["summary_report"].read_text(encoding="utf-8"))

    assert summary["total_records"] == 7
    assert summary["passed_records"] == 1
    assert summary["failed_records"] == 6
    assert summary["error_distribution"] == {
        "Length": 1,
        "AllowedValues": 2,
        "Mandatory": 1,
        "Datatype": 1,
        "Unique": 2,
    }


def test_generate_reports_works_for_json_files(tmp_path):
    json_file = (
        Path(__file__).resolve().parent.parent / "sample_files" / "customers_validation_sample.json"
    )

    paths = generate_reports(_build_json_profile(), json_file, output_dir=tmp_path)

    summary = json.loads(paths["summary_report"].read_text(encoding="utf-8"))
    assert summary["total_records"] == 5
    assert summary["passed_records"] == 2

    error_df = pd.read_csv(paths["error_report"])
    assert len(error_df) == 3
