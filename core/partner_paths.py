"""Path resolution and YYMM month arithmetic for the PartnerFiles Schema Monitor.

Two genuinely new concerns, kept in one module because both exist purely to
satisfy the spec's "same code, no modification" requirement across local vs.
UNC roots and across month boundaries:

- Path normalization: `normalize_root` is the ONLY place separator style is
  dealt with. Everything downstream (resolve_et_dir, list_matching_files)
  works off a `pathlib.Path` and never touches a raw string again — avoiding
  the "stray '/' inside a UNC path" failure mode the spec explicitly warns
  about.
- YYMM rollover: always via dateutil.relativedelta, never string/modulo math
  (2610 -> 2609 is fine with naive math, 2601 -> 2512 is not).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path, PureWindowsPath

from dateutil.relativedelta import relativedelta


class InvalidYymmError(ValueError):
    """Raised for a malformed or out-of-range YYMM token."""


class PartnerPathError(Exception):
    """Raised when a resolved {MARKET}/{ET} directory doesn't exist or isn't reachable.

    Deliberately distinct from "no files matched the pattern" (see
    schema_readers.py / partner_monitor.py) — a dead UNC mount or a typoed
    MARKET/ET should not look identical to "nothing was submitted this month."
    """


def yymm_to_date(yymm: str) -> date:
    if len(yymm) != 4 or not yymm.isdigit():
        raise InvalidYymmError(f"Invalid YYMM token: {yymm!r}")
    yy, mm = int(yymm[:2]), int(yymm[2:])
    if not 1 <= mm <= 12:
        raise InvalidYymmError(f"Invalid month in YYMM token: {yymm!r}")
    return date(2000 + yy, mm, 1)


def date_to_yymm(d: date) -> str:
    return f"{d.year % 100:02d}{d.month:02d}"


def decrement_yymm(yymm: str, months: int = 1) -> str:
    """Decrements a YYMM token by `months`, with correct year rollover.

    e.g. decrement_yymm("2610") == "2609"; decrement_yymm("2601") == "2512".
    """
    return date_to_yymm(yymm_to_date(yymm) - relativedelta(months=months))


def walk_back_yymm(target_yymm: str, max_months: int) -> Iterator[str]:
    """Yields target-1, target-2, ... target-max_months, in that order."""
    for i in range(1, max_months + 1):
        yield decrement_yymm(target_yymm, i)


def normalize_root(partnerfiles_root: str) -> PureWindowsPath:
    """Parses either separator style (local 'D:/...' or UNC '\\\\server\\...')
    into a PureWindowsPath, deterministically regardless of host OS. This is
    the one place separator style is handled; everything else joins paths
    with the `/` operator and never string-concatenates.
    """
    return PureWindowsPath(partnerfiles_root)


def resolve_et_dir(partnerfiles_root: str, market: str, partner_code: str, et: str) -> Path:
    joined = normalize_root(partnerfiles_root) / market / partner_code / et
    et_dir = Path(str(joined))
    if not et_dir.exists():
        raise PartnerPathError(
            f"Partner directory not found or not reachable: {et_dir} "
            f"(check partnerfiles_root, MARKET, PARTNER_CODE, and ET — a dead network "
            f"mount looks the same as a typo from here)."
        )
    return et_dir


def resolve_pattern(pattern: str, yymm: str) -> str:
    if "YYMM" not in pattern:
        raise ValueError(f"Pattern {pattern!r} has no YYMM placeholder")
    return pattern.replace("YYMM", yymm)


def list_matching_files(et_dir: Path, pattern: str, yymm: str) -> list[Path]:
    return sorted(et_dir.glob(resolve_pattern(pattern, yymm)))
