"""Shared low-level type/date helpers used by both profiler.py and validator.py."""

from __future__ import annotations

import re
from datetime import datetime

# Numeric formats, parsed via datetime.strptime — no locale dependency.
DATE_FORMATS: dict[str, str] = {
    "yyyy-MM-dd": "%Y-%m-%d",
    "dd/MM/yyyy": "%d/%m/%Y",
    "dd-MM-yyyy": "%d-%m-%Y",
    "dd.MM.yyyy": "%d.%m.%Y",
    "MM/dd/yyyy": "%m/%d/%Y",
    "MM-dd-yyyy": "%m-%d-%Y",
    "MM.dd.yyyy": "%m.%d.%Y",
    "yyyy/MM/dd": "%Y/%m/%d",
    "yyyy.MM.dd": "%Y.%m.%d",
    "yyyyMMdd": "%Y%m%d",
}

# Month-name formats. Parsed with a fixed English abbreviation table rather
# than strptime's %b, which is locale-dependent — relying on %b would make
# parsing silently succeed or fail differently depending on the OS locale of
# whatever machine runs this code, which is not something a validation engine
# should depend on.
_MONTH_ABBREVIATIONS: dict[str, int] = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

MONTH_NAME_DATE_FORMATS: dict[str, re.Pattern[str]] = {
    "dd-MMM-yyyy": re.compile(r"^(?P<day>\d{1,2})-(?P<month>[A-Za-z]{3})-(?P<year>\d{4})$"),
    "dd MMM yyyy": re.compile(r"^(?P<day>\d{1,2}) (?P<month>[A-Za-z]{3}) (?P<year>\d{4})$"),
    "MMM dd, yyyy": re.compile(r"^(?P<month>[A-Za-z]{3}) (?P<day>\d{1,2}), (?P<year>\d{4})$"),
}

ALL_DATE_FORMAT_LABELS: list[str] = list(DATE_FORMATS) + list(MONTH_NAME_DATE_FORMATS)


def is_int(value: str) -> bool:
    try:
        int(value)
        return True
    except ValueError:
        return False


def is_float(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def is_bool(value: str) -> bool:
    return value.strip().lower() in {"true", "false"}


def matches_date_format(value: str, strptime_format: str) -> bool:
    try:
        datetime.strptime(value, strptime_format)
        return True
    except ValueError:
        return False


def _parse_month_name_date(value: str, pattern: re.Pattern[str]) -> datetime | None:
    match = pattern.match(value)
    if not match:
        return None
    month = _MONTH_ABBREVIATIONS.get(match.group("month").lower())
    if month is None:
        return None
    try:
        return datetime(int(match.group("year")), month, int(match.group("day")))
    except ValueError:
        return None


def _matches_label(value: str, label: str) -> bool:
    if label in DATE_FORMATS:
        return matches_date_format(value, DATE_FORMATS[label])
    pattern = MONTH_NAME_DATE_FORMATS.get(label)
    return pattern is not None and _parse_month_name_date(value, pattern) is not None


def parse_date(value: str, format_labels: list[str] | None = None) -> tuple[datetime, str] | None:
    """Tries each candidate format label, returns (parsed, label) on first match."""
    labels = format_labels if format_labels else ALL_DATE_FORMAT_LABELS
    for label in labels:
        if label in DATE_FORMATS:
            try:
                return datetime.strptime(value, DATE_FORMATS[label]), label
            except ValueError:
                continue
        else:
            pattern = MONTH_NAME_DATE_FORMATS.get(label)
            if pattern is None:
                continue
            parsed = _parse_month_name_date(value, pattern)
            if parsed is not None:
                return parsed, label
    return None


def detect_date_format(non_empty_values: list[str]) -> str | None:
    for label in ALL_DATE_FORMAT_LABELS:
        if all(_matches_label(v, label) for v in non_empty_values):
            return label
    return None
