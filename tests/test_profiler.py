"""Tests for core.profiler — headless, no Gradio involved."""

from pathlib import Path

import pytest

from core.models import DataType, FileType
from core.profiler import (
    ProfilingError,
    infer_fixed_width_colspecs,
    profile_file,
    profile_fixed_width_file,
    profile_fixed_width_file_from_colspecs,
    profile_json_file,
)

SAMPLE_FILE = Path(__file__).resolve().parent.parent / "sample_files" / "customers_sample.csv"
JSON_SAMPLE_FILE = Path(__file__).resolve().parent.parent / "sample_files" / "customers_sample.json"
FIXED_WIDTH_SAMPLE_FILE = (
    Path(__file__).resolve().parent.parent / "sample_files" / "customers_fixed_width_sample.txt"
)
FIXED_WIDTH_MULTIWORD_SAMPLE_FILE = (
    Path(__file__).resolve().parent.parent
    / "sample_files"
    / "customers_fixed_width_multiword_sample.txt"
)


def test_profile_file_detects_file_metadata():
    file_metadata, _ = profile_file(SAMPLE_FILE)

    assert file_metadata.file_name == "customers_sample.csv"
    assert file_metadata.file_type == FileType.CSV
    assert file_metadata.delimiter == ","
    assert file_metadata.header_exists is True
    assert file_metadata.column_count == 6
    assert file_metadata.sample_record_count == 5


def test_profile_file_detects_leading_zero_string_column():
    _, columns = profile_file(SAMPLE_FILE)
    by_name = {c.column_name: c for c in columns}

    customer_id = by_name["Customer_ID"]
    assert customer_id.data_type == DataType.STRING
    assert customer_id.has_leading_zero is True
    assert customer_id.is_numeric is True
    assert customer_id.max_length == 10
    assert customer_id.min_length == 10
    assert customer_id.nullable is False


def test_profile_file_detects_nullable_date_column():
    _, columns = profile_file(SAMPLE_FILE)
    by_name = {c.column_name: c for c in columns}

    dob = by_name["DOB"]
    assert dob.data_type == DataType.DATE
    assert dob.possible_date_format == "yyyy-MM-dd"
    assert dob.nullable is True  # one row has an empty DOB


def test_profile_file_detects_decimal_and_boolean_columns():
    _, columns = profile_file(SAMPLE_FILE)
    by_name = {c.column_name: c for c in columns}

    assert by_name["Amount"].data_type == DataType.DECIMAL
    assert by_name["Active"].data_type == DataType.BOOLEAN


def test_profile_file_detects_allowed_values_style_string_column():
    _, columns = profile_file(SAMPLE_FILE)
    by_name = {c.column_name: c for c in columns}

    status = by_name["Status"]
    assert status.data_type == DataType.STRING
    assert set(status.sample_values) <= {"Open", "Closed", "Pending"}


def test_profile_json_file_detects_file_metadata():
    file_metadata, columns = profile_json_file(JSON_SAMPLE_FILE)

    assert file_metadata.file_name == "customers_sample.json"
    assert file_metadata.file_type == FileType.JSON
    assert file_metadata.column_count == 6
    assert file_metadata.sample_record_count == 5
    assert [c.column_name for c in columns] == [
        "Customer_ID",
        "Name",
        "DOB",
        "Status",
        "Amount",
        "Active",
    ]


def test_profile_json_file_detects_leading_zero_string_column():
    _, columns = profile_json_file(JSON_SAMPLE_FILE)
    by_name = {c.column_name: c for c in columns}

    customer_id = by_name["Customer_ID"]
    assert customer_id.data_type == DataType.STRING
    assert customer_id.has_leading_zero is True
    assert customer_id.nullable is False


def test_profile_json_file_detects_null_as_missing():
    _, columns = profile_json_file(JSON_SAMPLE_FILE)
    by_name = {c.column_name: c for c in columns}

    dob = by_name["DOB"]
    assert dob.data_type == DataType.DATE
    assert dob.possible_date_format == "yyyy-MM-dd"
    assert dob.nullable is True  # one record has DOB: null


def test_profile_json_file_detects_native_boolean_and_number_types():
    _, columns = profile_json_file(JSON_SAMPLE_FILE)
    by_name = {c.column_name: c for c in columns}

    assert by_name["Active"].data_type == DataType.BOOLEAN
    assert by_name["Amount"].data_type == DataType.DECIMAL


def test_profile_json_file_raises_clear_error_for_non_array(tmp_path):
    bad_file = tmp_path / "not_an_array.json"
    bad_file.write_text('{"a": 1}', encoding="utf-8")

    with pytest.raises(ProfilingError):
        profile_json_file(bad_file)


def test_profile_json_file_raises_clear_error_for_nested_value(tmp_path):
    bad_file = tmp_path / "nested.json"
    bad_file.write_text('[{"a": {"b": 1}}]', encoding="utf-8")

    with pytest.raises(ProfilingError):
        profile_json_file(bad_file)


def test_infer_fixed_width_colspecs_finds_gap_separated_columns():
    lines = [
        "ID         NAME       STATUS  ",
        "0001234567 JohnDoe    Open    ",
        "0009876543 JaneSmith  Closed  ",
    ]

    colspecs = infer_fixed_width_colspecs(lines)

    assert colspecs == [[0, 10], [11, 20], [22, 28]]


