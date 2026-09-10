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

from pydantic import BaseModel, Field

from core.models import DataType


class PartnerFilesConfig(BaseModel):
    """Top-level settings loaded from config/partner_config.json."""

    partnerfiles_root: str
    bootstrap_lookback_months: int = 6
    default_file_format: str = "delimited"
    file_formats: dict[str, str] = Field(
        default_factory=dict,
        description="'{MARKET}/{ET}' -> file format key (e.g. 'delimited', 'fixed_width', 'sas7bdat').",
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
    """A single schema read, captured for one {market}/{et} at one YYMM."""

    market: str
    et: str
    captured_yymm: str
    source_file_name: str
    file_format: str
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
    """Structured previous-vs-current comparison for one {market}/{et}."""

    market: str
    et: str
    baseline_yymm: str
    current_yymm: str
    is_bootstrap_baseline: bool
    has_changes: bool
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
