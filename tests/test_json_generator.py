"""Tests for core.json_generator — building a ValidationProfile from profiler output."""

from pathlib import Path

from core.json_generator import build_profile
from core.models import AllowedValuesRule, ColumnValidationRules, FileType, UniqueConstraint
from core.profiler import profile_file

SAMPLE_FILE = Path(__file__).resolve().parent.parent / "sample_files" / "customers_sample.csv"


def test_build_profile_from_profiler_output():
    file_metadata, columns_metadata = profile_file(SAMPLE_FILE)

    column_rules = {
        "Customer_ID": ColumnValidationRules(mandatory=True),
        "Status": ColumnValidationRules(
            mandatory=True,
            allowed_values=AllowedValuesRule(values=["Open", "Closed", "Pending"]),
        ),
    }

    profile = build_profile(
        profile_name="Customer",
        file_metadata=file_metadata,
        columns_metadata=columns_metadata,
        column_rules=column_rules,
        unique_constraints=[UniqueConstraint(columns=["Customer_ID"])],
        version="1.0",
        description="Customer file profile",
    )

    assert profile.profile_name == "Customer"
    assert profile.file_type == FileType.CSV
    assert profile.delimiter == ","
    assert len(profile.columns) == 6

    by_name = {c.metadata.column_name: c for c in profile.columns}
    assert by_name["Customer_ID"].rules.mandatory is True
    assert by_name["Status"].rules.allowed_values.values == ["Open", "Closed", "Pending"]
    # Column with no explicit rules gets the default (no rules configured).
    assert by_name["Name"].rules.mandatory is False

    assert profile.unique_constraints[0].columns == ["Customer_ID"]
