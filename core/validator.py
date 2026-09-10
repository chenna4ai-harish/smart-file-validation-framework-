"""Row-level validation engine.

Loads a profile and an incoming file, checks schema compatibility, validates
every configured column against every configured rule, and produces summary
statistics plus per-cell error details. All rule failures on a cell are
collected (no short-circuit on first failure) — see Execution Behavior in
requirements.md.
"""

from __future__ import annotations

import re
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import pandas as pd

from core.models import (
    AllowedValuesRule,
    CharacterClassRule,
    ColumnValidationRules,
    ContainsRule,
    DataType,
    DateRule,
    FileType,
    LengthRule,
    PrefixRule,
    RegexRule,
    SuffixRule,
    UniqueConstraint,
    ValidationErrorDetail,
    ValidationProfile,
    ValidationResult,
    ValidationSummary,
)
from core.profiler import json_keys_union, json_value_to_str, load_json_records
from core.utils import is_float, is_int, parse_date


class SchemaMismatchError(Exception):
    """Raised when the file's columns don't match the profile's expected columns.

    The POC fails the entire file on schema mismatch rather than attempting a
    partial, ambiguous row-level validation (see Edge Cases in requirements.md).
    """


def check_schema(profile: ValidationProfile, file_columns: list[str]) -> None:
    expected = [c.metadata.column_name for c in profile.columns]
    missing = [c for c in expected if c not in file_columns]
    unexpected = [c for c in file_columns if c not in expected]
    if missing or unexpected:
        lines = [
            f"Schema mismatch: the profile '{profile.profile_name}' expects "
            f"{len(expected)} column(s), but the file has {len(file_columns)}."
        ]
        if missing:
            lines.append(f"Missing (in the profile but not the file): {', '.join(missing)}")
        if unexpected:
            lines.append(f"Unexpected (in the file but not the profile): {', '.join(unexpected)}")
        lines.append(
            "Column names must match exactly (order doesn't matter when the file has a header "
            "row). The whole file is rejected on any mismatch rather than validating a partial, "
            "possibly-misaligned subset of columns."
        )
        raise SchemaMismatchError(" ".join(lines))


def _validate_data_type(value: str, data_type: DataType) -> str | None:
    if data_type == DataType.INTEGER and not is_int(value):
        return f"Expected an integer, got '{value}'"
    if data_type == DataType.DECIMAL and not is_float(value):
        return f"Expected a decimal number, got '{value}'"
    if data_type == DataType.BOOLEAN and value.strip().lower() not in {"true", "false"}:
        return f"Expected true/false, got '{value}'"
    if data_type == DataType.DATE and parse_date(value) is None:
        return f"Expected a date, got '{value}'"
    return None


def _validate_length(value: str, rule: LengthRule) -> str | None:
    length = len(value)
    if rule.exact_length is not None and length != rule.exact_length:
        return f"Expected length {rule.exact_length}, got {length}"
    if rule.min_length is not None and length < rule.min_length:
        return f"Expected minimum length {rule.min_length}, got {length}"
    if rule.max_length is not None and length > rule.max_length:
        return f"Expected maximum length {rule.max_length}, got {length}"
    return None


def _validate_date(value: str, rule: DateRule) -> str | None:
    parsed = parse_date(value, rule.formats or None)
    if parsed is None:
        expected = ", ".join(rule.formats) if rule.formats else "a supported date format"
        return f"Invalid date '{value}', expected {expected}"
    parsed_dt, _ = parsed
    today = datetime.now()
    if not rule.future_date_allowed and parsed_dt > today:
        return f"Future dates are not allowed: '{value}'"
    if not rule.past_date_allowed and parsed_dt < today:
        return f"Past dates are not allowed: '{value}'"
    if rule.min_date and parsed_dt < datetime.strptime(rule.min_date, "%Y-%m-%d"):
        return f"Date '{value}' is before minimum allowed date {rule.min_date}"
    if rule.max_date and parsed_dt > datetime.strptime(rule.max_date, "%Y-%m-%d"):
        return f"Date '{value}' is after maximum allowed date {rule.max_date}"
    return None


def _validate_prefix(value: str, rule: PrefixRule) -> str | None:
    if not any(value.startswith(p) for p in rule.values):
        return f"Expected value to start with one of {rule.values}, got '{value}'"
    return None


