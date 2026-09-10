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

from core.partner_models import PartnerColumnSchema, PartnerSchemaSnapshot
from core.profiler import ProfilingError, profile_fixed_width_file, profile_file


class SchemaReadError(Exception):
    """Raised when a partner file's schema can't be read (unknown format, unreadable file)."""


class SchemaReader(ABC):
    """Interface every format-specific schema reader implements.

    A concrete reader's only job is: given a file, return its columns in
    file order. Everything else (snapshot assembly, error wrapping, market/et
    tagging) is handled once in read_partner_schema, not duplicated per reader.
    """

    @abstractmethod
    def read(self, file_path: Path) -> list[PartnerColumnSchema]:
        """Returns this file's columns, in file order, or raises ProfilingError."""


def _columns_from_metadata(columns_metadata) -> list[PartnerColumnSchema]:
    return [
        PartnerColumnSchema(name=c.column_name, order=i, data_type=c.data_type)
        for i, c in enumerate(columns_metadata)
    ]


class DelimitedSchemaReader(SchemaReader):
    """CSV / pipe / tab / other delimited text — reuses core/profiler.py's profile_file."""

    def read(self, file_path: Path) -> list[PartnerColumnSchema]:
        _file_metadata, columns_metadata = profile_file(file_path)
        return _columns_from_metadata(columns_metadata)


class FixedWidthSchemaReader(SchemaReader):
    """Fixed-width text — reuses core/profiler.py's profile_fixed_width_file."""

    def read(self, file_path: Path) -> list[PartnerColumnSchema]:
        _file_metadata, columns_metadata, _colspecs = profile_fixed_width_file(file_path)
        return _columns_from_metadata(columns_metadata)


class SasSchemaReader(SchemaReader):
    """Stub for .sas7bdat binary datasets — schema is binary metadata, not line-readable.

    Not implemented: needs pyreadstat and a real sample file to validate
    against (see Requirement 1's OPEN item in partnerfiles_schema_monitor_spec.md).
    Filling this in later is the only change required to add SAS support —
    register the implementation in _READERS['sas7bdat'].
    """

    def read(self, file_path: Path) -> list[PartnerColumnSchema]:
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
    et: str,
    captured_yymm: str,
    file_format: str,
) -> PartnerSchemaSnapshot:
    reader = _READERS.get(file_format)
    if reader is None:
        raise SchemaReadError(
            f"No schema reader registered for file_format={file_format!r} "
            f"(known formats: {sorted(_READERS)})"
        )
    try:
        columns = reader.read(file_path)
    except ProfilingError as exc:
        raise SchemaReadError(f"Could not read schema from {file_path.name}: {exc}") from exc

    return PartnerSchemaSnapshot(
        market=market,
        et=et,
        captured_yymm=captured_yymm,
        source_file_name=file_path.name,
        file_format=file_format,
        columns=columns,
    )
