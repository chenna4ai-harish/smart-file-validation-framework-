"""Tests for core.preamble_detector — header-location detection, headless.

Covers: preamble at line 0/6/8; the same source drifting from 8 to 10 lines
of preamble (must PASS with a PREAMBLE_DRIFT note, never fail); ';' and TAB
delimited; fixed-width with double-quoted commas in data; blank-line-
separated records; UTF-8 / UTF-16-BOM / Big5 encodings; non-English (CJK)
header tokens; a genuinely ambiguous cold start (LOW_CONFIDENCE_STOP); and a
real column change against a baseline (SCHEMA_MISMATCH, distinct from drift).
"""

from __future__ import annotations

from pathlib import Path

from core.partner_models import HeaderDetectionOutcome, HeaderOverride
from core.preamble_detector import detect_header


def _write(tmp_path: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding=encoding)
    return path


# Real metadata preambles are free text, not uniformly-shaped like tabular
# data — some lines happen to contain a comma, some don't, unlike the header/
# data block below them. Mixing shapes here is deliberate: it's what makes
# these fixtures realistic rather than a pathological "N identical lines"
# corner case (see test_low_confidence_cold_start_stop for that case, crafted
# on purpose).
_PREAMBLE_TEMPLATES = [
    "Report generated 2026-01-01",
    "Prepared by John Doe, Analyst",
    "Contact data-ops@example.com",
    "Batch ID 20260101, run 1, region US",
    "Confidential internal use only",
    "Source system CRM-3, extract job 42",
    "Schema version 4",
    "Do not distribute, keep internal",
    "Generated overnight by batch process",
    "File owner: partner integrations team",
]


def _with_preamble(n: int, header: str, rows: list[str]) -> str:
    preamble = "\n".join(_PREAMBLE_TEMPLATES[i % len(_PREAMBLE_TEMPLATES)] for i in range(n))
    body = "\n".join([header] + rows)
    return (preamble + "\n" + body + "\n") if n else (body + "\n")


DELIMITED_ROWS = ["1001,Alice,50.00", "1002,Bob,75.00", "1003,Cara,20.00"]
DELIMITED_HEADER = "Order_ID,Customer_Name,Amount"


def test_cold_start_preamble_0(tmp_path):
    path = _write(tmp_path, "p0.csv", _with_preamble(0, DELIMITED_HEADER, DELIMITED_ROWS))

    result = detect_header(path, "delimited")

    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_line_index == 0
    assert result.header_tokens == ["Order_ID", "Customer_Name", "Amount"]


def test_cold_start_preamble_6(tmp_path):
    path = _write(tmp_path, "p6.csv", _with_preamble(6, DELIMITED_HEADER, DELIMITED_ROWS))

    result = detect_header(path, "delimited")

    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_line_index == 6
    assert result.preamble_line_count == 6


def test_cold_start_preamble_8(tmp_path):
    path = _write(tmp_path, "p8.csv", _with_preamble(8, DELIMITED_HEADER, DELIMITED_ROWS))

    result = detect_header(path, "delimited")

    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_line_index == 8


def test_same_source_preamble_drift_8_to_10_passes_not_fails(tmp_path):
    baseline_path = _write(
        tmp_path, "baseline.csv", _with_preamble(8, DELIMITED_HEADER, DELIMITED_ROWS)
    )
    baseline_result = detect_header(baseline_path, "delimited")
    assert baseline_result.header_line_index == 8

    current_path = _write(
        tmp_path, "current.csv", _with_preamble(10, DELIMITED_HEADER, DELIMITED_ROWS)
    )
    current_result = detect_header(
        current_path,
        "delimited",
        baseline_tokens=baseline_result.header_tokens,
        baseline_header_line_index=baseline_result.header_line_index,
    )

    # Must PASS (relocate the header), not fail — a moved preamble is never a
    # schema mismatch.
    assert current_result.outcome == HeaderDetectionOutcome.PREAMBLE_DRIFT
    assert current_result.header_line_index == 10
    assert current_result.header_tokens == baseline_result.header_tokens
    assert "preamble" in current_result.message.lower()


def test_semicolon_delimiter_detected(tmp_path):
    text = "Order_ID;Customer_Name;Amount\n1001;Alice;50.00\n1002;Bob;75.00\n"
    path = _write(tmp_path, "semi.csv", text)

    result = detect_header(path, "delimited")

    assert result.delimiter == ";"
    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_tokens == ["Order_ID", "Customer_Name", "Amount"]


