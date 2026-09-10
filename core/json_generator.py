"""Assembles a ValidationProfile from profiler output and user-selected rules.

This is the "Generate JSON" step from the Profile Creator workflow — turning
detected metadata plus chosen validation rules into the single object that
profile_manager.py persists.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from core.models import (
    AllowedValuesRule,
    CharacterClassRule,
    ColumnMetadata,
    ColumnProfile,
    ColumnValidationRules,
    ContainsRule,
    DataType,
    DateRule,
    FileMetadata,
    LengthRule,
    PrefixRule,
    RegexRule,
    SuffixRule,
    UniqueConstraint,
    ValidationProfile,
)


def build_profile(
    profile_name: str,
    file_metadata: FileMetadata,
    columns_metadata: list[ColumnMetadata],
    column_rules: dict[str, ColumnValidationRules] | None = None,
    unique_constraints: list[UniqueConstraint] | None = None,
    version: str = "1.0",
    description: str = "",
) -> ValidationProfile:
    """Builds a ValidationProfile from detected metadata and per-column rules.

    column_rules maps column name -> ColumnValidationRules. Columns without an
    entry get the default (no rules configured, not mandatory).
    """

    column_rules = column_rules or {}
    columns = [
        ColumnProfile(
            metadata=column_metadata,
            rules=column_rules.get(column_metadata.column_name, ColumnValidationRules()),
        )
        for column_metadata in columns_metadata
    ]

    return ValidationProfile(
        profile_name=profile_name,
        version=version,
        description=description,
        file_type=file_metadata.file_type,
        delimiter=file_metadata.delimiter,
        header_exists=file_metadata.header_exists,
        colspecs=file_metadata.colspecs,
        columns=columns,
        unique_constraints=unique_constraints or [],
    )


# --- Rule editor table (Screen 1: Gradio renders/edits this; these functions
# convert between it and ColumnValidationRules so app.py contains no parsing
# logic of its own). ---

RULE_TABLE_COLUMNS = [
    "Column Name",
    "Mandatory",
    "Data Type",
    "Exact Length",
    "Min Length",
    "Max Length",
    "Date Formats",
    "Future Date Allowed",
    "Past Date Allowed",
    "Min Date",
    "Max Date",
    "Prefix Values",
    "Suffix Values",
    "Contains Values",
    "Alphabet Only",
    "Numbers Only",
    "Alphanumeric",
    "Allow Special Characters",
    "Regex Pattern",
    "Allowed Values",
    "Case Sensitive",
]


def build_rule_table(columns_metadata: list[ColumnMetadata]) -> pd.DataFrame:
    """Builds the editable rule-configuration table, pre-filled with sensible defaults."""

    rows = [
        {
            "Column Name": c.column_name,
            "Mandatory": not c.nullable,
            "Data Type": c.data_type.value,
            "Exact Length": "",
            "Min Length": "",
            "Max Length": "",
            "Date Formats": c.possible_date_format or "",
            "Future Date Allowed": True,
            "Past Date Allowed": True,
            "Min Date": "",
            "Max Date": "",
            "Prefix Values": "",
            "Suffix Values": "",
            "Contains Values": "",
            "Alphabet Only": False,
            "Numbers Only": False,
            "Alphanumeric": False,
            "Allow Special Characters": True,
            "Regex Pattern": "",
            "Allowed Values": "",
            "Case Sensitive": True,
        }
        for c in columns_metadata
    ]
    return pd.DataFrame(rows, columns=RULE_TABLE_COLUMNS)


def _split_csv(value: object) -> list[str]:
    text = "" if value is None else str(value).strip()
    if text == "" or text.lower() == "nan":
        return []
    return [v.strip() for v in text.split(",") if v.strip()]


def _to_int(value: object) -> int | None:
    text = "" if value is None else str(value).strip()
    if text == "" or text.lower() == "nan":
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _to_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "yes", "1"}


def _to_optional_str(value: object) -> str | None:
    text = "" if value is None else str(value).strip()
    return text if text and text.lower() != "nan" else None


def parse_rule_table(df: pd.DataFrame) -> dict[str, ColumnValidationRules]:
    """Converts the edited rule table back into ColumnValidationRules per column."""

    column_rules: dict[str, ColumnValidationRules] = {}

    for _, row in df.iterrows():
        column_name = str(row["Column Name"]).strip()
        if not column_name:
            continue

        exact_length = _to_int(row["Exact Length"])
        min_length = _to_int(row["Min Length"])
        max_length = _to_int(row["Max Length"])
        length = None
        if exact_length is not None or min_length is not None or max_length is not None:
            length = LengthRule(exact_length=exact_length, min_length=min_length, max_length=max_length)

        data_type_text = _to_optional_str(row["Data Type"])
        data_type = (
            DataType(data_type_text)
            if data_type_text in {dt.value for dt in DataType}
            else None
        )

        date_formats = _split_csv(row["Date Formats"])
        min_date = _to_optional_str(row["Min Date"])
        max_date = _to_optional_str(row["Max Date"])
        future_date_allowed = _to_bool(row["Future Date Allowed"])
        past_date_allowed = _to_bool(row["Past Date Allowed"])
        date_rule = None
        if data_type == DataType.DATE or date_formats or min_date or max_date:
            date_rule = DateRule(
                formats=date_formats,
                future_date_allowed=future_date_allowed,
                past_date_allowed=past_date_allowed,
                min_date=min_date,
                max_date=max_date,
            )

        prefix_values = _split_csv(row["Prefix Values"])
        prefix = PrefixRule(values=prefix_values) if prefix_values else None

        suffix_values = _split_csv(row["Suffix Values"])
        suffix = SuffixRule(values=suffix_values) if suffix_values else None

        contains_values = _split_csv(row["Contains Values"])
        contains = ContainsRule(values=contains_values) if contains_values else None

        alphabet_only = _to_bool(row["Alphabet Only"])
        numbers_only = _to_bool(row["Numbers Only"])
        alphanumeric = _to_bool(row["Alphanumeric"])
        allow_special_characters = _to_bool(row["Allow Special Characters"])
        character_class = None
        if alphabet_only or numbers_only or alphanumeric or not allow_special_characters:
            character_class = CharacterClassRule(
                alphabet_only=alphabet_only,
                numbers_only=numbers_only,
                alphanumeric=alphanumeric,
                allow_special_characters=allow_special_characters,
            )

        regex_pattern = _to_optional_str(row["Regex Pattern"])
        regex = RegexRule(pattern=regex_pattern) if regex_pattern else None

        allowed_values_list = _split_csv(row["Allowed Values"])
        allowed_values = (
            AllowedValuesRule(values=allowed_values_list, case_sensitive=_to_bool(row["Case Sensitive"]))
            if allowed_values_list
            else None
        )

        column_rules[column_name] = ColumnValidationRules(
            mandatory=_to_bool(row["Mandatory"]),
            data_type=data_type,
            length=length,
            date=date_rule,
            prefix=prefix,
            suffix=suffix,
            contains=contains,
            character_class=character_class,
            regex=regex,
            allowed_values=allowed_values,
        )

    return column_rules


def parse_unique_constraints(text: str) -> list[UniqueConstraint]:
    """Parses one constraint per line, columns comma-separated (e.g. 'Order_ID,Line_Number')."""

    constraints = []
    for line in (text or "").splitlines():
        columns = [c.strip() for c in line.split(",") if c.strip()]
        if columns:
            constraints.append(UniqueConstraint(columns=columns))
    return constraints


# --- Fixed-width colspec editor (Screen 1: lets the user manually correct
# auto-detected column boundaries — see Edge Cases: Fixed-Width Column
# Detection in requirements.md, which explicitly calls for this escape hatch). ---


def colspecs_to_text(colspecs: list[list[int]] | None) -> str:
    """Formats colspecs as 'start-end,start-end,...' for display/editing."""

    if not colspecs:
        return ""
    return ",".join(f"{start}-{end}" for start, end in colspecs)


def parse_colspecs_text(text: str) -> list[list[int]]:
    """Parses 'start-end,start-end,...' back into colspecs. Malformed pairs are skipped."""

    colspecs: list[list[int]] = []
    for pair in (text or "").split(","):
        pair = pair.strip()
        if not pair:
            continue
        start_text, _, end_text = pair.partition("-")
        try:
            colspecs.append([int(start_text.strip()), int(end_text.strip())])
        except ValueError:
            continue
    return colspecs


# --- Layout Definition CSV (Screen 1: an alternative to typing column names
# or colspecs by hand — lets the user upload a small 'column_name[,start,end]'
# CSV describing a headerless delimited file's column names, or a fixed-width
# file's column names and boundaries, instead of (or to correct) what
# profiling auto-detected). ---


def parse_layout_definition(file_path: str | Path) -> tuple[list[str], list[list[int]] | None]:
    """Parses a layout definition CSV: a 'column_name' column, plus optional 'start'/'end' columns.

    Returns (column_names, colspecs) in file order. colspecs is None unless
    both 'start' and 'end' columns are present (fixed-width use case);
    'end' is exclusive, matching the [start, end) convention used elsewhere
    (see colspecs_to_text/parse_colspecs_text).

    Raises ValueError with a clear message for malformed input — callers
    (app.py, cli.py) are expected to surface this directly to the user.
    """

    path = Path(file_path)
    try:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False)
    except (pd.errors.ParserError, OSError) as exc:
        raise ValueError(f"Could not parse {path.name} as a layout definition CSV: {exc}") from exc

    df.columns = [str(c).strip() for c in df.columns]
    if "column_name" not in df.columns:
        raise ValueError(f"{path.name} must have a 'column_name' column.")

    column_names = [str(v).strip() for v in df["column_name"]]
    if not column_names or any(not name for name in column_names):
        raise ValueError(f"{path.name} has a blank column_name value.")

    colspecs: list[list[int]] | None = None
    if "start" in df.columns and "end" in df.columns:
        try:
            colspecs = [
                [int(start.strip()), int(end.strip())]
                for start, end in zip(df["start"], df["end"])
            ]
        except ValueError as exc:
            raise ValueError(f"{path.name}: 'start'/'end' values must be integers ({exc}).") from None

    return column_names, colspecs


def apply_column_layout(
    columns_metadata: list[ColumnMetadata], column_names: list[str]
) -> list[ColumnMetadata]:
    """Renames detected columns positionally to match a user-supplied layout definition.

    The Nth name in the layout replaces the Nth detected column. Raises
    ValueError if the column count doesn't match what profiling found, since
    positional renaming would otherwise silently misalign columns. Note: this
    only renames — it does not change column *boundaries*. For fixed-width
    files where the layout also supplies start/end positions, re-profile with
    profiler.profile_fixed_width_file_from_colspecs first (so the column
    count/shape reflects the corrected boundaries), then rename.
    """

    if len(column_names) != len(columns_metadata):
        raise ValueError(
            f"Layout definition has {len(column_names)} column(s), but the detected columns "
            f"number {len(columns_metadata)}."
        )

    return [
        column.model_copy(update={"column_name": name})
        for column, name in zip(columns_metadata, column_names)
    ]
