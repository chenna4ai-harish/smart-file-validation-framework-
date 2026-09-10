"""Tests for core.partner_config — load/round-trip/resolve, headless, tmp_path isolated."""

import json

import pytest

from core.partner_config import PartnerConfigNotFoundError, load_partner_config, resolve_file_format
from core.partner_models import PartnerFilesConfig


def _write_config(tmp_path, **overrides):
    data = {
        "partnerfiles_root": "D:/SASData/Partnerfiles",
        "bootstrap_lookback_months": 6,
        "default_file_format": "delimited",
        "file_formats": {"US/UNP": "fixed_width"},
    }
    data.update(overrides)
    path = tmp_path / "partner_config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_load_partner_config_round_trips(tmp_path):
    path = _write_config(tmp_path)

    config = load_partner_config(path)

    assert isinstance(config, PartnerFilesConfig)
    assert config.partnerfiles_root == "D:/SASData/Partnerfiles"
    assert config.bootstrap_lookback_months == 6
    assert config.file_formats == {"US/UNP": "fixed_width"}


def test_load_partner_config_missing_file_raises(tmp_path):
    with pytest.raises(PartnerConfigNotFoundError):
        load_partner_config(tmp_path / "does_not_exist.json")


def test_resolve_file_format_uses_market_et_override(tmp_path):
    config = load_partner_config(_write_config(tmp_path))

    assert resolve_file_format(config, "US", "UNP") == "fixed_width"


def test_resolve_file_format_falls_back_to_default(tmp_path):
    config = load_partner_config(_write_config(tmp_path))

    assert resolve_file_format(config, "DE", "OTHER") == "delimited"
