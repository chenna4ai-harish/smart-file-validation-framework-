"""Persistence for PartnerFiles Schema Monitor baselines, keyed by {market}/{et}.

Mirrors core/profile_manager.py's save/load-by-key pattern
(write_text(model.model_dump_json(indent=2)) / Model.model_validate_json(...)),
with one deliberate difference: no {name}_v{version} suffix — every schema
read overwrites the baseline for its {market}/{et} (per the spec's "every
read becomes the next baseline"), so this is a single current value, not a
version history.
"""

from __future__ import annotations

from pathlib import Path

from core.partner_models import PartnerSchemaSnapshot

DEFAULT_BASELINES_DIR = Path("partner_baselines")


class BaselineNotFoundError(Exception):
    """Raised when no baseline exists yet for a given {market}/{et}."""


def baseline_path(baselines_dir: Path, market: str, partner_code: str, et: str) -> Path:
    return baselines_dir / market / partner_code / f"{et}.json"


def save_baseline(
    snapshot: PartnerSchemaSnapshot, baselines_dir: Path = DEFAULT_BASELINES_DIR
) -> Path:
    path = baseline_path(baselines_dir, snapshot.market, snapshot.partner_code, snapshot.et)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(snapshot.model_dump_json(indent=2), encoding="utf-8")
    return path


def load_baseline(
    market: str, partner_code: str, et: str, baselines_dir: Path = DEFAULT_BASELINES_DIR
) -> PartnerSchemaSnapshot:
    path = baseline_path(baselines_dir, market, partner_code, et)
    if not path.exists():
        raise BaselineNotFoundError(f"No baseline for {market}/{partner_code}/{et} at {path}")
    return PartnerSchemaSnapshot.model_validate_json(path.read_text(encoding="utf-8"))


def list_baselines(baselines_dir: Path = DEFAULT_BASELINES_DIR) -> list[PartnerSchemaSnapshot]:
    if not baselines_dir.exists():
        return []
    snapshots = [
        PartnerSchemaSnapshot.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted(baselines_dir.glob("*/*/*.json"))
    ]
    return sorted(snapshots, key=lambda s: (s.market, s.partner_code, s.et))
