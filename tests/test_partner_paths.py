"""Tests for core.partner_paths — YYMM rollover and path normalization, headless."""

import pytest

from core.partner_paths import (
    InvalidYymmError,
    PartnerPathError,
    date_to_yymm,
    decrement_yymm,
    list_matching_files,
    normalize_root,
    resolve_et_dir,
    resolve_pattern,
    walk_back_yymm,
    yymm_to_date,
)


def test_yymm_to_date_and_back():
    d = yymm_to_date("2610")
    assert (d.year, d.month) == (2026, 10)
    assert date_to_yymm(d) == "2610"


@pytest.mark.parametrize("bad_yymm", ["261", "26100", "26ab", "2613", "2600"])
def test_yymm_to_date_rejects_invalid_tokens(bad_yymm):
    with pytest.raises(InvalidYymmError):
        yymm_to_date(bad_yymm)


def test_decrement_yymm_within_year():
    assert decrement_yymm("2610") == "2609"


def test_decrement_yymm_year_rollover():
    assert decrement_yymm("2601") == "2512"


def test_decrement_yymm_multiple_months_spanning_year_boundary():
    assert decrement_yymm("2602", months=3) == "2511"


def test_walk_back_yymm_sequence():
    assert list(walk_back_yymm("2601", 3)) == ["2512", "2511", "2510"]


def test_normalize_root_handles_local_forward_slash_path():
    root = normalize_root("D:/SASData/Partnerfiles")
    joined = root / "US" / "UNP"
    assert str(joined) == r"D:\SASData\Partnerfiles\US\UNP"


def test_normalize_root_handles_unc_path():
    root = normalize_root(r"\\server\SASData\Partnerfiles")
    joined = root / "US" / "UNP"
    assert str(joined) == r"\\server\SASData\Partnerfiles\US\UNP"
    assert joined.drive == r"\\server\SASData"


def test_resolve_et_dir_raises_distinct_error_when_missing(tmp_path):
    with pytest.raises(PartnerPathError):
        resolve_et_dir(str(tmp_path), "US", "k031", "UNP")


def test_resolve_et_dir_returns_path_when_present(tmp_path):
    et_dir = tmp_path / "US" / "k031" / "UNP"
    et_dir.mkdir(parents=True)

    resolved = resolve_et_dir(str(tmp_path), "US", "k031", "UNP")

    assert resolved == et_dir


def test_resolve_pattern_substitutes_yymm():
    assert resolve_pattern("YYMM.M*", "2610") == "2610.M*"


def test_resolve_pattern_requires_yymm_placeholder():
    with pytest.raises(ValueError):
        resolve_pattern("no-placeholder.csv", "2610")


def test_list_matching_files_sorted(tmp_path):
    (tmp_path / "2610.M002").write_text("b")
    (tmp_path / "2610.M001").write_text("a")
    (tmp_path / "2609.M001").write_text("c")

    matches = list_matching_files(tmp_path, "YYMM.M*", "2610")

    assert [p.name for p in matches] == ["2610.M001", "2610.M002"]
