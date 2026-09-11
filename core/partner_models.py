"""Pydantic models for the PartnerFiles Schema Monitor.

Pure data structures with no I/O or comparison logic — see partner_config.py
for config loading, partner_paths.py for path/month resolution,
schema_readers.py for schema detection, schema_diff.py for comparison, and
partner_monitor.py for orchestration.

Kept separate from core/models.py: that file is scoped to the SFVF validation-
profile domain (see its own module docstring); this is a different domain
(partner schema drift monitoring) that happens to reuse its DataType enum.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

from core.models import DataType

# Composite config key used by file_formats/encoding_hints/header_overrides.
SOURCE_KEY = "'{MARKET}/{PARTNER_CODE}/{ET}'"


class HeaderOverride(BaseModel):
    """Explicit per-source override, checked before core/preamble_detector.py runs at all.

    header_tokens (a literal expected header signature) wins if both are set —
    it's stronger evidence than a raw line number, which drifts by
    construction (that's the whole reason detection exists).
    """

    header_line_index: int | None = None
    header_tokens: list[str] | None = None


class HeaderDetectionOutcome(str, Enum):
    OK = "OK"
    PREAMBLE_DRIFT = "PREAMBLE_DRIFT"
    SCHEMA_MISMATCH = "SCHEMA_MISMATCH"
    LOW_CONFIDENCE_STOP = "LOW_CONFIDENCE_STOP"


class HeaderDetectionResult(BaseModel):
    """Everything core/preamble_detector.py's detect_header() determined about one file.

    header_line_index/preamble_line_count are an OBSERVATION, not the thing
    being matched against — the header_tokens signature is what gets
    persisted as the next baseline (via the normal schema_baseline_manager
    path, no parallel save mechanism).
    """

    encoding: str
    file_format: str
    delimiter: str | None = None
    header_line_index: int | None = None
    preamble_line_count: int | None = None
    header_tokens: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    candidate_lines: list[str] = Field(default_factory=list)
    outcome: HeaderDetectionOutcome
    message: str


class PartnerFilesConfig(BaseModel):
    """Top-level settings loaded from config/partner_config.json."""

    partnerfiles_root: str
    bootstrap_lookback_months: int = 6
    default_file_format: str = "delimited"
    file_formats: dict[str, str] = Field(
        default_factory=dict,
        description=f"{SOURCE_KEY} -> file format key (e.g. 'delimited', 'fixed_width', 'sas7bdat').",
    )
    encoding_hints: dict[str, str] = Field(
        default_factory=dict,
        description=(
            f"{SOURCE_KEY} -> preferred encoding. A hint, not a fact — validated (must "
            "actually decode the sample cleanly) rather than trusted blindly, since "
            "encoding can drift for a source between months."
        ),
    )
    header_overrides: dict[str, HeaderOverride] = Field(
        default_factory=dict,
        description=f"{SOURCE_KEY} -> explicit header location, skips detection entirely.",
    )


class PartnerColumnSchema(BaseModel):
    """One column's structural shape for drift comparison — name/order/type only.

    Deliberately not ColumnMetadata: baselines are long-lived, diffed, and
    persisted to disk, so profiling noise (sample_values, avg_length, etc.)
    would leak partner data into a config artifact and cause diff noise
    unrelated to real schema changes.
    """

    name: str
    order: int
    data_type: DataType


class PartnerSchemaSnapshot(BaseModel):
    """A single schema read, captured for one {market}/{partner_code}/{et} at one YYMM."""

    market: str
    partner_code: str
    et: str
    captured_yymm: str
    source_file_name: str
    file_format: str
    encoding: str = "utf-8"
    delimiter: str | None = None
    preamble_line_count: int = Field(
        default=0,
        description=(
            "Informational observation from the run that captured this snapshot — "
            "never treated as authoritative on the next run, which re-locates the "
            "header via its token signature (this snapshot's columns) instead."
        ),
    )
    captured_at: datetime = Field(default_factory=datetime.now)
    columns: list[PartnerColumnSchema]


class ColumnAdded(BaseModel):
    name: str
    order: int
    data_type: DataType


class ColumnRemoved(BaseModel):
    name: str
    order: int
    data_type: DataType


class ColumnRenameCandidate(BaseModel):
    """Same position + same type, different name — a candidate, never asserted."""

    previous_name: str
    current_name: str
    order: int
    data_type: DataType


class ColumnReordered(BaseModel):
    name: str
    previous_order: int
    current_order: int


class ColumnTypeChanged(BaseModel):
    name: str
    previous_type: DataType
    current_type: DataType


class PartnerSchemaDiff(BaseModel):
    """Structured previous-vs-current comparison for one {market}/{partner_code}/{et}."""

    market: str
    partner_code: str
    et: str
    baseline_yymm: str
    current_yymm: str
    is_bootstrap_baseline: bool
    has_changes: bool
    preamble_drift_note: str | None = Field(
        default=None,
        description=(
            "Set when the header physically moved between baseline and current reads "
            "but the same header token signature was still found (PREAMBLE_DRIFT). "
            "Never implies has_changes — a moved preamble is not a schema change."
        ),
    )
    added: list[ColumnAdded] = Field(default_factory=list)
    removed: list[ColumnRemoved] = Field(default_factory=list)
    rename_candidates: list[ColumnRenameCandidate] = Field(default_factory=list)
    reordered: list[ColumnReordered] = Field(default_factory=list)
    type_changed: list[ColumnTypeChanged] = Field(default_factory=list)


class SchemaCheckResult(BaseModel):
    """Full output of one schema-monitor run for one {market}/{et}."""

    snapshot: PartnerSchemaSnapshot
    baseline: PartnerSchemaSnapshot | None
    diff: PartnerSchemaDiff | None
    baseline_status: str = Field(
        description="'existing_config' | 'bootstrapped' | 'unavailable'"
    )
    ignored_current_files: list[str] = Field(
        default_factory=list,
        description=(
            "Other files that also matched the pattern for the target month but were "
            "not read (first-sorted-match-wins, v1 simplification)."
        ),
    )
    ignored_baseline_files: list[str] = Field(
        default_factory=list,
        description="Same, for whichever prior month's file was used to bootstrap the baseline.",
    )
