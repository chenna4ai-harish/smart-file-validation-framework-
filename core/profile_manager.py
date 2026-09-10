"""Persistence and lifecycle management for validation profiles on disk.

All functions operate on plain paths and ValidationProfile objects — no
Gradio dependency, so profiles can be managed entirely from a script or
pytest.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from core.models import ValidationProfile

DEFAULT_PROFILES_DIR = Path("profiles")


class ProfileNotFoundError(Exception):
    """Raised when a profile file does not exist on disk."""


def profile_path(profiles_dir: Path, profile_name: str, version: str) -> Path:
    return profiles_dir / f"{profile_name}_v{version}.json"


def save_profile(profile: ValidationProfile, profiles_dir: Path = DEFAULT_PROFILES_DIR) -> Path:
    profiles_dir.mkdir(parents=True, exist_ok=True)
    path = profile_path(profiles_dir, profile.profile_name, profile.version)
    path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
    return path


def load_profile(path: Path) -> ValidationProfile:
    if not path.exists():
        raise ProfileNotFoundError(f"Profile not found: {path}")
    return ValidationProfile.model_validate_json(path.read_text(encoding="utf-8"))


def list_profiles_with_paths(
    profiles_dir: Path = DEFAULT_PROFILES_DIR,
) -> list[tuple[Path, ValidationProfile]]:
    if not profiles_dir.exists():
        return []
    pairs = [(p, load_profile(p)) for p in sorted(profiles_dir.glob("*.json"))]
    return sorted(pairs, key=lambda pair: (pair[1].profile_name, pair[1].version))


def list_profiles(profiles_dir: Path = DEFAULT_PROFILES_DIR) -> list[ValidationProfile]:
    return [profile for _, profile in list_profiles_with_paths(profiles_dir)]


def delete_profile(path: Path) -> None:
    if not path.exists():
        raise ProfileNotFoundError(f"Profile not found: {path}")
    path.unlink()


def clone_profile(
    source_path: Path,
    new_profile_name: str,
    new_version: str = "1.0",
    profiles_dir: Path = DEFAULT_PROFILES_DIR,
) -> Path:
    source = load_profile(source_path)
    clone = source.model_copy(
        update={
            "profile_name": new_profile_name,
            "version": new_version,
            "created_date": datetime.now(),
        }
    )
    return save_profile(clone, profiles_dir)
