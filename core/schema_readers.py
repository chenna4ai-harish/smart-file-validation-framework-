"""Pluggable schema-reader dispatch for the PartnerFiles Schema Monitor.

Every format-specific reader implements the SchemaReader interface below.
Callers (read_partner_schema, and everything upstream of it — schema_diff.py,
partner_monitor.py) only ever see that interface; they never branch on file
format themselves. Adding a format later (e.g. real SAS support) means
writing one new SchemaReader subclass and registering it in _READERS — no
other file changes.

Dispatch is keyed on an explicit file_format string (from
partner_config.resolve_file_format), never on file extension — the spec's own
filename pattern examples (YYMM.M*, YYMM.T*) are partner-assigned feed-type
codes, not real filesystem extensions, so extension-sniffing would be actively
misleading here.

Mirrors validator.load_file_for_profile's three-way dispatch (core/validator.py)
as the precedent: delimited/fixed-width readers reuse core/profiler.py directly;
the SAS reader is stubbed behind the same interface so a future pyreadstat
implementation only needs to fill in SasSchemaReader.read — nothing else in
this file, schema_diff.py, schema_baseline_manager.py, or partner_monitor.py
needs to change.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from core.partner_models import (
    HeaderDetectionOutcome,
    HeaderDetectionResult,
    HeaderOverride,
    PartnerColumnSchema,
    PartnerSchemaSnapshot,
)
from core.preamble_detector import detect_header
from core.profiler import ProfilingError, profile_fixed_width_file, profile_file


class SchemaReadError(Exception):
    """Raised when a partner file's schema can't be read (unknown format, unreadable file)."""


class HeaderNotFoundError(Exception):
    """A baseline signature exists but no line in the scan window matches it with
    acceptable confidence (HeaderDetectionOutcome.SCHEMA_MISMATCH) — either the
    columns genuinely changed, or the file is unreadable. Hard stop, never
    guessed past. Carries the detection result for reporting."""

    def __init__(self, result: HeaderDetectionResult):
        super().__init__(result.message)
        self.result = result


class LowConfidenceHeaderError(Exception):
    """Cold start only: the structural fallback heuristic couldn't confidently
    pick one header line (HeaderDetectionOutcome.LOW_CONFIDENCE_STOP). Nothing
    is persisted. Carries the detection result (including candidate lines) so
    a report can be written for one human confirmation."""

    def __init__(self, result: HeaderDetectionResult):
        super().__init__(result.message)
        self.result = result


class SchemaReader(ABC):
    """Interface every format-specific schema reader implements.

    A concrete reader's only job is: given a file (and where its header
    actually is, and what encoding to use), return its columns in file order.
    Everything else (header location, snapshot assembly, error wrapping,
    market/partner/et tagging) is handled once in read_partner_schema, not
    duplicated per reader.
    """

    @abstractmethod
    def read(
        self, file_path: Path, skip_rows: int = 0, encoding_hint: str | None = None
    ) -> list[PartnerColumnSchema]:
        """Returns this file's columns, in file order, or raises ProfilingError.

        skip_rows is a physical-line offset to the header (0 when the header
        is on line 1, as determined by core/preamble_detector.py) — never a
        hardcoded constant.
        """


def _columns_from_metadata(columns_metadata) -> list[PartnerColumnSchema]:
    return [
        PartnerColumnSchema(name=c.column_name, order=i, data_type=c.data_type)
        for i, c in enumerate(columns_metadata)
    ]


class DelimitedSchemaReader(SchemaReader):
    """CSV / pipe / tab / other delimited text — reuses core/profiler.py's profile_file."""

    def read(
        self, file_path: Path, skip_rows: int = 0, encoding_hint: str | None = None
    ) -> list[PartnerColumnSchema]:
        _file_metadata, columns_metadata = profile_file(
            file_path, skip_rows=skip_rows, encoding_hint=encoding_hint
        )
        return _columns_from_metadata(columns_metadata)


class FixedWidthSchemaReader(SchemaReader):
    """Fixed-width text — reuses core/profiler.py's profile_fixed_width_file."""

    def read(
        self, file_path: Path, skip_rows: int = 0, encoding_hint: str | None = None
    ) -> list[PartnerColumnSchema]:
        _file_metadata, columns_metadata, _colspecs = profile_fixed_width_file(
            file_path, skip_lines=skip_rows, encoding_hint=encoding_hint
        )
        return _columns_from_metadata(columns_metadata)


