"""Tests for core.partner_config — load/round-trip/resolve, headless, tmp_path isolated."""

import json

import pytest

from core.partner_config import (
    PartnerConfigNotFoundError,
    load_partner_config,
    resolve_encoding_hint,
    resolve_file_format,
    resolve_header_override,
)
from core.partner_models import PartnerFilesConfig


def _write_config(tmp_path, **overrides):
    data = {
        "partnerfiles_root": "D:/SASData/Partnerfiles",
        "bootstrap_lookback_months": 6,
        "default_file_format": "delimited",
        "file_formats": {"US/k031/UNP": "fixed_width"},
        "encoding_hints": {"HK/k031/UNP": "big5"},
        "header_overrides": {"HK/k144/UNP": {"header_line_index": 6}},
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
    assert config.file_formats == {"US/k031/UNP": "fixed_width"}
    assert config.encoding_hints == {"HK/k031/UNP": "big5"}


def test_load_partner_config_missing_file_raises(tmp_path):
    with pytest.raises(PartnerConfigNotFoundError):
        load_partner_config(tmp_path / "does_not_exist.json")


def test_resolve_file_format_uses_market_partner_et_override(tmp_path):
    config = load_partner_config(_write_config(tmp_path))

    assert resolve_file_format(config, "US", "k031", "UNP") == "fixed_width"


def test_resolve_file_format_falls_back_to_default(tmp_path):
    config = load_partner_config(_write_config(tmp_path))

    assert resolve_file_format(config, "DE", "k999", "OTHER") == "delimited"


def test_resolve_file_format_same_et_different_partner_does_not_collide(tmp_path):
    config = load_partner_config(_write_config(tmp_path))

    assert resolve_file_format(config, "US", "k144", "UNP") == "delimited"


def test_resolve_encoding_hint(tmp_path):
    config = load_partner_config(_write_config(tmp_path))

    assert resolve_encoding_hint(config, "HK", "k031", "UNP") == "big5"
    assert resolve_encoding_hint(config, "HK", "k144", "UNP") is None


def test_resolve_header_override(tmp_path):
    config = load_partner_config(_write_config(tmp_path))

    override = resolve_header_override(config, "HK", "k144", "UNP")
    assert override.header_line_index == 6
    assert resolve_header_override(config, "HK", "k031", "UNP") is None
