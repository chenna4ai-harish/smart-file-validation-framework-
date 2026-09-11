"""Tests for core.schema_diff — compare_schemas + format_diff_summary, headless."""

from core.models import DataType
from core.partner_models import PartnerColumnSchema, PartnerSchemaSnapshot
from core.schema_diff import compare_schemas, format_diff_summary


def _snapshot(columns, yymm="2610"):
    return PartnerSchemaSnapshot(
        market="US",
        partner_code="k031",
        et="UNP",
        captured_yymm=yymm,
        source_file_name=f"{yymm}.M001",
        file_format="delimited",
        columns=columns,
    )


def _col(name, order, data_type=DataType.STRING):
    return PartnerColumnSchema(name=name, order=order, data_type=data_type)


def test_identical_schemas_have_no_changes():
    columns = [_col("Order_ID", 0), _col("Amount", 1, DataType.DECIMAL)]
    diff = compare_schemas(_snapshot(columns, "2609"), _snapshot(columns, "2610"))

    assert diff.has_changes is False
    assert diff.added == diff.removed == diff.rename_candidates == diff.reordered == diff.type_changed == []


def test_added_column_only():
    baseline = _snapshot([_col("Order_ID", 0)], "2609")
    current = _snapshot([_col("Order_ID", 0), _col("Notes", 1)], "2610")

    diff = compare_schemas(baseline, current)

    assert diff.has_changes is True
    assert [c.name for c in diff.added] == ["Notes"]
    assert diff.removed == diff.rename_candidates == []


def test_removed_column_only():
    baseline = _snapshot([_col("Order_ID", 0), _col("Legacy_Flag", 1)], "2609")
    current = _snapshot([_col("Order_ID", 0)], "2610")

    diff = compare_schemas(baseline, current)

    assert [c.name for c in diff.removed] == ["Legacy_Flag"]
    assert diff.added == diff.rename_candidates == []


def test_pure_reorder():
    baseline = _snapshot([_col("Order_ID", 0), _col("Amount", 1, DataType.DECIMAL)], "2609")
    current = _snapshot([_col("Amount", 0, DataType.DECIMAL), _col("Order_ID", 1)], "2610")

    diff = compare_schemas(baseline, current)

    assert diff.has_changes is True
    assert diff.added == diff.removed == diff.rename_candidates == []
    reordered_by_name = {r.name: r for r in diff.reordered}
    assert reordered_by_name["Order_ID"].previous_order == 0
    assert reordered_by_name["Order_ID"].current_order == 1
    assert reordered_by_name["Amount"].previous_order == 1
    assert reordered_by_name["Amount"].current_order == 0


def test_pure_type_change():
    baseline = _snapshot([_col("Amount", 0, DataType.STRING)], "2609")
    current = _snapshot([_col("Amount", 0, DataType.DECIMAL)], "2610")

    diff = compare_schemas(baseline, current)

    assert diff.has_changes is True
    assert len(diff.type_changed) == 1
    assert diff.type_changed[0].previous_type == DataType.STRING
    assert diff.type_changed[0].current_type == DataType.DECIMAL
    assert diff.added == diff.removed == diff.reordered == []


def test_rename_candidate_same_order_same_type():
    baseline = _snapshot([_col("custName", 0)], "2609")
    current = _snapshot([_col("customer_name", 0)], "2610")

    diff = compare_schemas(baseline, current)

    assert diff.has_changes is True
    assert diff.added == diff.removed == []
    assert len(diff.rename_candidates) == 1
    candidate = diff.rename_candidates[0]
    assert candidate.previous_name == "custName"
    assert candidate.current_name == "customer_name"
    assert candidate.order == 0


def test_same_type_add_remove_at_different_orders_is_not_a_rename_candidate():
    baseline = _snapshot([_col("Legacy_Field", 5)], "2609")
    current = _snapshot([_col("New_Field", 0)], "2610")

    diff = compare_schemas(baseline, current)

    assert diff.rename_candidates == []
    assert [c.name for c in diff.removed] == ["Legacy_Field"]
    assert [c.name for c in diff.added] == ["New_Field"]


def test_format_diff_summary_no_changes():
    columns = [_col("Order_ID", 0)]
    diff = compare_schemas(_snapshot(columns, "2609"), _snapshot(columns, "2610"))

    summary = format_diff_summary(diff)

    assert "No schema changes detected" in summary


def test_format_diff_summary_lists_changed_column_names():
    baseline = _snapshot([_col("custName", 0), _col("Legacy_Flag", 1)], "2609")
    current = _snapshot([_col("customer_name", 0), _col("New_Field", 2)], "2610")

    diff = compare_schemas(baseline, current)
    summary = format_diff_summary(diff)

    assert "custName" in summary
    assert "customer_name" in summary
    assert "New_Field" in summary
