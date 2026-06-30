# SFVF — Technical Documentation: Execution Flow & Module Reference

**Audience:** anyone who needs to understand how a file goes from "uploaded" to "validated report on disk," or who wants to call the backend directly from Python without Gradio.

**Companion documents:** [requirements.md](requirements.md) (scope, rules, edge cases) and [implementation.md](implementation.md) (build history, decisions, what's done).

---

## 1. The one rule that explains everything

> **`app.py` contains zero business logic.** Every button click does exactly three things: collect inputs → call a function in `src/` → render what that function returned (or what it persisted to disk). `cli.py` calls the *same* `src/` functions. Nothing in `src/` imports `gradio`.

If you remember nothing else from this document, remember that. It's why every flow below is described in terms of plain Python function calls — that's literally all `app.py` and `cli.py` are doing too.

---

## 2. The two flows

There are exactly two things this system does. Everything else is support code around these two flows.

### Flow A — Profile Creation ("teach the system what a valid file looks like")

```
sample file on disk
        │
        ▼
┌───────────────────┐
│   profiler.py      │   profile_*(sample_file) -> (FileMetadata, list[ColumnMetadata])
│   "what does this  │   (+ colspecs for fixed-width)
│    file look like?"│
└───────────────────┘
        │
        ▼  (caller picks rules per column — this is the only step with a human decision)
        │
┌───────────────────┐
│ json_generator.py   │   build_profile(...) -> ValidationProfile
│ "assemble metadata  │
│  + rules into one   │
│  object"            │
└───────────────────┘
        │
        ▼
┌───────────────────┐
│ profile_manager.py  │   save_profile(profile) -> profiles/<name>_v<version>.json
│ "persist it"        │
└───────────────────┘
```

### Flow B — File Validation ("check an incoming file against a saved profile")

```
saved profile (.json)         incoming file on disk
        │                              │
        ▼                              ▼
┌──────────────────────────────────────────────┐
│                  validator.py                  │
│  load_file_for_profile(profile, file_path)      │  → reads the file as a pandas
│    dispatches on profile.file_type:             │    DataFrame, columns aligned/
│    delimited / fixed-width / json               │    renamed to match the profile.
│    raises SchemaMismatchError if columns         │    Whole file rejected on any
│    don't match (whole-file failure, by design)   │    mismatch — see §7.
├──────────────────────────────────────────────┤
│  validate_dataframe(profile, df, file_name)      │  → evaluates every configured
│    validate_cell() per cell, all rules,          │    rule on every cell, no
│    no short-circuit                              │    short-circuiting, plus
│    + unique-constraint check across rows         │    cross-row uniqueness checks.
│    -> ValidationResult (summary + every error)   │
└──────────────────────────────────────────────┘
        │
        ▼
┌───────────────────┐
│ report_writer.py    │   generate_reports(profile, file_path, output_dir)
│ "persist the result"│   -> writes error_report.csv, passed_records.csv,
│                      │      summary_report.json to output_dir
└───────────────────┘
        │
        ▼
   reports/<run_name>/*.csv, *.json   ← the single source of truth.
   app.py reads these back to render previews; it never holds a
   separate in-memory copy of what gets downloaded.
```

`report_writer.generate_reports` is the one function that ties Flow B together end to end — it calls `load_file_for_profile` once, then `validate_dataframe`, then writes all three files. If you're calling the backend from your own script, this is almost always the single function you want for validation.

---

## 3. Module-by-module reference

Each module has exactly one job. Reading them in this order tells the story of a file's journey through the system.

### `src/models.py` — the nouns

Pure data structures (Pydantic `BaseModel`s), zero logic, zero I/O. Every other module imports from here and nowhere else for shared types.

| Model | What it represents |
|---|---|
| `FileType` (enum) | `CSV`, `DELIMITED`, `PIPE_DELIMITED`, `TAB_DELIMITED`, `FIXED_WIDTH`, `JSON` |
| `DataType` (enum) | `STRING`, `INTEGER`, `DECIMAL`, `BOOLEAN`, `DATE` |
| `FileMetadata` | File-level facts detected by the profiler: encoding, delimiter, header presence, column count, and (fixed-width only) `colspecs` |
| `ColumnMetadata` | Per-column facts detected by the profiler: data type, lengths, nullability, sample values, leading-zero/numeric flags, a guessed date format |
| `LengthRule` / `DateRule` / `PrefixRule` / `SuffixRule` / `ContainsRule` / `CharacterClassRule` / `RegexRule` / `AllowedValuesRule` | One model per rule *type*. All fields optional — `None` means "this rule isn't configured for this column" |
| `ColumnValidationRules` | A bag holding zero or more of the rule models above, for one column |
| `ColumnProfile` | `ColumnMetadata` + `ColumnValidationRules` paired together — one entry per column in a saved profile |
| `UniqueConstraint` | A list of column names that together must be unique per row (single column or composite key) |
| `ValidationProfile` | **The complete, saved, reusable thing.** File-level settings + `list[ColumnProfile]` + unique constraints. This is what gets serialized to `profiles/*.json` |
| `ValidationErrorDetail` | One rule failure on one cell: row, column, value, rule name, message |
| `ValidationSummary` | Aggregate counts for one validation run (total/passed/failed/%, timing, error counts by rule type and by column) |
| `ValidationResult` | `ValidationSummary` + the full list of `ValidationErrorDetail` + which row indices failed |

Because these are Pydantic models, every one of them has `.model_dump()` (→ dict), `.model_dump_json()` (→ string), and `Model.model_validate_json(text)` (→ object) for free. That's the entire persistence mechanism for profiles — there's no custom serialization code anywhere.

### `src/utils.py` — shared primitives

Tiny stateless helpers used by both `profiler.py` (to *detect* a date format from sample data) and `validator.py` (to *check* a value against a configured format). Centralized here so the two modules can't silently drift apart on what "a valid date" means.

- `is_int` / `is_float` / `is_bool` — string-to-type sniffing.
- `DATE_FORMATS` — the catalog of supported date formats (numeric separators: `-`, `/`, `.`), keyed by a human label (`"dd-MM-yyyy"`) mapped to a `strptime` format string.
- `MONTH_NAME_DATE_FORMATS` — month-name formats (`"dd-MMM-yyyy"` etc.), parsed via a fixed English abbreviation table, **not** `strptime`'s locale-dependent `%b` — this is deliberate, so behavior doesn't change based on the OS locale of whichever machine runs the code.
- `parse_date(value, format_labels=None)` — tries each candidate label in order, returns `(parsed_datetime, matched_label)` on the *first* match. This is also how "accept either `dd/MM/yyyy` or `dd-MM-yyyy`" works — `DateRule.formats` is just a list, and any value matching any one of them passes.
- `detect_date_format(values)` — used only during profiling: returns a label only if **every** sample value matches it, used as a starting suggestion for the column's date rule (the user can still pick different/multiple formats).

### `src/profiler.py` — "what does this file look like?"

Three entry points, one per file shape. Each returns `(FileMetadata, list[ColumnMetadata])` (fixed-width also returns the inferred `colspecs` as a third value):

- **`profile_file(path)`** — delimited files. Detects encoding (`charset_normalizer`), delimiter/quote char/header presence (`csv.Sniffer`), reads everything as strings (never lets pandas guess types — the profiler does its own type inference in `profile_column`), then profiles each column. Also infers a `FileType` label from the detected delimiter (`,`→CSV, `|`→PIPE_DELIMITED, `\t`→TAB_DELIMITED, anything else→DELIMITED). Drops trailing `Unnamed: N` columns that have no data (a common stray-trailing-comma export artifact — see requirements.md Edge Cases).
- **`profile_fixed_width_file(path, header_exists=True)`** — fixed-width text files. `header_exists` is an explicit parameter (there's no delimiter for `csv.Sniffer` to use, so it can't be auto-detected). Infers column boundaries via `infer_fixed_width_colspecs` (a whitespace-gap heuristic — see §7 for its known limitation), then reads with `pd.read_fwf` and profiles each column.
- **`profile_json_file(path)`** — a flat JSON array of objects only (no nesting — POC scope). Validates the shape via `load_json_records`, unions all keys across records via `json_keys_union` (so records don't all need identical keys), stringifies every value via `json_value_to_str` (raises on nested dict/list values).
- **`profile_fixed_width_file_from_colspecs(path, colspecs, header_exists=True)`** — same as `profile_fixed_width_file` but skips boundary *inference* entirely and reads with the boundaries you hand it. This exists so a user-supplied Layout Definition CSV (see §7) can correct a bad auto-detection by re-reading the file with the right shape, rather than patching names onto a wrongly-shaped result.

`profile_column(name, raw_values)` is the shared per-column logic all three entry points call: given a column name and its raw string values, it infers data type (date → integer → decimal → boolean → string, in that priority order), min/max/avg length, nullability, leading-zero flag, and up to 5 distinct sample values.

`ProfilingError` is the one exception type this module raises — for a missing file, an empty file, a corrupt/unparseable file, or JSON that doesn't match the flat-array-of-objects shape.

### `src/json_generator.py` — "assemble a profile, and edit-table plumbing"

Two unrelated responsibilities live here because both are about *converting between user-facing representations and the model objects*:

**1. `build_profile(profile_name, file_metadata, columns_metadata, column_rules, unique_constraints, version, description) -> ValidationProfile`**
The one function that turns profiler output + your chosen rules into a `ValidationProfile`. `column_rules` is a `dict[column_name, ColumnValidationRules]` — any column not in the dict gets default (no rules, not mandatory). This is the function you call directly if you're scripting profile creation (see §5).

**2. Rule-table conversion** (`build_rule_table`, `parse_rule_table`) — converts `list[ColumnMetadata]` ⇄ a flat `pandas.DataFrame` with one row per column and one column per rule field. This exists purely so Gradio's `gr.Dataframe` widget has something editable to render; if you're scripting, you skip this entirely and build a `dict[str, ColumnValidationRules]` directly in Python (again, see §5).

**3. Unique-constraints text** (`parse_unique_constraints`) — converts a textbox's lines (`"Order_ID\nCustomer_ID, Region"`) into `list[UniqueConstraint]`.

**4. Colspecs text** (`colspecs_to_text`, `parse_colspecs_text`) — converts fixed-width `colspecs` (`[[0,10],[11,20]]`) ⇄ the editable textbox format (`"0-10,11-20"`).

**5. Layout Definition CSV** (`parse_layout_definition`, `apply_column_layout`) — an alternative to typing column names/positions into widgets by hand. `parse_layout_definition(csv_path)` reads a `column_name[,start,end]` CSV and returns `(column_names, colspecs_or_None)`. `apply_column_layout(columns_metadata, column_names)` renames detected columns *positionally* to match (raises `ValueError` on a count mismatch — see §7 for why colspecs changes need re-profiling, not just renaming).

### `src/profile_manager.py` — persistence and lifecycle

Thin wrapper around reading/writing `ValidationProfile` JSON files. Every function takes/returns plain `Path`s and `ValidationProfile` objects — no Gradio, no global state.

- `save_profile(profile, profiles_dir="profiles")` → writes `profiles/<name>_v<version>.json`, returns the path.
- `load_profile(path)` → reads and validates a profile JSON back into a `ValidationProfile`. Raises `ProfileNotFoundError` if the path doesn't exist.
- `list_profiles(profiles_dir)` / `list_profiles_with_paths(profiles_dir)` → every profile in the directory, sorted by name then version. The `_with_paths` variant is what the UI uses to map a dropdown choice back to a file.
- `delete_profile(path)` → removes the file.
- `clone_profile(source_path, new_profile_name, new_version)` → loads, renames, re-saves as a new file (used instead of in-place editing in the POC).

### `src/validator.py` — the validation engine

This is the module with the most going on. Read it top to bottom as: *schema check → per-cell rule evaluation → cross-row uniqueness → aggregation*.

**Loading & schema alignment** (`load_file_for_profile`) — dispatches on `profile.file_type` to one of three private loaders, each of which reads the incoming file as an all-string `pandas.DataFrame` with columns renamed/aligned to exactly match the profile's expected column names, then calls `check_schema`:

- `_load_delimited_dataframe` — `pd.read_csv` with `profile.delimiter`. If `header_exists` is `False`, columns are assigned positionally from the profile (count must match, or `SchemaMismatchError`).
- `_load_fixed_width_dataframe` — `pd.read_fwf` with `profile.colspecs` (raises `SchemaMismatchError` if the profile has no colspecs recorded — it never re-infers them at validation time, only ever reuses what was saved at profiling time).
- `_load_json_dataframe` — loads JSON records, unions keys, builds a DataFrame columned in the profile's expected order (missing keys per record become empty string).

**`check_schema(profile, file_columns)`** — compares the file's column names against the profile's expected names (order-independent when there's a header). On any mismatch it raises `SchemaMismatchError` with a message listing exactly what's missing and what's unexpected. **Design decision:** a schema mismatch fails the *entire file*, not just the misaligned rows — partial validation against a misaligned schema risks silently validating the wrong data (see requirements.md Edge Cases: Schema Drift).

**`validate_cell(value, rules) -> list[(validation_type, message)]`** — the core per-cell logic. Empty string is checked against `Mandatory` and returns immediately (an empty value has nothing else meaningful to check). Otherwise every configured rule on `rules` (a `ColumnValidationRules`) is evaluated independently and *all* failures are collected — no short-circuiting on the first failure. One subtlety: if both `data_type=DATE` and a `date` rule are configured, the generic `Datatype` check is skipped, because the `Date` rule is strictly more specific (it knows the actual allowed formats) and running both would report the same bad value as two separate errors.

**`validate_dataframe(profile, df, file_name) -> ValidationResult`** — iterates every row × every configured column, calling `validate_cell`, collecting every `ValidationErrorDetail`, tracking which row indices had *any* failure. Then runs `_check_unique_constraints` across the whole DataFrame (groups by the constraint's column(s), flags every row in any group with more than one member). Finally aggregates into a `ValidationSummary` (counts, percentages, timing via `time.perf_counter`, and two `Counter`-based breakdowns: errors by rule type, errors by column).

**`validate_file(profile, file_path) -> ValidationResult`** — convenience wrapper: `load_file_for_profile` + `validate_dataframe` in one call, for when you don't need the report files (e.g. just want the numbers in memory — see §5).

`SchemaMismatchError` is the one exception type unique to this module.

### `src/report_writer.py` — persisting results

The function you call for the full Flow B (§2): **`generate_reports(profile, file_path, output_dir="reports") -> dict[str, Path]`**. Internally: `load_file_for_profile` once, `validate_dataframe` once, then writes all three files and returns their paths:

- `error_report.csv` — one row per `ValidationErrorDetail` (Row Number, Column Name, Actual Value, Validation Rule, Error Message).
- `passed_records.csv` — the original DataFrame with every failed row index dropped.
- `summary_report.json` — `ValidationSummary` serialized directly.

These three files **are** the result — there is no separate in-memory copy that the UI renders from. `app.py` calls `generate_reports`, then opens these exact files to build its preview tables. If the downloaded file and the on-screen preview ever showed different data, that would be a bug in *this* design principle, not a coincidence to patch around.

### `app.py` — Gradio UI (presentation only)

Three tabs, each wired to backend functions with no logic of its own beyond input collection and rendering:

1. **Profile Creator** — upload sample (+ optional Layout Definition CSV) → `handle_detect_metadata` calls the right `profile_*` function → user edits the rule table / colspecs / unique-constraints textboxes → `handle_save_profile` calls `parse_rule_table` + `parse_unique_constraints` + `build_profile` + `save_profile`.
2. **Profile Management** — `list_profiles_with_paths` / `load_profile` / `delete_profile` / `clone_profile`, all called directly.
3. **File Validation** — select a saved profile + upload an incoming file → `handle_validate_file` calls `generate_reports`, then reads the three output files back with `pandas.read_csv`/`json.loads` to render previews and offer downloads.

If you're tracing "what happens when I click X," every `handle_*` function in `app.py` is a 5–15 line wrapper — that brevity is the point.

### `cli.py` — headless proof / scripting entry point

Three subcommands, each a thin `argparse` wrapper around the exact same `src/` functions `app.py` calls:

```bash
python cli.py profile sample.csv my_profile --file-type delimited
python cli.py profile sample.txt my_profile --file-type fixed-width --layout-file layout.csv
python cli.py validate profiles/my_profile_v1.0.json incoming.csv --output-dir reports/run1
python cli.py list-profiles
```

`cmd_profile` profiles the sample, optionally applies a layout definition, calls `build_profile` (with no rules — `cli.py` doesn't have a rule-editing UI, it's meant for quick profile scaffolding or scripted pipelines, not interactive rule authoring), and saves it. `cmd_validate` calls `generate_reports` and prints the summary JSON plus the three output paths.

---

## 4. Why this split exists

Two design constraints, both intentional, both worth knowing before you extend anything:

1. **Decoupling.** `src/` has no Gradio import anywhere. This is enforced by convention, not by a lint rule — but `cli.py` existing and working is the proof that it holds. If you ever add a function to `src/` that needs `gr.Error` or any other Gradio symbol, that's a sign the function belongs in `app.py` instead.
2. **Load once, validate once.** `load_file_for_profile` and `validate_dataframe` are split apart specifically so `report_writer.generate_reports` can call each exactly once and reuse both the DataFrame and the `ValidationResult` for all three output files. Don't reach for `validate_file` (the convenience wrapper) from inside something that also needs the report files — call `load_file_for_profile` + `validate_dataframe` yourself, or just call `generate_reports`.

---

## 5. Calling it from plain Python (no Gradio at all)

This is the part that matters most if you're scripting or embedding SFVF in another pipeline. Everything below is real, importable code — none of it is Gradio-specific, and it's exactly what `cli.py` does under the hood (just without `argparse`).

### 5a. Profile a sample file and save a profile, with rules

```python
from src.profiler import profile_file
from src.json_generator import build_profile
from src.profile_manager import save_profile
from src.models import (
    ColumnValidationRules, LengthRule, AllowedValuesRule, UniqueConstraint,
)

# 1. Detect file + column metadata from a sample.
file_metadata, columns_metadata = profile_file("sample_files/orders_validation_sample.csv")

# 2. Decide your rules per column — this is the one step a human (or your own
#    logic) has to make; there's no "good defaults" auto-fill beyond what
#    build_rule_table in the UI does, and you don't need that table at all here.
column_rules = {
    "Order_ID": ColumnValidationRules(mandatory=True, length=LengthRule(exact_length=7)),
    "Status": ColumnValidationRules(
        allowed_values=AllowedValuesRule(values=["Open", "Closed", "Pending"])
    ),
}
unique_constraints = [UniqueConstraint(columns=["Order_ID"])]

# 3. Assemble and save.
profile = build_profile(
    profile_name="orders",
    file_metadata=file_metadata,
    columns_metadata=columns_metadata,
    column_rules=column_rules,
    unique_constraints=unique_constraints,
    version="1.0",
    description="Orders feed validation profile",
)
saved_path = save_profile(profile)  # -> profiles/orders_v1.0.json
```

Columns you don't mention in `column_rules` get `ColumnValidationRules()` (no rules configured, not mandatory) — same as leaving every checkbox unticked in the UI's rule table.

For fixed-width or JSON samples, swap step 1 for `profile_fixed_width_file(path, header_exists=...)` (also returns `colspecs` as a third value — `build_profile` already reads it off `file_metadata`, you don't need to pass it separately) or `profile_json_file(path)`.

### 5b. Validate a file against a saved profile and get reports on disk

```python
from pathlib import Path
from src.profile_manager import load_profile
from src.report_writer import generate_reports

profile = load_profile("profiles/orders_v1.0.json")
paths = generate_reports(
    profile, "incoming/orders_today.csv", output_dir=Path("reports/orders_today")
)
# Note: output_dir must be a Path, not a plain string — generate_reports calls
# .mkdir() on it directly with no str-to-Path coercion.

print(paths)
# {'error_report': Path('reports/orders_today/error_report.csv'),
#  'passed_records': Path('reports/orders_today/passed_records.csv'),
#  'summary_report': Path('reports/orders_today/summary_report.json')}
```

That's the entire Flow B. If your use case is "validate this file and write the standard three reports," `generate_reports` is the one function you need — exactly what `app.py`'s validation tab and `cli.py validate` both call.

### 5c. Validate in memory only (no files written)

If you just need pass/fail counts and don't care about the CSV/JSON report files (e.g. inside a larger pipeline that wants a boolean gate):

```python
from src.profile_manager import load_profile
from src.validator import validate_file, SchemaMismatchError
from src.profiler import ProfilingError

profile = load_profile("profiles/orders_v1.0.json")
try:
    result = validate_file(profile, "incoming/orders_today.csv")
except (SchemaMismatchError, ProfilingError) as exc:
    raise SystemExit(f"Validation could not run: {exc}")

print(result.summary.success_percentage)   # e.g. 85.71
print(result.summary.error_distribution)    # e.g. {'AllowedValues': 1, 'Length': 1}
for error in result.errors:
    print(error.row, error.column, error.message)

if result.summary.failed_records > 0:
    raise SystemExit("Validation failed — see errors above")
```

`result` is a `ValidationResult` (see `models.py`): `.summary` for aggregates, `.errors` for the full per-cell detail list, `.failed_row_indices` for which 0-based row positions had at least one failure.

### 5d. Both exceptions you need to handle

Every profiling/loading function in this codebase raises one of exactly two exception types — there's no third kind to worry about:

- **`profiler.ProfilingError`** — the *sample* (or, during validation, the incoming) file itself couldn't be read or doesn't match the expected shape (missing, empty, corrupt encoding, JSON not a flat array of objects, etc.).
- **`validator.SchemaMismatchError`** — the file's columns don't match what the profile expects (missing column, extra column, wrong count for a headerless file).

Both have a human-readable `str(exc)` — that's literally what `app.py` shows in its error banners (`raise gr.Error(str(exc)) from exc`), so printing/logging the exception directly is enough; there's no structured error code to parse.

### 5e. List/manage profiles without the UI

```python
from src.profile_manager import list_profiles, delete_profile, clone_profile

for profile in list_profiles():
    print(profile.profile_name, profile.version, profile.file_type.value)

clone_profile(
    "profiles/orders_v1.0.json", new_profile_name="orders", new_version="2.0"
)
```

---

## 6. Where things live on disk

```
profiles/<name>_v<version>.json     ← saved ValidationProfile, one file per name+version
reports/<your_output_dir>/
    error_report.csv
    passed_records.csv
    summary_report.json
sample_files/                       ← example inputs used by tests and manual exploration
```

Both `profiles/` and `reports/<dir>/` are created automatically (`Path.mkdir(parents=True, exist_ok=True)`) — you never need to pre-create them.

---

## 7. Two flow details worth knowing before you script around them

**Schema mismatch fails the whole file.** If even one column is missing or unexpected, `check_schema` raises before any row-level validation runs — you get zero partial results, by design (see requirements.md Edge Cases: Schema Drift). If you need partial validation on a known-different schema, you need a different profile, not a flag on this one.

**Fixed-width colspecs are never re-inferred at validation time.** They're inferred once during profiling (or supplied via a Layout Definition CSV — see implementation.md Step 7.1) and persisted on the `ValidationProfile`. `_load_fixed_width_dataframe` raises `SchemaMismatchError` if `profile.colspecs` is empty rather than trying to re-detect boundaries from the incoming file, because two different files re-inferring independently could silently land on different boundaries. If your fixed-width files have unreliable auto-detected boundaries (e.g. a column whose values contain a space that happens to align across every sample row — a known limitation of the whitespace-gap heuristic), correct them once via the Layout Definition CSV at profiling time, not per validation run.
