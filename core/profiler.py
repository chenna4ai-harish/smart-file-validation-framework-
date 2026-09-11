"""Automatic file and column profiling for sample files.

Given a sample file, detects file-level metadata (encoding, delimiter, header,
etc.) and per-column metadata (data type, lengths, nullability, sample values,
leading-zero/numeric flags, possible date format). Output feeds into
json_generator.py / profile_manager.py for profile creation.

Three entry points, one per file shape:
* profile_file — CSV / delimited / pipe / tab (anything csv.Sniffer can read).
* profile_fixed_width_file — column-position-based text files.
* profile_json_file — a flat JSON array of objects (see Edge Cases in
  requirements.md: nested JSON is out of scope for the POC).
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pandas as pd
from charset_normalizer import from_path

from core.models import ColumnMetadata, DataType, FileMetadata, FileType
from core.utils import detect_date_format, is_float, is_int

SAMPLE_VALUES_LIMIT = 5

_DELIMITER_FILE_TYPES: dict[str, FileType] = {
    ",": FileType.CSV,
    "|": FileType.PIPE_DELIMITED,
    "\t": FileType.TAB_DELIMITED,
}


def _infer_delimited_file_type(delimiter: str) -> FileType:
    return _DELIMITER_FILE_TYPES.get(delimiter, FileType.DELIMITED)

# pandas names a blank header cell "Unnamed: <position>" (e.g. from a stray
# trailing comma in a CSV export). If such a column also has no actual data in
# the sample, it's almost certainly an export artifact, not a real field —
# baking it into a profile means any file missing that exact same stray comma
# trips a schema mismatch later. Drop it during profiling instead.
_BLANK_HEADER_COLUMN_PATTERN = re.compile(r"^Unnamed: \d+$")


class ProfilingError(Exception):
    """Raised when a sample file cannot be profiled (corrupt, unreadable, etc.)."""


_BOM_ENCODINGS: list[tuple[bytes, str]] = [
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
]


def _detect_bom(file_path: Path) -> str | None:
    try:
        with open(file_path, "rb") as f:
            head = f.read(4)
    except OSError:
        return None
    for bom, encoding in _BOM_ENCODINGS:
        if head.startswith(bom):
            return encoding
    return None


def _hint_decodes_cleanly(file_path: Path, encoding: str) -> bool:
    """A hint is a bias, never trusted blindly — encoding can drift for a source
    between runs, so it must actually decode the sample before being used."""
    try:
        with open(file_path, encoding=encoding) as f:
            f.read(8192)
        return True
    except (OSError, UnicodeDecodeError, LookupError):
        return False


def detect_encoding(file_path: Path, encoding_hint: str | None = None) -> str:
    """Detects a file's encoding: BOM first (unambiguous when present), then an
    optional per-source hint (only if it actually decodes the sample — never
    trusted blindly, since encoding can drift for the same source over time),
    then charset-normalizer's best guess.
    """
    bom_encoding = _detect_bom(file_path)
    if bom_encoding is not None:
        return bom_encoding

    if encoding_hint and _hint_decodes_cleanly(file_path, encoding_hint):
        return encoding_hint

    try:
        result = from_path(file_path).best()
    except Exception as exc:
        raise ProfilingError(f"Could not detect encoding for {file_path.name}: {exc}") from exc
    if result is None or not result.encoding:
        return "utf-8"
    return result.encoding


def detect_dialect(
    file_path: Path, encoding: str, skip_rows: int = 0
) -> tuple[str, str | None, bool]:
    """Returns (delimiter, quote_char, header_exists), sniffed starting at skip_rows."""
    try:
        with open(file_path, encoding=encoding, newline="") as f:
            for _ in range(skip_rows):
                if f.readline() == "":
                    break
            sample = f.read(8192)
    except (OSError, UnicodeDecodeError) as exc:
        raise ProfilingError(f"Could not read sample from {file_path.name}: {exc}") from exc

    if not sample.strip():
        raise ProfilingError(f"{file_path.name} is empty.")

    try:
        dialect = csv.Sniffer().sniff(sample)
        header_exists = csv.Sniffer().has_header(sample)
    except csv.Error as exc:
        raise ProfilingError(f"Could not detect CSV dialect for {file_path.name}: {exc}") from exc

    return dialect.delimiter, dialect.quotechar, header_exists


def _is_bool(value: str) -> bool:
    return value.strip().lower() in {"true", "false"}


def profile_column(column_name: str, raw_values: list[str]) -> ColumnMetadata:
    """Profiles a single column from its raw string values (empty string == missing)."""

    nullable = any(v == "" for v in raw_values)
    non_empty_values = [v for v in raw_values if v != ""]

    if not non_empty_values:
        return ColumnMetadata(
            column_name=column_name,
            data_type=DataType.STRING,
            max_length=None,
            min_length=None,
            avg_length=None,
            nullable=True,
            sample_values=[],
            has_leading_zero=False,
            is_numeric=False,
            possible_date_format=None,
        )

    lengths = [len(v) for v in non_empty_values]
    is_numeric = all(is_int(v) or is_float(v) for v in non_empty_values)
    has_leading_zero = any(
        len(v) > 1 and v[0] == "0" and (is_int(v) or is_float(v)) for v in non_empty_values
    )
    possible_date_format = detect_date_format(non_empty_values)

    if possible_date_format is not None:
        data_type = DataType.DATE
    elif all(is_int(v) for v in non_empty_values) and not has_leading_zero:
        data_type = DataType.INTEGER
    elif all(is_int(v) or is_float(v) for v in non_empty_values) and not has_leading_zero:
        data_type = DataType.DECIMAL
    elif all(_is_bool(v) for v in non_empty_values):
        data_type = DataType.BOOLEAN
    else:
        data_type = DataType.STRING

    sample_values: list[str] = []
    for v in non_empty_values:
        if v not in sample_values:
            sample_values.append(v)
        if len(sample_values) == SAMPLE_VALUES_LIMIT:
            break

    return ColumnMetadata(
        column_name=column_name,
        data_type=data_type,
        max_length=max(lengths),
        min_length=min(lengths),
        avg_length=sum(lengths) / len(lengths),
        nullable=nullable,
        sample_values=sample_values,
        has_leading_zero=has_leading_zero,
        is_numeric=is_numeric,
        possible_date_format=possible_date_format,
    )


def profile_file(
    file_path: str | Path, skip_rows: int = 0, encoding_hint: str | None = None
) -> tuple[FileMetadata, list[ColumnMetadata]]:
    """Profiles a sample CSV file, returning file metadata and per-column metadata.

    skip_rows skips a leading preamble (default 0 — unused by SFVF's own callers,
    threaded in for the PartnerFiles Schema Monitor's header-location detection,
    see core/preamble_detector.py) before dialect sniffing and reading begin.

    Raises ProfilingError if the file cannot be read or parsed.
    """

    path = Path(file_path)
    if not path.exists():
        raise ProfilingError(f"File not found: {path}")

    encoding = detect_encoding(path, encoding_hint)
    delimiter, quote_char, header_exists = detect_dialect(path, encoding, skip_rows)

    try:
        df = pd.read_csv(
            path,
            sep=delimiter,
            quotechar=quote_char or '"',
            encoding=encoding,
            dtype=str,
            keep_default_na=False,
            na_filter=False,
            header=0 if header_exists else None,
            skiprows=skip_rows,
        )
    except (pd.errors.ParserError, UnicodeDecodeError, OSError) as exc:
        raise ProfilingError(f"Could not parse {path.name} as CSV: {exc}") from exc

    if not header_exists:
        df.columns = [f"column_{i + 1}" for i in range(len(df.columns))]

    columns_metadata = [
        profile_column(str(column_name), df[column_name].tolist()) for column_name in df.columns
    ]
    columns_metadata = [
        column
        for column in columns_metadata
        if not (_BLANK_HEADER_COLUMN_PATTERN.match(column.column_name) and not column.sample_values)
    ]

    file_metadata = FileMetadata(
        file_name=path.name,
        file_extension=path.suffix,
        file_type=_infer_delimited_file_type(delimiter),
        encoding=encoding,
        delimiter=delimiter,
        quote_char=quote_char,
        escape_char=None,
        header_exists=header_exists,
        column_count=len(columns_metadata),
        sample_record_count=len(df),
    )

    return file_metadata, columns_metadata


def json_keys_union(records: list[dict]) -> list[str]:
    """Union of all keys across records, in first-seen order (not every record need share all keys)."""

    keys: list[str] = []
    seen: set[str] = set()
    for record in records:
        for key in record:
            if key not in seen:
                seen.add(key)
                keys.append(key)
    return keys


def load_json_records(file_path: str | Path) -> list[dict]:
    """Loads and validates a flat JSON array of objects (POC scope — see Edge Cases: JSON File Scope)."""

    path = Path(file_path)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProfilingError(f"Could not parse {path.name} as JSON: {exc}") from exc

    if not isinstance(data, list) or not data:
        raise ProfilingError(
            f"{path.name} must contain a non-empty JSON array of objects "
            "(POC scope: flat array of objects, no nesting)."
        )
    for record in data:
        if not isinstance(record, dict):
            raise ProfilingError(f"Each element of the JSON array in {path.name} must be an object.")
    return data


def json_value_to_str(value: object, column_name: str, file_name: str) -> str:
    if isinstance(value, (dict, list)):
        raise ProfilingError(
            f"Column '{column_name}' in {file_name} contains nested JSON, which isn't "
            "supported in the POC (flat objects only — see Edge Cases: JSON File Scope)."
        )
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def profile_json_file(file_path: str | Path) -> tuple[FileMetadata, list[ColumnMetadata]]:
    """Profiles a flat JSON array of objects, returning file metadata and per-column metadata.

    Raises ProfilingError if the file cannot be read or doesn't match the POC's flat-array shape.
    """

    path = Path(file_path)
    if not path.exists():
        raise ProfilingError(f"File not found: {path}")

    records = load_json_records(path)
    columns = json_keys_union(records)

    columns_metadata = [
        profile_column(
            column,
            [json_value_to_str(record.get(column), column, path.name) for record in records],
        )
        for column in columns
    ]

    file_metadata = FileMetadata(
        file_name=path.name,
        file_extension=path.suffix,
        file_type=FileType.JSON,
        encoding="utf-8",
        delimiter=None,
        quote_char=None,
        escape_char=None,
        header_exists=True,
        column_count=len(columns_metadata),
        sample_record_count=len(records),
    )

    return file_metadata, columns_metadata


def infer_fixed_width_colspecs(lines: list[str]) -> list[list[int]]:
    """Infers [start, end) column boundaries from whitespace gaps common to every sample line.

    Best-effort heuristic (see Edge Cases: Fixed-Width Column Detection) — a
    character position is treated as a gap only if every line in the sample is
    blank (or shorter than the line) at that position. Contiguous non-gap
    positions become one column.
    """

    if not lines:
        return []

    max_len = max(len(line) for line in lines)
    is_gap = [
        all(pos >= len(line) or line[pos] == " " for line in lines) for pos in range(max_len)
    ]

    colspecs: list[list[int]] = []
    start: int | None = None
    for pos, gap in enumerate(is_gap + [True]):  # sentinel closes a trailing column
        if not gap and start is None:
            start = pos
        elif gap and start is not None:
            colspecs.append([start, pos])
            start = None
    return colspecs


def _profile_fixed_width_with_colspecs(
    path: Path, colspecs: list[list[int]], header_exists: bool, encoding: str, skip_lines: int = 0
) -> tuple[FileMetadata, list[ColumnMetadata]]:
    try:
        df = pd.read_fwf(
            path,
            colspecs=[tuple(c) for c in colspecs],
            dtype=str,
            encoding=encoding,
            header=0 if header_exists else None,
            keep_default_na=False,
            na_filter=False,
            skiprows=skip_lines,
        )
    except (pd.errors.ParserError, UnicodeDecodeError, OSError) as exc:
        raise ProfilingError(f"Could not parse {path.name} as a fixed-width file: {exc}") from exc

    if header_exists:
        df.columns = [str(c).strip() for c in df.columns]
    else:
        df.columns = [f"column_{i + 1}" for i in range(len(df.columns))]

    columns_metadata = [
        profile_column(str(column_name), df[column_name].tolist()) for column_name in df.columns
    ]

    file_metadata = FileMetadata(
        file_name=path.name,
        file_extension=path.suffix,
        file_type=FileType.FIXED_WIDTH,
        encoding=encoding,
        delimiter=None,
        quote_char=None,
        escape_char=None,
        header_exists=header_exists,
        column_count=len(columns_metadata),
        sample_record_count=len(df),
        colspecs=colspecs,
    )

    return file_metadata, columns_metadata


def profile_fixed_width_file(
    file_path: str | Path,
    header_exists: bool = True,
    skip_lines: int = 0,
    encoding_hint: str | None = None,
) -> tuple[FileMetadata, list[ColumnMetadata], list[list[int]]]:
    """Profiles a fixed-width text file, inferring column boundaries from whitespace gaps.

    header_exists can't be reliably auto-detected for fixed-width text (there's
    no delimiter signal for csv.Sniffer to use), so it's an explicit parameter
    rather than guessed — see Edge Cases: Fixed-Width Column Detection.

    skip_lines skips a leading preamble, counted in raw physical lines of the
    file (before blank-line filtering) — default 0 for SFVF's own callers, set
    by the PartnerFiles Schema Monitor's header-location detection (see
    core/preamble_detector.py) for partner files with a variable-length
    metadata block before the real header.

    Returns (file_metadata, columns_metadata, colspecs) — colspecs must be
    persisted on the saved profile so future validation runs use the same
    column boundaries rather than re-inferring them from a different file.
    """

    path = Path(file_path)
    if not path.exists():
        raise ProfilingError(f"File not found: {path}")

    encoding = detect_encoding(path, encoding_hint)
    try:
        with open(path, encoding=encoding) as f:
            raw_lines = [line.rstrip("\r\n") for line in f]
    except (OSError, UnicodeDecodeError) as exc:
        raise ProfilingError(f"Could not read {path.name}: {exc}") from exc

    raw_lines = raw_lines[skip_lines:]
    lines = [line for line in raw_lines if line.strip() != ""]
    if not lines:
        raise ProfilingError(f"{path.name} is empty.")

    colspecs = infer_fixed_width_colspecs(lines)
    if not colspecs:
        raise ProfilingError(f"Could not infer fixed-width column boundaries for {path.name}.")

    file_metadata, columns_metadata = _profile_fixed_width_with_colspecs(
        path, colspecs, header_exists, encoding, skip_lines
    )
    return file_metadata, columns_metadata, colspecs


def profile_fixed_width_file_from_colspecs(
    file_path: str | Path, colspecs: list[list[int]], header_exists: bool = True
) -> tuple[FileMetadata, list[ColumnMetadata]]:
    """Profiles a fixed-width file using explicitly supplied column boundaries.

    Used when a layout definition CSV supplies start/end positions instead of
    relying on auto-detection — e.g. to correct a false split (Edge Cases:
    Fixed-Width Column Detection). Column count/shape is derived fresh from
    these colspecs, not patched onto whatever auto-detection produced.
    """

    path = Path(file_path)
    if not path.exists():
        raise ProfilingError(f"File not found: {path}")

    encoding = detect_encoding(path)
    return _profile_fixed_width_with_colspecs(path, colspecs, header_exists, encoding)
