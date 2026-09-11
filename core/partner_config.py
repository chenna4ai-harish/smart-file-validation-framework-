"""Loading and resolution for the PartnerFiles Schema Monitor's top-level config.

Mirrors profile_manager.load_profile's exists-check + model_validate_json
pattern (core/profile_manager.py).
"""

from __future__ import annotations

from pathlib import Path

from core.partner_models import HeaderOverride, PartnerFilesConfig

DEFAULT_CONFIG_PATH = Path("config/partner_config.json")


class PartnerConfigNotFoundError(Exception):
    """Raised when the partner config file does not exist on disk."""


def load_partner_config(path: Path = DEFAULT_CONFIG_PATH) -> PartnerFilesConfig:
    if not path.exists():
        raise PartnerConfigNotFoundError(f"Partner config not found: {path}")
    return PartnerFilesConfig.model_validate_json(path.read_text(encoding="utf-8"))


def _source_key(market: str, partner_code: str, et: str) -> str:
    return f"{market}/{partner_code}/{et}"


def resolve_file_format(config: PartnerFilesConfig, market: str, partner_code: str, et: str) -> str:
    return config.file_formats.get(_source_key(market, partner_code, et), config.default_file_format)


def resolve_encoding_hint(
    config: PartnerFilesConfig, market: str, partner_code: str, et: str
) -> str | None:
    return config.encoding_hints.get(_source_key(market, partner_code, et))


def resolve_header_override(
    config: PartnerFilesConfig, market: str, partner_code: str, et: str
) -> HeaderOverride | None:
    return config.header_overrides.get(_source_key(market, partner_code, et))
