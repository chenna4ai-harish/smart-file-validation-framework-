"""Integration-style tests for core.partner_monitor — synthetic tmp_path partnerfiles_root."""

import pytest

from core.partner_models import PartnerFilesConfig
from core.partner_monitor import NoMatchingFilesError, check_schema, run_schema_check_report
from core.partner_paths import PartnerPathError
from core.schema_baseline_manager import load_baseline, save_baseline
from core.schema_readers import read_partner_schema


def _config(root, lookback_months=6):
    return PartnerFilesConfig(
        partnerfiles_root=str(root),
        bootstrap_lookback_months=lookback_months,
        default_file_format="delimited",
    )


def _write_partner_file(root, market, et, filename, content):
    et_dir = root / market / et
    et_dir.mkdir(parents=True, exist_ok=True)
    (et_dir / filename).write_text(content, encoding="utf-8")


def test_existing_baseline_is_used_without_bootstrap_walk(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(root, "US", "UNP", "2610.M001", "Order_ID,Amount\n1001,50.00\n")

    saved_baseline = read_partner_schema(
        root / "US" / "UNP" / "2610.M001",  # content shape doesn't matter here, only the model
        market="US",
        et="UNP",
        captured_yymm="2608",
        file_format="delimited",
    )
    baselines_dir = tmp_path / "baselines"
    save_baseline(saved_baseline, baselines_dir=baselines_dir)

    result = check_schema(
        _config(root), market="US", et="UNP", pattern="YYMM.M*", target_yymm="2610",
        baselines_dir=baselines_dir,
    )

    assert result.baseline_status == "existing_config"
    assert result.baseline.captured_yymm == "2608"
    assert result.diff is not None
    assert result.diff.is_bootstrap_baseline is False


def test_bootstrap_walk_finds_prior_month(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(root, "US", "UNP", "2609.M001", "Order_ID,custName,Amount\n1001,Alice,50.00\n")
    _write_partner_file(
        root, "US", "UNP", "2610.M001", "Amount,customer_name,Order_ID\n50.00,Alice,1001\n"
    )
    baselines_dir = tmp_path / "baselines"

    result = check_schema(
        _config(root), market="US", et="UNP", pattern="YYMM.M*", target_yymm="2610",
        baselines_dir=baselines_dir,
    )

    assert result.baseline_status == "bootstrapped"
    assert result.baseline.captured_yymm == "2609"
    assert result.diff.is_bootstrap_baseline is True
    assert result.diff.has_changes is True

    reordered_by_name = {r.name: r for r in result.diff.reordered}
    assert reordered_by_name["Order_ID"].previous_order == 0
    assert reordered_by_name["Order_ID"].current_order == 2
    assert reordered_by_name["Amount"].previous_order == 2
    assert reordered_by_name["Amount"].current_order == 0

    assert len(result.diff.rename_candidates) == 1
    candidate = result.diff.rename_candidates[0]
    assert candidate.previous_name == "custName"
    assert candidate.current_name == "customer_name"
    assert candidate.order == 1

    # Current snapshot is always persisted as the new baseline.
    new_baseline = load_baseline("US", "UNP", baselines_dir=baselines_dir)
    assert new_baseline.captured_yymm == "2610"


def test_bootstrap_exhausted_leaves_no_diff_but_still_persists_baseline(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(root, "US", "UNP", "2610.M001", "Order_ID,Amount\n1001,50.00\n")
    baselines_dir = tmp_path / "baselines"

    result = check_schema(
        _config(root, lookback_months=2), market="US", et="UNP", pattern="YYMM.M*",
        target_yymm="2610", baselines_dir=baselines_dir,
    )

    assert result.baseline_status == "unavailable"
    assert result.baseline is None
    assert result.diff is None

    new_baseline = load_baseline("US", "UNP", baselines_dir=baselines_dir)
    assert new_baseline.captured_yymm == "2610"


def test_no_matching_files_raises(tmp_path):
    root = tmp_path / "partnerfiles"
    (root / "US" / "UNP").mkdir(parents=True)

    with pytest.raises(NoMatchingFilesError):
        check_schema(
            _config(root), market="US", et="UNP", pattern="YYMM.M*", target_yymm="2610",
            baselines_dir=tmp_path / "baselines",
        )


def test_unreachable_root_raises_distinct_path_error(tmp_path):
    root = tmp_path / "does_not_exist_at_all"

    with pytest.raises(PartnerPathError):
        check_schema(
            _config(root), market="US", et="UNP", pattern="YYMM.M*", target_yymm="2610",
            baselines_dir=tmp_path / "baselines",
        )


def test_run_schema_check_report_writes_diff_and_summary(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(root, "US", "UNP", "2609.M001", "Order_ID,Amount\n1001,50.00\n")
    _write_partner_file(root, "US", "UNP", "2610.M001", "Order_ID,Amount,Notes\n1001,50.00,ok\n")
    baselines_dir = tmp_path / "baselines"
    output_dir = tmp_path / "reports"

    paths = run_schema_check_report(
        _config(root), market="US", et="UNP", pattern="YYMM.M*", target_yymm="2610",
        baselines_dir=baselines_dir, output_dir=output_dir,
    )

    assert paths["diff_report"].exists()
    assert paths["summary_report"].exists()
    assert "Notes" in paths["diff_report"].read_text(encoding="utf-8")
    assert "Notes" in paths["summary_report"].read_text(encoding="utf-8")
