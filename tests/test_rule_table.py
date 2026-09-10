"""Tests for the rule-editor table conversion in core.json_generator (used by app.py's UI)."""

import pytest

from core.json_generator import (
    apply_column_layout,
    build_rule_table,
    colspecs_to_text,
    parse_colspecs_text,
    parse_layout_definition,
    parse_rule_table,
    parse_unique_constraints,
)
from core.models import ColumnMetadata, DataType


def _columns_metadata():
    return [
        ColumnMetadata(column_name="Customer_ID", data_type=DataType.STRING, nullable=False),
        ColumnMetadata(column_name="DOB", data_type=DataType.DATE, nullable=True),
        ColumnMetadata(column_name="Notes", data_type=DataType.STRING, nullable=True),
    ]


def test_build_rule_table_has_one_row_per_column():
    table = build_rule_table(_columns_metadata())

    assert list(table["Column Name"]) == ["Customer_ID", "DOB", "Notes"]
    assert bool(table.loc[table["Column Name"] == "Customer_ID", "Mandatory"].iloc[0]) is True
    assert bool(table.loc[table["Column Name"] == "DOB", "Mandatory"].iloc[0]) is False


def test_parse_rule_table_round_trips_edited_values():
    table = build_rule_table(_columns_metadata())

    table.loc[table["Column Name"] == "Customer_ID", "Exact Length"] = "10"
    table.loc[table["Column Name"] == "Customer_ID", "Mandatory"] = True
    table.loc[table["Column Name"] == "DOB", "Date Formats"] = "yyyy-MM-dd"
    table.loc[table["Column Name"] == "DOB", "Future Date Allowed"] = False
    table.loc[table["Column Name"] == "Notes", "Allowed Values"] = "Open, Closed, Pending"
    table.loc[table["Column Name"] == "Notes", "Regex Pattern"] = "^[A-Z]+$"

    column_rules = parse_rule_table(table)

    customer_id_rules = column_rules["Customer_ID"]
    assert customer_id_rules.mandatory is True
    assert customer_id_rules.length.exact_length == 10

    dob_rules = column_rules["DOB"]
    assert dob_rules.date.formats == ["yyyy-MM-dd"]
    assert dob_rules.date.future_date_allowed is False

    notes_rules = column_rules["Notes"]
    assert notes_rules.allowed_values.values == ["Open", "Closed", "Pending"]
    assert notes_rules.regex.pattern == "^[A-Z]+$"


def test_parse_rule_table_skips_unconfigured_columns():
    table = build_rule_table(_columns_metadata())

    column_rules = parse_rule_table(table)

    assert column_rules["Notes"].mandatory is False
    assert column_rules["Notes"].length is None
    assert column_rules["Notes"].regex is None
    assert column_rules["Notes"].allowed_values is None


def test_parse_unique_constraints_handles_single_and_composite_keys():
    text = "Customer_ID\nOrder_ID, Line_Number\n\n"

    constraints = parse_unique_constraints(text)

    assert len(constraints) == 2
    assert constraints[0].columns == ["Customer_ID"]
    assert constraints[1].columns == ["Order_ID", "Line_Number"]


def test_parse_unique_constraints_handles_empty_text():
    assert parse_unique_constraints("") == []
    assert parse_unique_constraints(None) == []


def test_colspecs_round_trip_through_text():
    colspecs = [[0, 10], [11, 20], [22, 28]]

    text = colspecs_to_text(colspecs)

    assert text == "0-10,11-20,22-28"
    assert parse_colspecs_text(text) == colspecs


def test_colspecs_to_text_handles_none():
    assert colspecs_to_text(None) == ""
    assert parse_colspecs_text("") == []


def test_parse_colspecs_text_skips_malformed_pairs():
    assert parse_colspecs_text("0-10, garbage, 22-28") == [[0, 10], [22, 28]]


def test_parse_layout_definition_names_only(tmp_path):
    layout_path = tmp_path / "layout.csv"
    layout_path.write_text("column_name\nOrder_ID\nCustomer_ID\nStatus\n", encoding="utf-8")

    names, colspecs = parse_layout_definition(layout_path)

    assert names == ["Order_ID", "Customer_ID", "Status"]
    assert colspecs is None


def test_parse_layout_definition_with_colspecs(tmp_path):
    layout_path = tmp_path / "layout.csv"
    layout_path.write_text(
        "column_name,start,end\nID,0,10\nNAME,11,21\nSTATUS,22,29\n", encoding="utf-8"
    )

    names, colspecs = parse_layout_definition(layout_path)

    assert names == ["ID", "NAME", "STATUS"]
    assert colspecs == [[0, 10], [11, 21], [22, 29]]


def test_parse_layout_definition_requires_column_name_header(tmp_path):
    layout_path = tmp_path / "layout.csv"
    layout_path.write_text("name\nOrder_ID\n", encoding="utf-8")

    with pytest.raises(ValueError, match="column_name"):
        parse_layout_definition(layout_path)


def test_parse_layout_definition_rejects_blank_name(tmp_path):
    layout_path = tmp_path / "layout.csv"
    layout_path.write_text("column_name,start,end\nID,0,10\n,10,20\n", encoding="utf-8")

    with pytest.raises(ValueError, match="blank"):
        parse_layout_definition(layout_path)


def test_parse_layout_definition_rejects_non_integer_positions(tmp_path):
    layout_path = tmp_path / "layout.csv"
    layout_path.write_text("column_name,start,end\nID,zero,ten\n", encoding="utf-8")

    with pytest.raises(ValueError, match="integers"):
        parse_layout_definition(layout_path)


def test_apply_column_layout_renames_positionally():
    columns = _columns_metadata()

    renamed = apply_column_layout(columns, ["A", "B", "C"])

    assert [c.column_name for c in renamed] == ["A", "B", "C"]
    assert renamed[1].data_type == columns[1].data_type


def test_apply_column_layout_rejects_count_mismatch():
    columns = _columns_metadata()

    with pytest.raises(ValueError, match="3.*2|2.*3"):
        apply_column_layout(columns, ["A", "B"])