def _validate_suffix(value: str, rule: SuffixRule) -> str | None:
    if not any(value.endswith(s) for s in rule.values):
        return f"Expected value to end with one of {rule.values}, got '{value}'"
    return None


def _validate_contains(value: str, rule: ContainsRule) -> str | None:
    if not any(token in value for token in rule.values):
        return f"Expected value to contain one of {rule.values}, got '{value}'"
    return None


def _validate_character_class(value: str, rule: CharacterClassRule) -> str | None:
    if rule.alphabet_only and not value.isalpha():
        return f"Expected alphabet characters only, got '{value}'"
    if rule.numbers_only and not value.isdigit():
        return f"Expected numeric characters only, got '{value}'"
    if rule.alphanumeric and not value.isalnum():
        return f"Expected alphanumeric characters only, got '{value}'"
    if not rule.allow_special_characters and not value.isalnum():
        return f"Special characters are not allowed, got '{value}'"
    return None


def _validate_regex(value: str, rule: RegexRule) -> str | None:
    if re.fullmatch(rule.pattern, value) is None:
        return f"Value '{value}' does not match pattern {rule.pattern}"
    return None


def _validate_allowed_values(value: str, rule: AllowedValuesRule) -> str | None:
    if rule.case_sensitive:
        is_allowed = value in rule.values
    else:
        is_allowed = value.lower() in {v.lower() for v in rule.values}
    if not is_allowed:
        return f"Value '{value}' is not one of the allowed values {rule.values}"
    return None


def validate_cell(value: str, rules: ColumnValidationRules) -> list[tuple[str, str]]:
    """Evaluates every configured rule for one cell. Returns (validation_type, message) for each failure."""

    if value == "":
        return [("Mandatory", "Value is required")] if rules.mandatory else []

    errors: list[tuple[str, str]] = []
    # When a Date rule is also configured, it's a more specific check than the
    # generic Datatype check (it validates against the column's actual allowed
    # formats, not just "any known format") — skip Datatype to avoid reporting
    # the same bad value as two separate failures.
    redundant_with_date_rule = rules.data_type == DataType.DATE and rules.date is not None
    checks: list[tuple[str, str | None]] = [
        (
            "Datatype",
            None if redundant_with_date_rule else rules.data_type and _validate_data_type(value, rules.data_type),
        ),
        ("Length", rules.length and _validate_length(value, rules.length)),
        ("Date", rules.date and _validate_date(value, rules.date)),
        ("Prefix", rules.prefix and _validate_prefix(value, rules.prefix)),
        ("Suffix", rules.suffix and _validate_suffix(value, rules.suffix)),
        ("Contains", rules.contains and _validate_contains(value, rules.contains)),
        (
            "Character",
            rules.character_class and _validate_character_class(value, rules.character_class),
        ),
        ("Regex", rules.regex and _validate_regex(value, rules.regex)),
        (
            "AllowedValues",
            rules.allowed_values and _validate_allowed_values(value, rules.allowed_values),
        ),
    ]
    for validation_type, message in checks:
        if message:
            errors.append((validation_type, message))
    return errors


def _check_unique_constraints(
    df: pd.DataFrame, unique_constraints: list[UniqueConstraint]
) -> list[ValidationErrorDetail]:
    errors: list[ValidationErrorDetail] = []
    for constraint in unique_constraints:
        columns = constraint.columns
        seen: dict[tuple[str, ...], list[int]] = defaultdict(list)
        for row_index, row in df.iterrows():
            key = tuple(str(row[c]) for c in columns)
            seen[key].append(int(row_index))
        for key, row_indices in seen.items():
            if len(row_indices) > 1:
                duplicate_rows = [i + 1 for i in row_indices]
                for row_index in row_indices:
                    errors.append(
                        ValidationErrorDetail(
                            row=row_index + 1,
                            column=", ".join(columns),
                            value=", ".join(key),
                            validation="Unique",
                            message=f"Duplicate value across rows {duplicate_rows}",
                        )
                    )
    return errors


