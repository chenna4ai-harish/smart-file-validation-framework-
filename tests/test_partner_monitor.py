"""Integration-style tests for core.partner_monitor — synthetic tmp_path partnerfiles_root."""

import pytest

from core.partner_models import PartnerFilesConfig
from core.partner_monitor import NoMatchingFilesError, check_schema, run_schema_check_report
from core.partner_paths import PartnerPathError
from core.schema_baseline_manager import load_baseline, save_baseline
from core.schema_readers import HeaderNotFoundError, LowConfidenceHeaderError, read_partner_schema


def _config(root, lookback_months=6):
    return PartnerFilesConfig(
        partnerfiles_root=str(root),
        bootstrap_lookback_months=lookback_months,
        default_file_format="delimited",
    )


def _write_partner_file(root, market, partner_code, et, filename, content):
    et_dir = root / market / partner_code / et
    et_dir.mkdir(parents=True, exist_ok=True)
    (et_dir / filename).write_text(content, encoding="utf-8")


def test_existing_baseline_is_used_without_bootstrap_walk(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(root, "US", "k031", "UNP", "2610.M001", "Order_ID,Amount\n1001,50.00\n")

    saved_baseline, _detection = read_partner_schema(
        root / "US" / "k031" / "UNP" / "2610.M001",  # content shape doesn't matter, only the model
        market="US",
        partner_code="k031",
        et="UNP",
        captured_yymm="2608",
        file_format="delimited",
    )
    baselines_dir = tmp_path / "baselines"
    save_baseline(saved_baseline, baselines_dir=baselines_dir)

    result = check_schema(
        _config(root), market="US", partner_code="k031", et="UNP", pattern="YYMM.M*",
        target_yymm="2610", baselines_dir=baselines_dir,
    )

    assert result.baseline_status == "existing_config"
    assert result.baseline.captured_yymm == "2608"
    assert result.diff is not None
    assert result.diff.is_bootstrap_baseline is False


def test_bootstrap_walk_finds_prior_month(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(
        root, "US", "k031", "UNP", "2609.M001", "Order_ID,custName,Amount\n1001,Alice,50.00\n"
    )
    _write_partner_file(
        root, "US", "k031", "UNP", "2610.M001", "Amount,customer_name,Order_ID\n50.00,Alice,1001\n"
    )
    baselines_dir = tmp_path / "baselines"

    result = check_schema(
        _config(root), market="US", partner_code="k031", et="UNP", pattern="YYMM.M*",
        target_yymm="2610", baselines_dir=baselines_dir,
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
    new_baseline = load_baseline("US", "k031", "UNP", baselines_dir=baselines_dir)
    assert new_baseline.captured_yymm == "2610"


def test_bootstrap_exhausted_leaves_no_diff_but_still_persists_baseline(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(root, "US", "k031", "UNP", "2610.M001", "Order_ID,Amount\n1001,50.00\n")
    baselines_dir = tmp_path / "baselines"

    result = check_schema(
        _config(root, lookback_months=2), market="US", partner_code="k031", et="UNP",
        pattern="YYMM.M*", target_yymm="2610", baselines_dir=baselines_dir,
    )

    assert result.baseline_status == "unavailable"
    assert result.baseline is None
    assert result.diff is None

    new_baseline = load_baseline("US", "k031", "UNP", baselines_dir=baselines_dir)
    assert new_baseline.captured_yymm == "2610"


def test_no_matching_files_raises(tmp_path):
    root = tmp_path / "partnerfiles"
    (root / "US" / "k031" / "UNP").mkdir(parents=True)

    with pytest.raises(NoMatchingFilesError):
        check_schema(
            _config(root), market="US", partner_code="k031", et="UNP", pattern="YYMM.M*",
            target_yymm="2610", baselines_dir=tmp_path / "baselines",
        )


def test_unreachable_root_raises_distinct_path_error(tmp_path):
    root = tmp_path / "does_not_exist_at_all"

    with pytest.raises(PartnerPathError):
        check_schema(
            _config(root), market="US", partner_code="k031", et="UNP", pattern="YYMM.M*",
            target_yymm="2610", baselines_dir=tmp_path / "baselines",
        )


def test_different_partner_codes_under_same_market_et_do_not_collide(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(root, "HK", "k031", "UNP", "2610.T1", "Order_ID,Amount\n1001,50.00\n")
    _write_partner_file(root, "HK", "k144", "UNP", "2610.T1", "Order_ID,Notes\n1001,ok\n")
    baselines_dir = tmp_path / "baselines"

    result_k031 = check_schema(
        _config(root), market="HK", partner_code="k031", et="UNP", pattern="YYMM.T*",
        target_yymm="2610", baselines_dir=baselines_dir,
    )
    result_k144 = check_schema(
        _config(root), market="HK", partner_code="k144", et="UNP", pattern="YYMM.T*",
        target_yymm="2610", baselines_dir=baselines_dir,
    )

    assert [c.name for c in result_k031.snapshot.columns] == ["Order_ID", "Amount"]
    assert [c.name for c in result_k144.snapshot.columns] == ["Order_ID", "Notes"]
    assert load_baseline("HK", "k031", "UNP", baselines_dir=baselines_dir).columns[1].name == "Amount"
    assert load_baseline("HK", "k144", "UNP", baselines_dir=baselines_dir).columns[1].name == "Notes"


def test_run_schema_check_report_writes_diff_and_summary(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(root, "US", "k031", "UNP", "2609.M001", "Order_ID,Amount\n1001,50.00\n")
    _write_partner_file(
        root, "US", "k031", "UNP", "2610.M001", "Order_ID,Amount,Notes\n1001,50.00,ok\n"
    )
    baselines_dir = tmp_path / "baselines"
    output_dir = tmp_path / "reports"

    paths = run_schema_check_report(
        _config(root), market="US", partner_code="k031", et="UNP", pattern="YYMM.M*",
        target_yymm="2610", baselines_dir=baselines_dir, output_dir=output_dir,
    )

    assert paths["diff_report"].exists()
    assert paths["summary_report"].exists()
    assert "Notes" in paths["diff_report"].read_text(encoding="utf-8")
    assert "Notes" in paths["summary_report"].read_text(encoding="utf-8")


def test_run_schema_check_report_writes_report_then_reraises_on_schema_mismatch(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(root, "US", "k031", "UNP", "2609.M001", "Order_ID,Amount\n1001,50.00\n")
    _write_partner_file(
        root, "US", "k031", "UNP", "2610.M001", "Foo,Bar,Baz,Qux\nzz,yy,xx,ww\n"
    )
    baselines_dir = tmp_path / "baselines"
    output_dir = tmp_path / "reports"

    # Pre-existing baseline (not a bootstrap-from-this-run) — bootstrapping
    # only persists once check_schema runs to completion, so without this the
    # in-memory 2609 bootstrap candidate would never actually reach disk.
    existing_baseline, _ = read_partner_schema(
        root / "US" / "k031" / "UNP" / "2609.M001",
        market="US", partner_code="k031", et="UNP", captured_yymm="2609", file_format="delimited",
    )
    save_baseline(existing_baseline, baselines_dir=baselines_dir)

    with pytest.raises(HeaderNotFoundError):
        run_schema_check_report(
            _config(root), market="US", partner_code="k031", et="UNP", pattern="YYMM.M*",
            target_yymm="2610", baselines_dir=baselines_dir, output_dir=output_dir,
        )

    # Still writes an explanatory report before re-raising — a human needs
    # this on disk, same as any other report in this repo.
    assert (output_dir / "summary.txt").exists()
    assert "SCHEMA_MISMATCH" in (output_dir / "summary.txt").read_text(encoding="utf-8")
    # And does NOT persist a guessed baseline over the real one.
    assert load_baseline("US", "k031", "UNP", baselines_dir=baselines_dir).captured_yymm == "2609"


def test_run_schema_check_report_writes_candidates_then_reraises_on_low_confidence(tmp_path):
    root = tmp_path / "partnerfiles"
    _write_partner_file(
        root, "US", "k031", "UNP", "2610.M001",
        "Region,Report,Note\nOrder,Customer,Amount\nOrder_ID,Customer_ID,Amount\n"
        "Alpha,Beta,Gamma\nDelta,Epsilon,Zeta\n",
    )
    baselines_dir = tmp_path / "baselines"
    output_dir = tmp_path / "reports"

    with pytest.raises(LowConfidenceHeaderError):
        run_schema_check_report(
            _config(root), market="US", partner_code="k031", et="UNP", pattern="YYMM.M*",
            target_yymm="2610", baselines_dir=baselines_dir, output_dir=output_dir,
        )

    summary_text = (output_dir / "summary.txt").read_text(encoding="utf-8")
    assert "LOW_CONFIDENCE_STOP" in summary_text
    assert "Candidate header lines" in summary_text
    # No baseline saved at all — cold start, nothing to fall back to.
    assert not (baselines_dir / "US" / "k031" / "UNP.json").exists()
