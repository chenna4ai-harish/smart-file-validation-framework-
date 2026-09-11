"""Header-location detection for partner files with a variable-length preamble.

Partner files can carry a metadata/title block of unknown, drifting length
before the real header + data. The design decision (see
partnerfiles_schema_monitor_spec.md and TECHNICAL_DOCUMENTATION.md Part II):
never store "skip N lines" as truth. The HEADER TOKEN SIGNATURE (the saved
baseline's column names — core/schema_baseline_manager.py already persists
exactly this) is what gets matched against; the preamble line count is a
derived, informational observation, re-computed every run.

File format (delimited vs fixed-width) is assumed already known per source
(via partner_config.resolve_file_format) and is not detected here. Encoding
and delimiter ARE re-detected on every call — both can drift for the same
source between months, so neither is trusted from a prior run.

Four possible outcomes (core.partner_models.HeaderDetectionOutcome):
- OK — header located (first read, override, or matches the expected line).
- PREAMBLE_DRIFT — header located, but at a different physical line than the
  baseline recorded. Non-fatal, never a schema-mismatch signal.
- SCHEMA_MISMATCH — a baseline signature exists but nothing in the scan
  window matches it with acceptable confidence. Hard stop.
- LOW_CONFIDENCE_STOP — cold start only; the structural fallback heuristic
  can't confidently pick one header line. Nothing is persisted.

"Preamble moved" and "columns changed" are different signals and must never
be conflated — same principle as rename-candidates never being asserted, and
schema_diff.compare_schemas being a different question from validator.check_schema.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from core.partner_models import HeaderDetectionOutcome, HeaderDetectionResult, HeaderOverride
from core.profiler import ProfilingError, detect_encoding, infer_fixed_width_colspecs

DELIMITER_CANDIDATES: tuple[str, ...] = (";", "\t", ",", "|")

# Starting defaults, explicitly not validated against real data yet (no real
# Big5/GB18030/UTF-16 partner samples exist in this repo) — expect to tune
# these once run against actual partner files.
FOUND_THRESHOLD = 0.5  # min Jaccard overlap to accept a primary-path match
DATA_BLOCK_CONSISTENCY_THRESHOLD = 0.6  # min fraction of "below" rows matching modal shape
MIN_DATA_ROWS_BELOW = 1  # rows needed below a candidate to trust it as a real data block


def _tokenize(
    line: str,
    file_format: str,
    delimiter: str | None = None,
    colspecs: list[list[int]] | None = None,
) -> list[str]:
    """Splits a line into comparable tokens for header matching only — this does
    not decide the FINAL column boundaries used to actually read the file
    (that's always core/profiler.py's own colspecs inference, run fresh after
    the header line is known). For fixed-width, tokenizing by a whitespace-run
    regex is too fragile — internal column gaps can be a single space in data
    rows while the header has a wide gap at the same position (this sample
    file does exactly that) — so fixed-width tokenizes by slicing on colspecs
    inferred (via the same infer_fixed_width_colspecs heuristic core/profiler.py
    uses) over the whole scan window, the same gap-must-be-blank-in-every-line
    logic that already works for the real read. No ASCII/case assumptions
    anywhere here, so this works for CJK/Cyrillic token sets too.
    """
    if file_format == "delimited" and delimiter:
        raw_tokens = line.split(delimiter)
    elif file_format == "fixed_width" and colspecs:
        raw_tokens = [line[start:end] if start < len(line) else "" for start, end in colspecs]
    else:
        raw_tokens = re.split(r"\s{2,}|\t+", line.strip())
    return [t.strip().strip("\"'") for t in raw_tokens if t.strip() != ""]


def _is_numeric_token(token: str) -> bool:
    try:
        float(token.replace(",", ""))
        return True
    except ValueError:
        return False


def _jaccard(a: list[str], b: list[str]) -> float:
    set_a, set_b = set(a), set(b)
    union = set_a | set_b
    if not union:
        return 1.0
    return len(set_a & set_b) / len(union)


def _longest_consistent_run(lines: list[str], delimiter: str) -> tuple[int, int]:
    """Returns (run_length, field_count) for the longest run of CONSECUTIVE
    lines sharing the same field count (>=2) for this delimiter.

    Using the longest contiguous run rather than the modal count over the
    whole window is deliberate: a preamble block that outnumbers the real
    header+data lines would otherwise dominate the mode and pick the wrong
    (or no) delimiter — the real header+data block is a contiguous run, so
    this stays robust regardless of how much preamble text precedes it.
    """
    best_run = 0
    best_count = 0
    current_run = 0
    current_count: int | None = None
    for line in lines:
        if not line.strip():
            current_run = 0
            current_count = None
            continue
        count = line.count(delimiter) + 1
        if count == current_count:
            current_run += 1
        else:
            current_count = count
            current_run = 1
        if current_count >= 2 and current_run > best_run:
            best_run = current_run
            best_count = current_count
    return best_run, best_count


def detect_delimiter(lines: list[str], encoding_bias: str | None = None) -> str:
    """Picks the delimiter with the longest contiguous consistent-field-count run.

    The "';' for UTF-8 exports / TAB for UTF-16 exports" pattern is used only
    as a tiny tie-break bias, never a rule — always chosen empirically first.
    """
    best_delim = DELIMITER_CANDIDATES[0]
    best_score = -1.0
    for delim in DELIMITER_CANDIDATES:
        run_length, field_count = _longest_consistent_run(lines, delim)
        if field_count < 2:
            continue  # delimiter never actually appears — not a real candidate
        bias = 0.0
        if encoding_bias:
            enc = encoding_bias.lower()
            if delim == ";" and "utf-8" in enc:
                bias = 0.01
            elif delim == "\t" and "utf-16" in enc:
                bias = 0.01
        score = run_length + bias
        if score > best_score:
            best_score = score
            best_delim = delim
    return best_delim


def _locate_header_primary(
    indexed_lines: list[tuple[int, str]],
    baseline_tokens: list[str],
    file_format: str,
    delimiter: str | None,
    colspecs: list[list[int]] | None = None,
) -> tuple[int | None, float]:
    """Scores every candidate line by token overlap against the saved baseline
    signature (order-insensitive on purpose — reordering is a separately
    detected, legitimate diff; this only answers "where is the header")."""
    best_index: int | None = None
    best_score = 0.0
    for physical_index, line in indexed_lines:
        tokens = _tokenize(line, file_format, delimiter, colspecs)
        if not tokens:
            continue
        score = _jaccard(tokens, baseline_tokens)
        if score > best_score:
            best_score = score
            best_index = physical_index
    if best_score >= FOUND_THRESHOLD:
        return best_index, best_score
    return None, best_score


def _modal_token_count(token_rows: list[list[str]]) -> tuple[int, int]:
    counts = [len(row) for row in token_rows if row]
    if not counts:
        return 0, 0
    count, freq = Counter(counts).most_common(1)[0]
    return count, freq


def _columns_type_consistent(rows: list[list[str]], modal_count: int) -> bool:
    """No ASCII/case assumptions — only checks numeric-vs-not per column position,
    which holds regardless of script/language."""
    same_shape = [row for row in rows if len(row) == modal_count]
    for col in range(modal_count):
        values = [row[col] for row in same_shape]
        numeric_flags = [_is_numeric_token(v) for v in values]
        if any(numeric_flags) and not all(numeric_flags):
            return False
    return True


def _locate_header_fallback(
    indexed_lines: list[tuple[int, str]],
    file_format: str,
    delimiter: str | None,
    colspecs: list[list[int]] | None = None,
) -> tuple[int | None, float, list[str]]:
    """Cold-start structural heuristic: the first line whose token count equals
    the modal token count of the block below it, tokens non-numeric, columns
    type-consistent below. Script/language agnostic by construction."""
    tokenized = [(idx, _tokenize(line, file_format, delimiter, colspecs)) for idx, line in indexed_lines]

    candidates: list[tuple[int, str]] = []
    for pos, (idx, tokens) in enumerate(tokenized):
        if not tokens or any(_is_numeric_token(t) for t in tokens):
            continue
        below = [row for _, row in tokenized[pos + 1 :] if row]
        if len(below) < MIN_DATA_ROWS_BELOW:
            continue
        modal_count, modal_freq = _modal_token_count(below)
        if modal_count == 0 or modal_freq / len(below) < DATA_BLOCK_CONSISTENCY_THRESHOLD:
            continue
        if len(tokens) != modal_count:
            continue
        if not _columns_type_consistent(below, modal_count):
            continue
        candidates.append((idx, indexed_lines[pos][1]))

    if len(candidates) == 1:
        idx, line = candidates[0]
        return idx, 1.0, [line]
    if not candidates:
        return None, 0.0, []
    return None, 0.0, [line for _, line in candidates[:5]]


def detect_header(
    file_path: Path,
    file_format: str,
    encoding_hint: str | None = None,
    baseline_tokens: list[str] | None = None,
    baseline_header_line_index: int | None = None,
    header_override: HeaderOverride | None = None,
    scan_window: int = 40,
) -> HeaderDetectionResult:
    """Locates a partner file's header row and returns everything the rest of
    the pipeline needs (encoding, delimiter, header_line_index, tokens,
    outcome). Raises ProfilingError only for I/O-level failures (missing/
    unreadable/empty file) — a located-but-mismatched header is SCHEMA_MISMATCH
    or LOW_CONFIDENCE_STOP in the returned result, never an exception, so the
    caller can still write a report explaining what happened.
    """

    encoding = detect_encoding(file_path, encoding_hint)
    try:
        with open(file_path, encoding=encoding) as f:
            raw_lines = [line.rstrip("\r\n") for line in f]
    except (OSError, UnicodeDecodeError) as exc:
        raise ProfilingError(f"Could not read {file_path.name}: {exc}") from exc

    non_blank = [(i, line) for i, line in enumerate(raw_lines) if line.strip() != ""]
    if not non_blank:
        raise ProfilingError(f"{file_path.name} is empty.")

    window = non_blank[:scan_window]
    delimiter: str | None = None
    colspecs: list[list[int]] | None = None
    if file_format == "delimited":
        delimiter = detect_delimiter([line for _, line in window], encoding_bias=encoding)
    elif file_format == "fixed_width":
        colspecs = infer_fixed_width_colspecs([line for _, line in window])

    if header_override is not None and header_override.header_line_index is not None:
        idx = header_override.header_line_index
        line = raw_lines[idx] if 0 <= idx < len(raw_lines) else ""
        tokens = _tokenize(line, file_format, delimiter, colspecs)
        return HeaderDetectionResult(
            encoding=encoding,
            file_format=file_format,
            delimiter=delimiter,
            header_line_index=idx,
            preamble_line_count=idx,
            header_tokens=tokens,
            confidence=1.0,
            outcome=HeaderDetectionOutcome.OK,
            message=f"Using explicit header_line_index override ({idx}).",
        )

    if header_override is not None and header_override.header_tokens is not None:
        baseline_tokens = header_override.header_tokens

    if baseline_tokens:
        best_index, best_score = _locate_header_primary(
            window, baseline_tokens, file_format, delimiter, colspecs
        )
        if best_index is None:
            return HeaderDetectionResult(
                encoding=encoding,
                file_format=file_format,
                delimiter=delimiter,
                confidence=best_score,
                candidate_lines=[line for _, line in window],
                outcome=HeaderDetectionOutcome.SCHEMA_MISMATCH,
                message=(
                    f"Could not relocate a header matching the saved signature anywhere in "
                    f"the first {scan_window} non-blank lines (best overlap {best_score:.2f}). "
                    "Columns may have genuinely changed, or the file is unreadable — not "
                    "guessing further."
                ),
            )
        tokens = _tokenize(raw_lines[best_index], file_format, delimiter, colspecs)
        if baseline_header_line_index is not None and best_index != baseline_header_line_index:
            outcome = HeaderDetectionOutcome.PREAMBLE_DRIFT
            message = (
                f"Preamble drifted: expected header at line {baseline_header_line_index}, "
                f"found it at line {best_index} instead (same signature, columns unchanged)."
            )
        else:
            outcome = HeaderDetectionOutcome.OK
            message = f"Header located at line {best_index}, matching the saved signature."
        return HeaderDetectionResult(
            encoding=encoding,
            file_format=file_format,
            delimiter=delimiter,
            header_line_index=best_index,
            preamble_line_count=best_index,
            header_tokens=tokens,
            confidence=best_score,
            outcome=outcome,
            message=message,
        )

    # Cold start — no baseline signature to match against yet.
    idx, confidence, candidate_lines = _locate_header_fallback(
        window, file_format, delimiter, colspecs
    )
    if idx is None:
        return HeaderDetectionResult(
            encoding=encoding,
            file_format=file_format,
            delimiter=delimiter,
            confidence=0.0,
            candidate_lines=candidate_lines,
            outcome=HeaderDetectionOutcome.LOW_CONFIDENCE_STOP,
            message=(
                f"Cold start: could not confidently identify a single header line "
                f"({len(candidate_lines)} candidate(s) found). Needs one human "
                "confirmation before a baseline is saved."
            ),
        )
    tokens = _tokenize(raw_lines[idx], file_format, delimiter, colspecs)
    return HeaderDetectionResult(
        encoding=encoding,
        file_format=file_format,
        delimiter=delimiter,
        header_line_index=idx,
        preamble_line_count=idx,
        header_tokens=tokens,
        confidence=confidence,
        outcome=HeaderDetectionOutcome.OK,
        message=f"Cold start: unambiguous header found at line {idx}.",
    )
