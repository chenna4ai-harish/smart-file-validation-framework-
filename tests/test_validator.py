"""Tests for core.validator — hand-checked sample with known-bad rows, headless."""

from pathlib import Path

import pytest

from core.models import (
    AllowedValuesRule,
    ColumnMetadata,
    ColumnProfile,
    ColumnValidationRules,
    DataType,
    DateRule,
    FileType,
    LengthRule,
    UniqueConstraint,
    ValidationProfile,
)
from core.validator import SchemaMismatchError, validate_cell, validate_file

SAMPLE_FILE = (
    Path(__file__).resolve().parent.parent / "sample_files" / "orders_validation_sample.csv"
)


def _column(name: str, rules: ColumnValidationRules) -> ColumnProfile:
    return ColumnProfile(
        metadata=ColumnMetadata(column_name=name, data_type=DataType.STRING, nullable=True),
        rules=rules,
    )


def _build_orders_profile() -> ValidationProfile:
    columns = [
        _column("Order_ID", ColumnValidationRules(mandatory=True, length=LengthRule(exact_length=7))),
        _column(
            "Customer_ID",
            ColumnValidationRules(mandatory=True, length=LengthRule(exact_length=10)),
        ),
        _column(
            "Status",
            ColumnValidationRules(
                mandatory=True,
                allowed_values=AllowedValuesRule(values=["Open", "Closed", "Pending"]),
            ),
        ),
        _column("Amount", ColumnValidationRules(mandatory=True, data_type=DataType.DECIMAL)),
        _column(
            "Country_Code",
            ColumnValidationRules(allowed_values=AllowedValuesRule(values=["IN", "US"])),
        ),
    ]
    return ValidationProfile(
        profile_name="Orders",
        version="1.0",
        file_type=FileType.CSV,
        delimiter=",",
        header_exists=True,
        columns=columns,
        unique_constraints=[UniqueConstraint(columns=["Order_ID"])],
    )


def test_validate_file_produces_expected_summary():
    result = validate_file(_build_orders_profile(), SAMPLE_FILE)

    assert result.summary.total_records == 7
    assert result.summary.passed_records == 1
    assert result.summary.failed_records == 6
    assert result.failed_row_indices == [1, 2, 3, 4, 5, 6]


def test_validate_file_reports_length_error():
    result = validate_file(_build_orders_profile(), SAMPLE_FILE)
    length_errors = [e for e in result.errors if e.validation == "Length"]

    assert len(length_errors) == 1
    assert length_errors[0].row == 2
    assert length_errors[0].column == "Customer_ID"


def test_validate_file_reports_allowed_values_errors():
    result = validate_file(_build_orders_profile(), SAMPLE_FILE)
    allowed_value_errors = [e for e in result.errors if e.validation == "AllowedValues"]

    assert len(allowed_value_errors) == 2
    rows = {e.row for e in allowed_value_errors}
    assert rows == {3, 6}


def test_validate_file_reports_mandatory_error():
    result = validate_file(_build_orders_profile(), SAMPLE_FILE)
    mandatory_errors = [e for e in result.errors if e.validation == "Mandatory"]

    assert len(mandatory_errors) == 1
    assert mandatory_errors[0].row == 4
    assert mandatory_errors[0].column == "Order_ID"


def test_validate_file_reports_datatype_error():
    result = validate_file(_build_orders_profile(), SAMPLE_FILE)
    datatype_errors = [e for e in result.errors if e.validation == "Datatype"]

    assert len(datatype_errors) == 1
    assert datatype_errors[0].row == 5
    assert datatype_errors[0].column == "Amount"


def test_validate_file_reports_duplicate_order_id_on_both_rows():
    result = validate_file(_build_orders_profile(), SAMPLE_FILE)
    unique_errors = [e for e in result.errors if e.validation == "Unique"]

    assert len(unique_errors) == 2
    assert {e.row for e in unique_errors} == {6, 7}


def test_validate_file_error_distribution_matches_counts():
    result = validate_file(_build_orders_profile(), SAMPLE_FILE)

    assert result.summary.error_distribution == {
        "Length": 1,
        "AllowedValues": 2,
        "Mandatory": 1,
        "Datatype": 1,
        "Unique": 2,
    }


def test_validate_file_error_distribution_by_column_matches_counts():
    result = validate_file(_build_orders_profile(), SAMPLE_FILE)

    assert result.summary.error_distribution_by_column == {
        "Customer_ID": 1,
        "Status": 1,
        "Order_ID": 3,  # 1 Mandatory (row 4) + 2 Unique (rows 6 and 7)
        "Amount": 1,
        "Country_Code": 1,
    }