def _load_delimited_dataframe(profile: ValidationProfile, file_path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(
        file_path,
        sep=profile.delimiter or ",",
        dtype=str,
        keep_default_na=False,
        na_filter=False,
        header=0 if profile.header_exists else None,
    )

    if not profile.header_exists:
        if len(df.columns) != len(profile.columns):
            raise SchemaMismatchError(
                f"Schema mismatch - expected {len(profile.columns)} columns, got {len(df.columns)}"
            )
        df.columns = [c.metadata.column_name for c in profile.columns]

    check_schema(profile, list(df.columns))
    return df


def _load_fixed_width_dataframe(profile: ValidationProfile, file_path: str | Path) -> pd.DataFrame:
    if not profile.colspecs:
        raise SchemaMismatchError(
            f"Profile '{profile.profile_name}' has no column positions (colspecs) recorded "
            "for this fixed-width file type."
        )

    df = pd.read_fwf(
        file_path,
        colspecs=[tuple(c) for c in profile.colspecs],
        dtype=str,
        header=0 if profile.header_exists else None,
        keep_default_na=False,
        na_filter=False,
    )

    if profile.header_exists:
        df.columns = [str(c).strip() for c in df.columns]
    else:
        if len(df.columns) != len(profile.columns):
            raise SchemaMismatchError(
                f"Schema mismatch - expected {len(profile.columns)} columns, got {len(df.columns)}"
            )
        df.columns = [c.metadata.column_name for c in profile.columns]

    check_schema(profile, list(df.columns))
    return df


def _load_json_dataframe(profile: ValidationProfile, file_path: str | Path) -> pd.DataFrame:
    records = load_json_records(file_path)
    check_schema(profile, json_keys_union(records))

    expected_columns = [c.metadata.column_name for c in profile.columns]
    file_name = Path(file_path).name
    rows = [
        {
            column: json_value_to_str(record.get(column), column, file_name)
            for column in expected_columns
        }
        for record in records
    ]
    return pd.DataFrame(rows, columns=expected_columns)


def load_file_for_profile(profile: ValidationProfile, file_path: str | Path) -> pd.DataFrame:
    """Reads a file as strings and aligns its columns to the profile.

    Dispatches on profile.file_type — delimited files (CSV/pipe/tab/generic
    delimited) via pandas' CSV reader, FIXED_WIDTH via the profile's saved
    colspecs, JSON via a flat array-of-objects loader. Raises
    SchemaMismatchError if the file's columns don't match the profile. Shared
    by validate_file and the report writer so the file is only read once per
    validation run.
    """

    if profile.file_type == FileType.JSON:
        return _load_json_dataframe(profile, file_path)
    if profile.file_type == FileType.FIXED_WIDTH:
        return _load_fixed_width_dataframe(profile, file_path)
    return _load_delimited_dataframe(profile, file_path)


def validate_dataframe(
    profile: ValidationProfile, df: pd.DataFrame, file_name: str
) -> ValidationResult:
    """Validates an already-loaded, schema-aligned dataframe against a profile."""

    start_time = time.perf_counter()
    rules_by_column = {c.metadata.column_name: c.rules for c in profile.columns}
    errors: list[ValidationErrorDetail] = []
    failed_row_indices: set[int] = set()

    for row_index, row in df.iterrows():
        for column_name, rules in rules_by_column.items():
            value = str(row[column_name])
            for validation_type, message in validate_cell(value, rules):
                failed_row_indices.add(int(row_index))
                errors.append(
                    ValidationErrorDetail(
                        row=int(row_index) + 1,
                        column=column_name,
                        value=value,
                        validation=validation_type,
                        message=message,
                    )
                )

    unique_errors = _check_unique_constraints(df, profile.unique_constraints)
    errors.extend(unique_errors)
    failed_row_indices.update(error.row - 1 for error in unique_errors)

    total_records = len(df)
    failed_records = len(failed_row_indices)
    passed_records = total_records - failed_records
    execution_time = time.perf_counter() - start_time

    summary = ValidationSummary(
        profile_name=profile.profile_name,
        file_name=file_name,
        total_records=total_records,
        passed_records=passed_records,
        failed_records=failed_records,
        success_percentage=round(passed_records / total_records * 100, 2) if total_records else 0.0,
        execution_time_seconds=round(execution_time, 4),
        error_distribution=dict(Counter(e.validation for e in errors)),
        error_distribution_by_column=dict(Counter(e.column for e in errors)),
    )

    return ValidationResult(
        summary=summary,
        errors=errors,
        failed_row_indices=sorted(failed_row_indices),
    )


def validate_file(profile: ValidationProfile, file_path: str | Path) -> ValidationResult:
    """Loads a file, aligns it to the profile, and validates it.

    Raises SchemaMismatchError if the file's columns don't match the profile.
    """

    path = Path(file_path)
    df = load_file_for_profile(profile, path)
    return validate_dataframe(profile, df, path.name)