def test_tab_delimiter_detected(tmp_path):
    text = "Order_ID\tCustomer_Name\tAmount\n1001\tAlice\t50.00\n1002\tBob\t75.00\n"
    path = _write(tmp_path, "tab.csv", text)

    result = detect_header(path, "delimited")

    assert result.delimiter == "\t"
    assert result.outcome == HeaderDetectionOutcome.OK


def test_fixed_width_with_double_quoted_commas_in_data(tmp_path):
    # ID (0-10), NAME (11-25, may contain a quoted comma), STATUS (26-33).
    lines = [
        "ID         NAME                    STATUS  ",
        '0001234567 "Doe, John"              Open    ',
        '0009876543 "Smith, Jane"            Closed  ',
    ]
    path = _write(tmp_path, "fw_quoted.txt", "\n".join(lines) + "\n")

    result = detect_header(path, "fixed_width")

    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_line_index == 0
    assert result.header_tokens == ["ID", "NAME", "STATUS"]


def test_blank_line_separated_records(tmp_path):
    text = (
        "Order_ID,Customer_Name,Amount\n"
        "\n"
        "1001,Alice,50.00\n"
        "\n"
        "1002,Bob,75.00\n"
        "\n"
    )
    path = _write(tmp_path, "blank_sep.csv", text)

    result = detect_header(path, "delimited")

    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_line_index == 0
    assert result.header_tokens == ["Order_ID", "Customer_Name", "Amount"]


def test_utf16_bom_encoding_detected(tmp_path):
    text = _with_preamble(2, DELIMITED_HEADER, DELIMITED_ROWS)
    path = tmp_path / "utf16.csv"
    path.write_text(text, encoding="utf-16")  # Python writes a BOM by default

    result = detect_header(path, "delimited")

    assert result.encoding.lower().startswith("utf-16")
    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_line_index == 2


def test_big5_encoding_with_cjk_header_detected(tmp_path):
    header = "客戶編號,姓名,狀態"
    rows = ["0001,王小明,開立", "0002,陳大文,結案"]
    text = _with_preamble(3, header, rows)
    path = tmp_path / "big5.csv"
    path.write_text(text, encoding="big5")

    result = detect_header(path, "delimited", encoding_hint="big5")

    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_line_index == 3
    assert result.header_tokens == ["客戶編號", "姓名", "狀態"]


def test_low_confidence_cold_start_stop(tmp_path):
    # Every line is plain non-numeric text with the same field count — the
    # structural heuristic genuinely cannot tell preamble/title lines from
    # the real header without a baseline to match against.
    text = (
        "Region,Report,Note\n"
        "Order,Customer,Amount\n"
        "Order_ID,Customer_ID,Amount\n"
        "Alpha,Beta,Gamma\n"
        "Delta,Epsilon,Zeta\n"
    )
    path = _write(tmp_path, "ambiguous.csv", text)

    result = detect_header(path, "delimited")

    assert result.outcome == HeaderDetectionOutcome.LOW_CONFIDENCE_STOP
    assert result.header_line_index is None
    assert len(result.candidate_lines) >= 2  # genuinely ambiguous, not a single clear winner


def test_schema_mismatch_on_genuine_column_change(tmp_path):
    baseline_tokens = ["Order_ID", "Customer_Name", "Amount"]
    unrelated_text = "Foo,Bar,Baz,Qux\nzz,yy,xx,ww\n"
    path = _write(tmp_path, "changed.csv", unrelated_text)

    result = detect_header(path, "delimited", baseline_tokens=baseline_tokens)

    assert result.outcome == HeaderDetectionOutcome.SCHEMA_MISMATCH
    assert result.header_line_index is None
    assert "signature" in result.message.lower() or "changed" in result.message.lower()


def test_header_line_index_override_wins_without_detection(tmp_path):
    # A line that would never be picked by any heuristic (looks like data),
    # but the override says to trust it anyway.
    text = "not a real header,42,zz\n1001,Alice,50.00\n"
    path = _write(tmp_path, "override.csv", text)

    result = detect_header(
        path, "delimited", header_override=HeaderOverride(header_line_index=0)
    )

    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_line_index == 0


def test_header_tokens_override_used_as_signature(tmp_path):
    path = _write(
        tmp_path, "tokens_override.csv", _with_preamble(4, DELIMITED_HEADER, DELIMITED_ROWS)
    )

    result = detect_header(
        path,
        "delimited",
        header_override=HeaderOverride(header_tokens=["Order_ID", "Customer_Name", "Amount"]),
    )

    assert result.outcome == HeaderDetectionOutcome.OK
    assert result.header_line_index == 4