def test_validate_file_raises_on_missing_column(tmp_path):
    bad_file = tmp_path / "missing_column.csv"
    bad_file.write_text("Order_ID,Customer_ID,Amount,Country_Code\nORD0001,0001234567,100.50,IN\n")

    with pytest.raises(SchemaMismatchError) as exc_info:
        validate_file(_build_orders_profile(), bad_file)

    message = str(exc_info.value)
    assert "expects 5 column(s)" in message
    assert "the file has 4" in message
    assert "Missing (in the profile but not the file): Status" in message


def test_validate_file_raises_on_unexpected_column(tmp_path):
    bad_file = tmp_path / "extra_column.csv"
    bad_file.write_text(
        "Order_ID,Customer_ID,Status,Amount,Country_Code,Notes\n"
        "ORD0001,0001234567,Open,100.50,IN,hello\n"
    )

    with pytest.raises(SchemaMismatchError):
        validate_file(_build_orders_profile(), bad_file)


def test_validate_cell_reports_single_error_when_datatype_and_date_rule_both_configured():
    """A DATE column with a Date rule should report one Date error, not Datatype + Date."""
    rules = ColumnValidationRules(
        mandatory=True,
        data_type=DataType.DATE,
        date=DateRule(formats=["yyyy-MM-dd"]),
    )

    errors = validate_cell("15-01-2024", rules)

    assert [validation_type for validation_type, _ in errors] == ["Date"]


def test_validate_cell_accepts_dash_separated_date_format():
    rules = ColumnValidationRules(
        mandatory=True,
        data_type=DataType.DATE,
        date=DateRule(formats=["dd-MM-yyyy"]),
    )

    assert validate_cell("15-01-2024", rules) == []


def _build_json_profile() -> ValidationProfile:
    columns = [
        _column(
            "Customer_ID",
            ColumnValidationRules(mandatory=True, length=LengthRule(exact_length=10)),
        ),
        _column("Name", ColumnValidationRules(mandatory=True)),
        _column(
            "Status",
            ColumnValidationRules(
                mandatory=True,
                allowed_values=AllowedValuesRule(values=["Open", "Closed", "Pending"]),
            ),
        ),
    ]
    return ValidationProfile(
        profile_name="CustomersJson",
        version="1.0",
        file_type=FileType.JSON,
        header_exists=True,
        columns=columns,
    )


def test_validate_file_json_reports_expected_errors():
    json_file = (
        Path(__file__).resolve().parent.parent
        / "sample_files"
        / "customers_validation_sample.json"
    )

    result = validate_file(_build_json_profile(), json_file)

    assert result.summary.total_records == 5
    assert result.summary.passed_records == 2
    assert result.summary.failed_records == 3
    assert result.summary.error_distribution == {
        "Length": 1,
        "AllowedValues": 1,
        "Mandatory": 1,
    }


def test_validate_file_json_raises_on_missing_key(tmp_path):
    bad_file = tmp_path / "missing_key.json"
    bad_file.write_text('[{"Customer_ID": "0001234567", "Name": "John Doe"}]', encoding="utf-8")

    with pytest.raises(SchemaMismatchError):
        validate_file(_build_json_profile(), bad_file)


def _build_fixed_width_profile(colspecs: list[list[int]]) -> ValidationProfile:
    columns = [
        _column("ID", ColumnValidationRules(mandatory=True)),
        _column("NAME", ColumnValidationRules(mandatory=True)),
        _column(
            "STATUS",
            ColumnValidationRules(
                mandatory=True,
                allowed_values=AllowedValuesRule(values=["Open", "Closed", "Pending"]),
            ),
        ),
    ]
    return ValidationProfile(
        profile_name="CustomersFixedWidth",
        version="1.0",
        file_type=FileType.FIXED_WIDTH,
        header_exists=True,
        colspecs=colspecs,
        columns=columns,
    )


def test_validate_file_fixed_width_reports_expected_errors():
    from core.profiler import profile_fixed_width_file

    sample_dir = Path(__file__).resolve().parent.parent / "sample_files"
    _, _, colspecs = profile_fixed_width_file(sample_dir / "customers_fixed_width_sample.txt")

    result = validate_file(
        _build_fixed_width_profile(colspecs),
        sample_dir / "customers_fixed_width_validation_sample.txt",
    )

    assert result.summary.total_records == 3
    assert result.summary.passed_records == 2
    assert result.summary.failed_records == 1
    assert result.summary.error_distribution == {"AllowedValues": 1}


def test_validate_file_fixed_width_raises_without_colspecs():
    profile = _build_fixed_width_profile(colspecs=None)
    sample_dir = Path(__file__).resolve().parent.parent / "sample_files"

    with pytest.raises(SchemaMismatchError):
        validate_file(profile, sample_dir / "customers_fixed_width_validation_sample.txt")


def test_validate_cell_still_reports_datatype_error_without_a_date_rule():
    """Without a specific Date rule, the generic Datatype check still applies."""
    rules = ColumnValidationRules(mandatory=True, data_type=DataType.DATE)

    errors = validate_cell("not-a-date", rules)

    assert [validation_type for validation_type, _ in errors] == ["Datatype"]