def test_infer_fixed_width_colspecs_false_split_on_multi_word_value():
    """Documents a known limitation (Edge Cases: Fixed-Width Column Detection): a value
    with an internal space that happens to align across every sampled row can fool the
    gap heuristic into splitting one column into two. This is exactly why colspecs can
    be manually overridden rather than only ever trusting auto-detection."""

    lines = [
        "ID         NAME       STATUS  ",
        "0001234567 John Doe   Open    ",
        "0009876543 Jane Smith Closed  ",
    ]

    colspecs = infer_fixed_width_colspecs(lines)

    assert colspecs == [[0, 10], [11, 15], [16, 21], [22, 28]]  # NAME falsely split in two


def test_profile_fixed_width_file_detects_columns_and_types():
    file_metadata, columns, colspecs = profile_fixed_width_file(FIXED_WIDTH_SAMPLE_FILE)

    assert file_metadata.file_type == FileType.FIXED_WIDTH
    assert file_metadata.colspecs == colspecs
    assert [c.column_name for c in columns] == ["ID", "NAME", "STATUS"]

    by_name = {c.column_name: c for c in columns}
    assert by_name["ID"].has_leading_zero is True
    assert by_name["STATUS"].data_type == DataType.STRING
    assert set(by_name["STATUS"].sample_values) <= {"Open", "Closed", "Pending"}


def test_profile_fixed_width_file_without_header(tmp_path):
    no_header_file = tmp_path / "no_header.txt"
    no_header_file.write_text(
        "0001234567 JohnDoe    Open    \n0009876543 JaneSmith  Closed  \n", encoding="utf-8"
    )

    file_metadata, columns, _ = profile_fixed_width_file(no_header_file, header_exists=False)

    assert file_metadata.header_exists is False
    assert [c.column_name for c in columns] == ["column_1", "column_2", "column_3"]


def test_profile_fixed_width_file_false_splits_multiword_name_column():
    """Confirms the documented limitation (Edge Cases: Fixed-Width Column Detection)
    reproduces through the real sample-file entry point, not just the in-memory
    infer_fixed_width_colspecs unit test — this is what profile_fixed_width_file_from_colspecs
    exists to let the user correct."""

    file_metadata, columns, colspecs = profile_fixed_width_file(FIXED_WIDTH_MULTIWORD_SAMPLE_FILE)

    assert colspecs == [[0, 10], [11, 15], [16, 21], [22, 29]]
    assert [c.column_name for c in columns] == ["ID", "NAME", "Unnamed: 2", "STATUS"]


def test_profile_fixed_width_file_from_colspecs_corrects_false_split():
    corrected_colspecs = [[0, 10], [11, 21], [22, 29]]

    file_metadata, columns = profile_fixed_width_file_from_colspecs(
        FIXED_WIDTH_MULTIWORD_SAMPLE_FILE, corrected_colspecs
    )

    assert file_metadata.colspecs == corrected_colspecs
    assert [c.column_name for c in columns] == ["ID", "NAME", "STATUS"]
    by_name = {c.column_name: c for c in columns}
    assert by_name["NAME"].sample_values == ["John Doe", "Jane Smith", "Mary Wong"]


def test_profile_file_detects_pipe_delimited_file_type():
    pipe_file = Path(__file__).resolve().parent.parent / "sample_files" / "orders_pipe_sample.txt"

    file_metadata, columns = profile_file(pipe_file)

    assert file_metadata.file_type == FileType.PIPE_DELIMITED
    assert file_metadata.delimiter == "|"
    assert [c.column_name for c in columns] == ["Order_ID", "Customer_ID", "Status"]


def test_profile_file_detects_tab_delimited_file_type():
    tab_file = Path(__file__).resolve().parent.parent / "sample_files" / "orders_tab_sample.txt"

    file_metadata, columns = profile_file(tab_file)

    assert file_metadata.file_type == FileType.TAB_DELIMITED
    assert file_metadata.delimiter == "\t"
    assert [c.column_name for c in columns] == ["Order_ID", "Customer_ID", "Status"]


def test_profile_file_drops_blank_trailing_unnamed_columns():
    blank_trailing_file = (
        Path(__file__).resolve().parent.parent
        / "sample_files"
        / "trailing_blank_columns_sample.csv"
    )

    file_metadata, columns = profile_file(blank_trailing_file)

    column_names = [c.column_name for c in columns]
    assert column_names == ["account_number", "invoice_number", "invoice_date", "amount"]
    assert file_metadata.column_count == 4


def test_profile_file_keeps_unnamed_column_with_real_data(tmp_path):
    file_with_data_in_unnamed_column = tmp_path / "unnamed_with_data.csv"
    file_with_data_in_unnamed_column.write_text("id,name,\n1,Alice,X\n2,Bob,\n")

    _, columns = profile_file(file_with_data_in_unnamed_column)

    column_names = [c.column_name for c in columns]
    assert column_names == ["id", "name", "Unnamed: 2"]


def test_profile_file_raises_clear_error_for_missing_file():
    with pytest.raises(ProfilingError):
        profile_file("sample_files/does_not_exist.csv")


def test_profile_file_raises_clear_error_for_empty_file(tmp_path):
    empty_file = tmp_path / "empty.csv"
    empty_file.write_text("")

    with pytest.raises(ProfilingError):
        profile_file(empty_file)