class SasSchemaReader(SchemaReader):
    """Stub for .sas7bdat binary datasets — schema is binary metadata, not line-readable.

    Not implemented: needs pyreadstat and a real sample file to validate
    against (see Requirement 1's OPEN item in partnerfiles_schema_monitor_spec.md).
    Filling this in later is the only change required to add SAS support —
    register the implementation in _READERS['sas7bdat'].
    """

    def read(
        self, file_path: Path, skip_rows: int = 0, encoding_hint: str | None = None
    ) -> list[PartnerColumnSchema]:
        raise NotImplementedError(
            "SAS (.sas7bdat) schema reading needs pyreadstat and a real sample file to "
            "validate against — see Requirement 1's OPEN item in "
            "partnerfiles_schema_monitor_spec.md. Implement SasSchemaReader.read; nothing "
            "else in schema_diff.py, schema_baseline_manager.py, or partner_monitor.py "
            "needs to change."
        )


_READERS: dict[str, SchemaReader] = {
    "delimited": DelimitedSchemaReader(),
    "fixed_width": FixedWidthSchemaReader(),
    "sas7bdat": SasSchemaReader(),
}


def read_partner_schema(
    file_path: Path,
    market: str,
    partner_code: str,
    et: str,
    captured_yymm: str,
    file_format: str,
    encoding_hint: str | None = None,
    baseline_tokens: list[str] | None = None,
    baseline_header_line_index: int | None = None,
    header_override: HeaderOverride | None = None,
) -> tuple[PartnerSchemaSnapshot, HeaderDetectionResult]:
    """Locates the header (core/preamble_detector.py), reads the schema from
    there, and assembles a snapshot. Returns (snapshot, detection) — the
    detection result is not persisted on the snapshot itself (it describes
    this run's relationship to whatever baseline was passed in, which would
    be meaningless once this snapshot becomes tomorrow's baseline); callers
    that need the outcome/drift message use it directly.

    Raises HeaderNotFoundError (SCHEMA_MISMATCH) or LowConfidenceHeaderError
    (LOW_CONFIDENCE_STOP) rather than silently guessing a header location.
    """
    reader = _READERS.get(file_format)
    if reader is None:
        raise SchemaReadError(
            f"No schema reader registered for file_format={file_format!r} "
            f"(known formats: {sorted(_READERS)})"
        )

    if file_format not in ("delimited", "fixed_width"):
        # Binary/other formats (e.g. sas7bdat) aren't line-based — header-
        # location detection doesn't apply; let the reader itself succeed or
        # raise (SasSchemaReader.read raises NotImplementedError untouched).
        try:
            columns = reader.read(file_path)
        except ProfilingError as exc:
            raise SchemaReadError(f"Could not read schema from {file_path.name}: {exc}") from exc
        snapshot = PartnerSchemaSnapshot(
            market=market,
            partner_code=partner_code,
            et=et,
            captured_yymm=captured_yymm,
            source_file_name=file_path.name,
            file_format=file_format,
            columns=columns,
        )
        detection = HeaderDetectionResult(
            encoding="n/a",
            file_format=file_format,
            outcome=HeaderDetectionOutcome.OK,
            message="Format is not line-based; header-location detection does not apply.",
        )
        return snapshot, detection

    try:
        detection = detect_header(
            file_path,
            file_format,
            encoding_hint=encoding_hint,
            baseline_tokens=baseline_tokens,
            baseline_header_line_index=baseline_header_line_index,
            header_override=header_override,
        )
    except ProfilingError as exc:
        raise SchemaReadError(f"Could not read {file_path.name}: {exc}") from exc

    if detection.outcome == HeaderDetectionOutcome.LOW_CONFIDENCE_STOP:
        raise LowConfidenceHeaderError(detection)
    if detection.outcome == HeaderDetectionOutcome.SCHEMA_MISMATCH:
        raise HeaderNotFoundError(detection)

    try:
        columns = reader.read(
            file_path, skip_rows=detection.header_line_index or 0, encoding_hint=detection.encoding
        )
    except ProfilingError as exc:
        raise SchemaReadError(f"Could not read schema from {file_path.name}: {exc}") from exc

    snapshot = PartnerSchemaSnapshot(
        market=market,
        partner_code=partner_code,
        et=et,
        captured_yymm=captured_yymm,
        source_file_name=file_path.name,
        file_format=file_format,
        encoding=detection.encoding,
        delimiter=detection.delimiter,
        preamble_line_count=detection.preamble_line_count or 0,
        columns=columns,
    )
    return snapshot, detection
