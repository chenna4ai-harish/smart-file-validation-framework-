"""Tests for core.utils date parsing — including the locale-independent month-name formats."""

from core.utils import detect_date_format, parse_date


def test_parse_date_accepts_dotted_formats():
    assert parse_date("15.01.2024", ["dd.MM.yyyy"]) is not None
    assert parse_date("01.15.2024", ["MM.dd.yyyy"]) is not None
    assert parse_date("2024.01.15", ["yyyy.MM.dd"]) is not None


def test_parse_date_accepts_year_first_slash_format():
    assert parse_date("2024/01/15", ["yyyy/MM/dd"]) is not None


def test_parse_date_accepts_month_name_formats():
    assert parse_date("15-Jan-2024", ["dd-MMM-yyyy"]) is not None
    assert parse_date("15 Jan 2024", ["dd MMM yyyy"]) is not None
    assert parse_date("Jan 15, 2024", ["MMM dd, yyyy"]) is not None


def test_parse_date_month_name_is_case_insensitive():
    assert parse_date("15-JAN-2024", ["dd-MMM-yyyy"]) is not None
    assert parse_date("15-jan-2024", ["dd-MMM-yyyy"]) is not None


def test_parse_date_month_name_rejects_invalid_day():
    # Feb 30 doesn't exist — must be rejected, not silently truncated.
    assert parse_date("30-Feb-2024", ["dd-MMM-yyyy"]) is None


def test_parse_date_month_name_rejects_unknown_month_abbreviation():
    assert parse_date("15-Xyz-2024", ["dd-MMM-yyyy"]) is None


def test_parse_date_multiple_formats_accepts_either():
    formats = ["dd/MM/yyyy", "dd-MM-yyyy"]
    assert parse_date("15/01/2024", formats) is not None
    assert parse_date("15-01-2024", formats) is not None
    assert parse_date("2024-01-15", formats) is None


def test_detect_date_format_recognizes_month_name_columns():
    assert detect_date_format(["15-Jan-2024", "22-Feb-2024", "01-Mar-2024"]) == "dd-MMM-yyyy"
