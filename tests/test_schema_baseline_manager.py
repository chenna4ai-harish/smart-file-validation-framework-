"""Tests for core.schema_baseline_manager — save/load/list, headless, tmp_path isolated."""

import pytest

from core.models import DataType
from core.partner_models import PartnerColumnSchema, PartnerSchemaSnapshot
from core.schema_baseline_manager import BaselineNotFoundError, list_baselines, load_baseline, save_baseline


def _snapshot(market="US", partner_code="k031", et="UNP", yymm="2610"):
    return PartnerSchemaSnapshot(
        market=market,
        partner_code=partner_code,
        et=et,
        captured_yymm=yymm,
        source_file_name=f"{yymm}.M001",
        file_format="delimited",
        columns=[
            PartnerColumnSchema(name="Order_ID", order=0, data_type=DataType.STRING),
            PartnerColumnSchema(name="Amount", order=1, data_type=DataType.DECIMAL),
        ],
    )


def test_save_and_load_baseline_round_trips(tmp_path):
    snapshot = _snapshot()

    saved_path = save_baseline(snapshot, baselines_dir=tmp_path)

    assert saved_path == tmp_path / "US" / "k031" / "UNP.json"
    loaded = load_baseline("US", "k031", "UNP", baselines_dir=tmp_path)
    assert loaded == snapshot


def test_load_missing_baseline_raises(tmp_path):
    with pytest.raises(BaselineNotFoundError):
        load_baseline("US", "k031", "UNP", baselines_dir=tmp_path)


def test_save_baseline_overwrites_previous_capture(tmp_path):
    save_baseline(_snapshot(yymm="2609"), baselines_dir=tmp_path)
    save_baseline(_snapshot(yymm="2610"), baselines_dir=tmp_path)

    loaded = load_baseline("US", "k031", "UNP", baselines_dir=tmp_path)
    assert loaded.captured_yymm == "2610"


def test_same_market_et_different_partner_code_does_not_collide(tmp_path):
    save_baseline(_snapshot(partner_code="k031", yymm="2609"), baselines_dir=tmp_path)
    save_baseline(_snapshot(partner_code="k144", yymm="2610"), baselines_dir=tmp_path)

    assert load_baseline("US", "k031", "UNP", baselines_dir=tmp_path).captured_yymm == "2609"
    assert load_baseline("US", "k144", "UNP", baselines_dir=tmp_path).captured_yymm == "2610"


def test_list_baselines_returns_all_sorted(tmp_path):
    save_baseline(_snapshot(market="US", partner_code="k031", et="UNP"), baselines_dir=tmp_path)
    save_baseline(_snapshot(market="DE", partner_code="k002", et="ABC"), baselines_dir=tmp_path)

    baselines = list_baselines(tmp_path)

    assert [(s.market, s.partner_code, s.et) for s in baselines] == [
        ("DE", "k002", "ABC"),
        ("US", "k031", "UNP"),
    ]


def test_list_baselines_on_missing_dir_returns_empty(tmp_path):
    assert list_baselines(tmp_path / "does_not_exist") == []
