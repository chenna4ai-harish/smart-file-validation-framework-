"""Pydantic models for file metadata, column metadata, validation rules, and JSON profiles.

These models are pure data structures with no I/O or validation logic — see
profiler.py for detection, validator.py for rule evaluation, and
profile_manager.py / json_generator.py for persistence.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class FileType(str, Enum):
    CSV = "CSV"
    DELIMITED = "DELIMITED"
    PIPE_DELIMITED = "PIPE_DELIMITED"
    TAB_DELIMITED = "TAB_DELIMITED"
    FIXED_WIDTH = "FIXED_WIDTH"
    JSON = "JSON"


class DataType(str, Enum):
    STRING = "STRING"
    INTEGER = "INTEGER"
    DECIMAL = "DECIMAL"
    BOOLEAN = "BOOLEAN"
    DATE = "DATE"


class FileMetadata(BaseModel):
    """Detected metadata about a sample/incoming file."""

    file_name: str
    file_extension: str
    file_type: FileType
    encoding: str
    delimiter: str | None = None
    quote_char: str | None = None
    escape_char: str | None = None
    header_exists: bool = True
    column_count: int
    sample_record_count: int
    colspecs: list[list[int]] | None = Field(
        default=None, description="[start, end) character positions per column — FIXED_WIDTH only."
    )


class ColumnMetadata(BaseModel):
    """Detected metadata about a single column from a sample file."""

    column_name: str
    data_type: DataType
    max_length: int | None = None
    min_length: int | None = None
    avg_length: float | None = None
    nullable: bool = True
    sample_values: list[str] = Field(default_factory=list)
    has_leading_zero: bool = False
    is_numeric: bool = False
    possible_date_format: str | None = None


class LengthRule(BaseModel):
    exact_length: int | None = None
    min_length: int | None = None
    max_length: int | None = None


class DateRule(BaseModel):
    formats: list[str] = Field(default_factory=list)
    future_date_allowed: bool = True
    past_date_allowed: bool = True
    min_date: str | None = None
    max_date: str | None = None


class PrefixRule(BaseModel):
    values: list[str]


class SuffixRule(BaseModel):
    values: list[str]


class ContainsRule(BaseModel):
    values: list[str]


class CharacterClassRule(BaseModel):
    alphabet_only: bool = False
    numbers_only: bool = False
    alphanumeric: bool = False
    allow_special_characters: bool = True


class RegexRule(BaseModel):
    pattern: str


class AllowedValuesRule(BaseModel):
    values: list[str]
    case_sensitive: bool = True


class ColumnValidationRules(BaseModel):
    """All optional, independent validation rules configurable for one column."""

    mandatory: bool = False
    data_type: DataType | None = None
    length: LengthRule | None = None
    date: DateRule | None = None
    prefix: PrefixRule | None = None
    suffix: SuffixRule | None = None
    contains: ContainsRule | None = None
    character_class: CharacterClassRule | None = None
    regex: RegexRule | None = None
    allowed_values: AllowedValuesRule | None = None


class ColumnProfile(BaseModel):
    """A single column's detected metadata plus its configured validation rules."""

    metadata: ColumnMetadata
    rules: ColumnValidationRules = Field(default_factory=ColumnValidationRules)


class UniqueConstraint(BaseModel):
    """A single column or composite key that must be unique across rows."""

    columns: list[str]


class ValidationProfile(BaseModel):
    """A complete, reusable, JSON-serializable validation profile."""

    profile_name: str
    version: str = "1.0"
    description: str = ""
    file_type: FileType
    delimiter: str | None = None
    header_exists: bool = True
    colspecs: list[list[int]] | None = Field(
        default=None, description="[start, end) character positions per column — FIXED_WIDTH only."
    )
    columns: list[ColumnProfile]
    unique_constraints: list[UniqueConstraint] = Field(default_factory=list)
    created_date: datetime = Field(default_factory=datetime.now)


class ValidationErrorDetail(BaseModel):
    """A single rule failure on a single cell."""

    row: int
    column: str
    value: str
    validation: str
    message: str


class ValidationSummary(BaseModel):
    """Aggregate statistics for one validation run."""

    profile_name: str
    file_name: str
    total_records: int
    passed_records: int
    failed_records: int
    success_percentage: float
    execution_time_seconds: float
    error_distribution: dict[str, int] = Field(default_factory=dict)
    error_distribution_by_column: dict[str, int] = Field(default_factory=dict)


class ValidationResult(BaseModel):
    """Full output of a validation run: summary plus every error detail."""

    summary: ValidationSummary
    errors: list[ValidationErrorDetail] = Field(default_factory=list)
    failed_row_indices: list[int] = Field(default_factory=list)
