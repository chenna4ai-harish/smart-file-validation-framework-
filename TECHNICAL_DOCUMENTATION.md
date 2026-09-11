# Technical Documentation: Execution Flow & Module Reference

**Audience:** anyone who needs to understand how a file moves through either of this repo's two features — SFVF ("uploaded" to "validated report on disk") or the PartnerFiles Schema Monitor ("partner file on disk" to "drift report on disk") — or who wants to call either backend directly from Python without a UI.

**Companion documents:** [requirements.md](requirements.md) (SFVF scope, rules, edge cases), [implementation.md](implementation.md) (SFVF build history — both predate the `src/` → `core/` rename covered here; treat their `src/` paths as `core/`), [partnerfiles_schema_monitor_spec.md](partnerfiles_schema_monitor_spec.md) (Schema Monitor requirements, including still-open items like real SAS support).

---

## 0. The principle both features share

> **`app.py` contains zero business logic.** It's a demo/dev harness — every button click does exactly three things: collect inputs → call a function in `core/` → render what that function returned (or what it persisted to disk). `cli.py` calls the *same* `core/` functions. Nothing in `core/` imports `gradio`. A future production UI would import the same `core/` package; if a UI needs new behavior, it goes in `core/`, never inline in `app.py`.

And: **persisted files are the single source of truth.** Both features write their output to disk (`profiles/`, `reports/`, `partner_baselines/`) and read those exact files back to build previews — never a separate in-memory copy that could drift from what gets downloaded.

Everything below is organized in two parts: **Part I — SFVF** (§§1–7) and **Part II — PartnerFiles Schema Monitor** (§§8–13).

---

# Part I — Smart File Validation Framework (SFVF)

## 1. The two flows

There are exactly two things SFVF does. Everything else is support code around these two flows.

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

## 2. Module-by-module reference

Each module has exactly one job. Reading them in this order tells the story of a file's journey through the system.

### `core/models.py` — the nouns

Pure data structures (Pydantic `BaseModel`s), zero logic, zero I/O. Every other SFVF module imports from here and nowhere else for shared types.

| Model | What it represents |
|---|---|
| `FileType` (enum) | `CSV`, `DELIMITED`, `PIPE_DELIMITED`, `TAB_DELIMITED`, `FIXED_WIDTH`, `JSON` |
| `DataType` (enum) | `STRING`, `INTEGER`, `DECIMAL`, `BOOLEAN`, `DATE` — also reused by the Schema Monitor (Part II) |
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

### `core/utils.py` — shared primitives

Tiny stateless helpers used by both `profiler.py` (to *detect* a date format from sample data) and `validator.py` (to *check* a value against a configured format). Centralized here so the two modules can't silently drift apart on what "a valid date" means.

- `is_int` / `is_float` / `is_bool` — string-to-type sniffing.
- `DATE_FORMATS` — the catalog of supported date formats (numeric separators: `-`, `/`, `.`), keyed by a human label (`"dd-MM-yyyy"`) mapped to a `strptime` format string.
- `MONTH_NAME_DATE_FORMATS` — month-name formats (`"dd-MMM-yyyy"` etc.), parsed via a fixed English abbreviation table, **not** `strptime`'s locale-dependent `%b` — this is deliberate, so behavior doesn't change based on the OS locale of whichever machine runs the code.
- `parse_date(value, format_labels=None)` — tries each candidate label in order, returns `(parsed_datetime, matched_label)` on the *first* match. This is also how "accept either `dd/MM/yyyy` or `dd-MM-yyyy`" works — `DateRule.formats` is just a list, and any value matching any one of them passes.
- `detect_date_format(values)` — used only during profiling: returns a label only if **every** sample value matches it, used as a starting suggestion for the column's date rule (the user can still pick different/multiple formats).

### `core/profiler.py` — "what does this file look like?"

Three entry points, one per file shape. Each returns `(FileMetadata, list[ColumnMetadata])` (fixed-width also returns the inferred `colspecs` as a third value):

- **`profile_file(path)`** — delimited files. Detects encoding (`charset_normalizer`), delimiter/quote char/header presence (`csv.Sniffer`), reads everything as strings (never lets pandas guess types — the profiler does its own type inference in `profile_column`), then profiles each column. Also infers a `FileType` label from the detected delimiter (`,`→CSV, `|`→PIPE_DELIMITED, `\t`→TAB_DELIMITED, anything else→DELIMITED). Drops trailing `Unnamed: N` columns that have no data (a common stray-trailing-comma export artifact — see requirements.md Edge Cases).
- **`profile_fixed_width_file(path, header_exists=True)`** — fixed-width text files. `header_exists` is an explicit parameter (there's no delimiter for `csv.Sniffer` to use, so it can't be auto-detected). Infers column boundaries via `infer_fixed_width_colspecs` (a whitespace-gap heuristic — see §7 for its known limitation), then reads with `pd.read_fwf` and profiles each column. Reused directly by the Schema Monitor's `FixedWidthSchemaReader` (Part II §9).
- **`profile_json_file(path)`** — a flat JSON array of objects only (no nesting — POC scope). Validates the shape via `load_json_records`, unions all keys across records via `json_keys_union` (so records don't all need identical keys), stringifies every value via `json_value_to_str` (raises on nested dict/list values).
- **`profile_fixed_width_file_from_colspecs(path, colspecs, header_exists=True)`** — same as `profile_fixed_width_file` but skips boundary *inference* entirely and reads with the boundaries you hand it. This exists so a user-supplied Layout Definition CSV (see §7) can correct a bad auto-detection by re-reading the file with the right shape, rather than patching names onto a wrongly-shaped result.

`profile_column(name, raw_values)` is the shared per-column logic all three entry points call: given a column name and its raw string values, it infers data type (date → integer → decimal → boolean → string, in that priority order), min/max/avg length, nullability, leading-zero flag, and up to 5 distinct sample values. This is the same type-inference logic the Schema Monitor's `DelimitedSchemaReader`/`FixedWidthSchemaReader` reuse (Part II §9) — the two features never maintain separate "what type is this value" logic.

`ProfilingError` is the one exception type this module raises — for a missing file, an empty file, a corrupt/unparseable file, or JSON that doesn't match the flat-array-of-objects shape.

### `core/json_generator.py` — "assemble a profile, and edit-table plumbing"

Two unrelated responsibilities live here because both are about *converting between user-facing representations and the model objects*:

**1. `build_profile(profile_name, file_metadata, columns_metadata, column_rules, unique_constraints, version, description) -> ValidationProfile`**
The one function that turns profiler output + your chosen rules into a `ValidationProfile`. `column_rules` is a `dict[column_name, ColumnValidationRules]` — any column not in the dict gets default (no rules, not mandatory). This is the function you call directly if you're scripting profile creation (see §5).

**2. Rule-table conversion** (`build_rule_table`, `parse_rule_table`) — converts `list[ColumnMetadata]` ⇄ a flat `pandas.DataFrame` with one row per column and one column per rule field. This exists purely so Gradio's `gr.Dataframe` widget has something editable to render; if you're scripting, you skip this entirely and build a `dict[str, ColumnValidationRules]` directly in Python (again, see §5).

**3. Unique-constraints text** (`parse_unique_constraints`) — converts a textbox's lines (`"Order_ID\nCustomer_ID, Region"`) into `list[UniqueConstraint]`.

**4. Colspecs text** (`colspecs_to_text`, `parse_colspecs_text`) — converts fixed-width `colspecs` (`[[0,10],[11,20]]`) ⇄ the editable textbox format (`"0-10,11-20"`).

**5. Layout Definition CSV** (`parse_layout_definition`, `apply_column_layout`) — an alternative to typing column names/positions into widgets by hand. `parse_layout_definition(csv_path)` reads a `column_name[,start,end]` CSV and returns `(column_names, colspecs_or_None)`. `apply_column_layout(columns_metadata, column_names)` renames detected columns *positionally* to match (raises `ValueError` on a count mismatch — see §7 for why colspecs changes need re-profiling, not just renaming).

### `core/profile_manager.py` — persistence and lifecycle

Thin wrapper around reading/writing `ValidationProfile` JSON files. Every function takes/returns plain `Path`s and `ValidationProfile` objects — no Gradio, no global state. This is the template `core/schema_baseline_manager.py` follows for the Schema Monitor (Part II §9).

- `save_profile(profile, profiles_dir="profiles")` → writes `profiles/<name>_v<version>.json`, returns the path.
- `load_profile(path)` → reads and validates a profile JSON back into a `ValidationProfile`. Raises `ProfileNotFoundError` if the path doesn't exist.
- `list_profiles(profiles_dir)` / `list_profiles_with_paths(profiles_dir)` → every profile in the directory, sorted by name then version. The `_with_paths` variant is what the UI uses to map a dropdown choice back to a file.
- `delete_profile(path)` → removes the file.
- `clone_profile(source_path, new_profile_name, new_version)` → loads, renames, re-saves as a new file (used instead of in-place editing in the POC).

### `core/validator.py` — the validation engine

This is the module with the most going on. Read it top to bottom as: *schema check → per-cell rule evaluation → cross-row uniqueness → aggregation*.

**Loading & schema alignment** (`load_file_for_profile`) — dispatches on `profile.file_type` to one of three private loaders, each of which reads the incoming file as an all-string `pandas.DataFrame` with columns renamed/aligned to exactly match the profile's expected column names, then calls `check_schema`:

- `_load_delimited_dataframe` — `pd.read_csv` with `profile.delimiter`. If `header_exists` is `False`, columns are assigned positionally from the profile (count must match, or `SchemaMismatchError`).
- `_load_fixed_width_dataframe` — `pd.read_fwf` with `profile.colspecs` (raises `SchemaMismatchError` if the profile has no colspecs recorded — it never re-infers them at validation time, only ever reuses what was saved at profiling time).
- `_load_json_dataframe` — loads JSON records, unions keys, builds a DataFrame columned in the profile's expected order (missing keys per record become empty string).

**`check_schema(profile, file_columns)`** — compares the file's column names against the profile's expected names (order-independent when there's a header). On any mismatch it raises `SchemaMismatchError` with a message listing exactly what's missing and what's unexpected. **Design decision:** a schema mismatch fails the *entire file*, not just the misaligned rows — partial validation against a misaligned schema risks silently validating the wrong data (see requirements.md Edge Cases: Schema Drift).

**Important distinction from the Schema Monitor (Part II):** this function is a pass/fail *gate* for row-level validation — it only checks name-set membership, order-independent, with no notion of column order, type, or rename. The Schema Monitor's `schema_diff.compare_schemas` (Part II §9) is a different, purpose-built comparison that *does* detect order/type/rename — it is not built on top of `check_schema` and never will be, because the two have different jobs (validation gate vs. structured drift report).

**`validate_cell(value, rules) -> list[(validation_type, message)]`** — the core per-cell logic. Empty string is checked against `Mandatory` and returns immediately (an empty value has nothing else meaningful to check). Otherwise every configured rule on `rules` (a `ColumnValidationRules`) is evaluated independently and *all* failures are collected — no short-circuiting on the first failure. One subtlety: if both `data_type=DATE` and a `date` rule are configured, the generic `Datatype` check is skipped, because the `Date` rule is strictly more specific (it knows the actual allowed formats) and running both would report the same bad value as two separate errors.

**`validate_dataframe(profile, df, file_name) -> ValidationResult`** — iterates every row × every configured column, calling `validate_cell`, collecting every `ValidationErrorDetail`, tracking which row indices had *any* failure. Then runs `_check_unique_constraints` across the whole DataFrame (groups by the constraint's column(s), flags every row in any group with more than one member). Finally aggregates into a `ValidationSummary` (counts, percentages, timing via `time.perf_counter`, and two `Counter`-based breakdowns: errors by rule type, errors by column).

**`validate_file(profile, file_path) -> ValidationResult`** — convenience wrapper: `load_file_for_profile` + `validate_dataframe` in one call, for when you don't need the report files (e.g. just want the numbers in memory — see §5).

`SchemaMismatchError` is the one exception type unique to this module.

### `core/report_writer.py` — persisting results

The function you call for the full Flow B (§1): **`generate_reports(profile, file_path, output_dir="reports") -> dict[str, Path]`**. Internally: `load_file_for_profile` once, `validate_dataframe` once, then writes all three files and returns their paths:

- `error_report.csv` — one row per `ValidationErrorDetail` (Row Number, Column Name, Actual Value, Validation Rule, Error Message).
- `passed_records.csv` — the original DataFrame with every failed row index dropped.
- `summary_report.json` — `ValidationSummary` serialized directly.

These three files **are** the result — there is no separate in-memory copy that the UI renders from. `app.py` calls `generate_reports`, then opens these exact files to build its preview tables. If the downloaded file and the on-screen preview ever showed different data, that would be a bug in *this* design principle, not a coincidence to patch around. `core/partner_monitor.py`'s `run_schema_check_report` (Part II §9) plays the identical role for the Schema Monitor.

### `app.py` — Gradio UI (presentation only, SFVF tabs)

Three tabs, each wired to backend functions with no logic of its own beyond input collection and rendering:

1. **Profile Creator** — upload sample (+ optional Layout Definition CSV) → `handle_detect_metadata` calls the right `profile_*` function → user edits the rule table / colspecs / unique-constraints textboxes → `handle_save_profile` calls `parse_rule_table` + `parse_unique_constraints` + `build_profile` + `save_profile`.
2. **Profile Management** — `list_profiles_with_paths` / `load_profile` / `delete_profile` / `clone_profile`, all called directly.
3. **File Validation** — select a saved profile + upload an incoming file → `handle_validate_file` calls `generate_reports`, then reads the three output files back with `pandas.read_csv`/`json.loads` to render previews and offer downloads.

If you're tracing "what happens when I click X," every `handle_*` function in `app.py` is a 5–15 line wrapper — that brevity is the point. `app.py` has no Schema Monitor tab — that feature has its own separate Gradio entry point, `app_schema_detector.py` (Part II §8).

### `cli.py` — headless proof / scripting entry point

`cli.py` is shared by both features — same `argparse` subcommand pattern throughout, each subcommand a thin wrapper around `core/` functions:

```bash
python cli.py profile sample.csv my_profile --file-type delimited
python cli.py profile sample.txt my_profile --file-type fixed-width --layout-file layout.csv
python cli.py validate profiles/my_profile_v1.0.json incoming.csv --output-dir reports/run1
python cli.py list-profiles
```

`cmd_profile` profiles the sample, optionally applies a layout definition, calls `build_profile` (with no rules — `cli.py` doesn't have a rule-editing UI, it's meant for quick profile scaffolding or scripted pipelines, not interactive rule authoring), and saves it. `cmd_validate` calls `generate_reports` and prints the summary JSON plus the three output paths. (The Schema Monitor's subcommands, `partner-schema-check` and `partner-list-baselines`, are documented in Part II §9.)

---

## 3. Why this split exists

Two design constraints, both intentional, both worth knowing before you extend anything:

1. **Decoupling.** `core/` has no Gradio import anywhere. This is enforced by convention, not by a lint rule — but `cli.py` existing and working is the proof that it holds. If you ever add a function to `core/` that needs `gr.Error` or any other Gradio symbol, that's a sign the function belongs in `app.py` instead.
2. **Load once, validate once.** `load_file_for_profile` and `validate_dataframe` are split apart specifically so `report_writer.generate_reports` can call each exactly once and reuse both the DataFrame and the `ValidationResult` for all three output files. Don't reach for `validate_file` (the convenience wrapper) from inside something that also needs the report files — call `load_file_for_profile` + `validate_dataframe` yourself, or just call `generate_reports`.

---

## 4. Calling it from plain Python (no Gradio at all)

This is the part that matters most if you're scripting or embedding SFVF in another pipeline. Everything below is real, importable code — none of it is Gradio-specific, and it's exactly what `cli.py` does under the hood (just without `argparse`).

### 4a. Profile a sample file and save a profile, with rules

```python
from core.profiler import profile_file
from core.json_generator import build_profile
from core.profile_manager import save_profile
from core.models import (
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

### 4b. Validate a file against a saved profile and get reports on disk

```python
from pathlib import Path
from core.profile_manager import load_profile
from core.report_writer import generate_reports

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

### 4c. Validate in memory only (no files written)

If you just need pass/fail counts and don't care about the CSV/JSON report files (e.g. inside a larger pipeline that wants a boolean gate):

```python
from core.profile_manager import load_profile
from core.validator import validate_file, SchemaMismatchError
from core.profiler import ProfilingError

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

### 4d. Both exceptions you need to handle

Every profiling/loading function in SFVF raises one of exactly two exception types — there's no third kind to worry about:

- **`profiler.ProfilingError`** — the *sample* (or, during validation, the incoming) file itself couldn't be read or doesn't match the expected shape (missing, empty, corrupt encoding, JSON not a flat array of objects, etc.).
- **`validator.SchemaMismatchError`** — the file's columns don't match what the profile expects (missing column, extra column, wrong count for a headerless file).

Both have a human-readable `str(exc)` — that's literally what `app.py` shows in its error banners (`raise gr.Error(str(exc)) from exc`), so printing/logging the exception directly is enough; there's no structured error code to parse.

### 4e. List/manage profiles without the UI

```python
from core.profile_manager import list_profiles, delete_profile, clone_profile

for profile in list_profiles():
    print(profile.profile_name, profile.version, profile.file_type.value)

clone_profile(
    "profiles/orders_v1.0.json", new_profile_name="orders", new_version="2.0"
)
```

---

## 5. Where SFVF's things live on disk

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

## 6. Two flow details worth knowing before you script around them

**Schema mismatch fails the whole file.** If even one column is missing or unexpected, `check_schema` raises before any row-level validation runs — you get zero partial results, by design (see requirements.md Edge Cases: Schema Drift). If you need partial validation on a known-different schema, you need a different profile, not a flag on this one.

**Fixed-width colspecs are never re-inferred at validation time.** They're inferred once during profiling (or supplied via a Layout Definition CSV — see implementation.md Step 7.1) and persisted on the `ValidationProfile`. `_load_fixed_width_dataframe` raises `SchemaMismatchError` if `profile.colspecs` is empty rather than trying to re-detect boundaries from the incoming file, because two different files re-inferring independently could silently land on different boundaries. If your fixed-width files have unreliable auto-detected boundaries (e.g. a column whose values contain a space that happens to align across every sample row — a known limitation of the whitespace-gap heuristic), correct them once via the Layout Definition CSV at profiling time, not per validation run.

---

# Part II — PartnerFiles Schema Monitor

## 7. The one flow

One flow: locate (or bootstrap) a baseline first, use its column-name signature to
locate the *current* file's header (partner files carry a variable-length, drifting
metadata preamble before the real header — never a hardcoded skip count), read its
schema, diff the two, and always persist what was just read as the new baseline.
**Baseline lookup happens before reading the current file, not after** — this is the
one control-flow change header-location detection required, since locating this
month's header needs last month's signature as an input, not just something to
compare against afterward.

```
config/partner_config.json      target: --market --partner-code --et --pattern --yymm
   (PartnerFilesConfig)                              │
        │                                            │
        ▼                                            ▼
┌────────────────────────────────────────────────────────────────┐
│                      partner_paths.py                            │
│  resolve_et_dir(root, market, partner_code, et)                    │  → normalize_root handles
│    -> {root}/{market}/{partner_code}/{et}, raises PartnerPathError │    local vs UNC roots — the
│    if missing                                                       │    only place separator
│  list_matching_files(et_dir, pattern, yymm)                        │    style is dealt with.
│    -> sorted glob matches; first is canonical for v1                │
└────────────────────────────────────────────────────────────────┘
        │  current file (first sorted match; the rest are noted, not silently dropped)
        ▼
┌────────────────────────────────────────────────────────────────┐
│              schema_baseline_manager.py + partner_paths.py        │
│  load_baseline(market, partner_code, et) — if found, this IS the   │
│    baseline; its .columns[i].name list IS the header token          │
│    signature the current file's header gets relocated against       │
│  else: walk_back_yymm(target_yymm, lookback) and try each prior     │
│    month's file via list_matching_files + read_partner_schema       │
│    (itself a COLD-START read — no signature exists yet either)      │
│    until one is found, or the walk is exhausted                     │
│    -> baseline_status: "existing_config" | "bootstrapped" |          │
│       "unavailable"                                                  │
└────────────────────────────────────────────────────────────────┘
        │  baseline (or None)
        ▼
┌────────────────────────────────────────────────────────────────┐
│                   core/preamble_detector.py                      │
│  detect_header(file, file_format, encoding_hint, baseline_tokens, │  → re-detects encoding
│    baseline_header_line_index, header_override)                    │    (BOM, then a validated
│    -> HeaderDetectionResult: encoding, delimiter, header_line_index │    hint, then charset_
│       (an OBSERVATION, never authoritative on the next run),        │    normalizer) and
│       header_tokens, outcome                                        │    delimiter fresh every
│  Four outcomes only:                                                │    call — both can drift
│    OK                 — header found where expected                 │    for a source between
│    PREAMBLE_DRIFT      — found, but moved; non-fatal, never a       │    months, never cached.
│                          schema-mismatch signal                     │
│    SCHEMA_MISMATCH     — baseline signature not found anywhere in   │
│                          the scan window -> hard stop               │
│    LOW_CONFIDENCE_STOP — cold start, structural fallback heuristic  │
│                          genuinely ambiguous -> stop, save nothing  │
│  (called via schema_readers.read_partner_schema, below — raises     │
│   HeaderNotFoundError/LowConfidenceHeaderError for the two stops)   │
└────────────────────────────────────────────────────────────────┘
        │  OK / PREAMBLE_DRIFT only — the other two raise before this point
        ▼
┌────────────────────────────────────────────────────────────────┐
│                      schema_readers.py                            │
│  read_partner_schema(file, market, partner_code, et, yymm,          │  → file_format comes from
│    file_format, encoding_hint, baseline_tokens, ...)                │    partner_config.resolve_
│    orchestrates detect_header above, then reads from the located    │    file_format — never
│    header line via profiler.py's skip_rows/skip_lines param         │    sniffed from extension.
│    -> (PartnerSchemaSnapshot, HeaderDetectionResult)                 │    Binary formats (SAS)
└────────────────────────────────────────────────────────────────┘      skip detection entirely.
        │
        ▼
┌────────────────────────────────────────────────────────────────┐
│                       schema_diff.py                              │
│  compare_schemas(baseline, current) -> PartnerSchemaDiff            │  → added/removed/rename-
│    (skipped entirely if no baseline was found)                      │    candidates/reordered/
│  tagged with preamble_drift_note when the header simply moved        │    type_changed — never
│    (from the detection above) — never treated as has_changes         │    a schema-change signal
└────────────────────────────────────────────────────────────────┘
        │
        ▼  (always — regardless of whether a diff was computed)
┌────────────────────────────────────────────────────────────────┐
│                  schema_baseline_manager.py                       │
│  save_baseline(current_snapshot)                                   │  → partner_baselines/
│  "the current read becomes the next baseline"                       │    <market>/<partner_code>/
└────────────────────────────────────────────────────────────────┘      <et>.json
        │
        ▼
┌───────────────────┐
│ partner_monitor.py  │   run_schema_check_report(...) -> writes diff.json (machine-readable)
│ "persist the result"│   + summary.txt (format_diff_summary, human-readable). On
│                      │   HeaderNotFoundError/LowConfidenceHeaderError, still writes an
│                      │   explanatory report (candidate lines, for the low-confidence
│                      │   case) before re-raising, rather than losing that detail.
└───────────────────┘
        │
        ▼
   reports/partner_schema/<output_dir>/diff.json, summary.txt   ← the single source of truth,
   same principle as SFVF's report_writer.generate_reports.
```

`partner_monitor.check_schema(...)` is the in-memory function that runs everything above except the final report-writing step; `run_schema_check_report(...)` wraps it and writes the two output files — the Schema Monitor's equivalent of `report_writer.generate_reports` for SFVF.

---

## 8. Module-by-module reference

### `core/partner_models.py` — the nouns

Pure Pydantic models, zero logic/I/O — same convention as `core/models.py`, kept in a separate file because this is a different domain (partner schema drift, not SFVF's validation-profile domain) that happens to reuse `DataType`.

| Model | What it represents |
|---|---|
| `PartnerFilesConfig` | Top-level settings: `partnerfiles_root`, `bootstrap_lookback_months`, `default_file_format`, `file_formats` (`"{market}/{partner_code}/{et}"` → format key), `encoding_hints` (same key → an encoding to prefer, validated rather than trusted), `header_overrides` (same key → `HeaderOverride`) |
| `HeaderOverride` | Explicit per-source header override, checked before `preamble_detector.py` runs at all: `header_line_index` (trust this physical line) or `header_tokens` (use this literal signature instead of whatever baseline is on disk) — `header_tokens` wins if both are set |
| `HeaderDetectionOutcome` | Enum: `OK` / `PREAMBLE_DRIFT` / `SCHEMA_MISMATCH` / `LOW_CONFIDENCE_STOP` — see §7 |
| `HeaderDetectionResult` | `preamble_detector.detect_header`'s full output: `encoding`, `file_format`, `delimiter`, `header_line_index` (an observation, never authoritative on the next run), `preamble_line_count` (informational alias), `header_tokens`, `confidence`, `candidate_lines` (populated for `LOW_CONFIDENCE_STOP`), `outcome`, `message` |
| `PartnerColumnSchema` | One column's structural shape: `name`, `order` (explicit index, unlike `ColumnMetadata`), `data_type`. Deliberately lean — no sample values, no length stats, since this gets persisted long-term and diffed |
| `PartnerSchemaSnapshot` | One schema read: `market`, `partner_code`, `et`, `captured_yymm`, `source_file_name`, `file_format`, `encoding`, `delimiter`, `preamble_line_count` (informational — the next run re-locates the header via this snapshot's `columns` token signature, not this number), `captured_at`, `columns` |
| `ColumnAdded` / `ColumnRemoved` | name/order/data_type of a column present in only one side of the diff |
| `ColumnRenameCandidate` | `previous_name` → `current_name` at a shared `order` + `data_type` — a candidate, never asserted |
| `ColumnReordered` | `name`, `previous_order`, `current_order` |
| `ColumnTypeChanged` | `name`, `previous_type`, `current_type` |
| `PartnerSchemaDiff` | The full structured diff: `market`/`partner_code`/`et`, `baseline_yymm`/`current_yymm`, `is_bootstrap_baseline`, `has_changes`, `preamble_drift_note` (set, never as a schema-change signal, when the header simply moved), and the five change lists above |
| `SchemaCheckResult` | `snapshot`, `baseline` (nullable), `diff` (nullable — `None` only when no baseline was ever found), `baseline_status`, `ignored_current_files`/`ignored_baseline_files` (other files a multi-match skipped, surfaced in `summary.txt`) |

### `core/partner_config.py` — config loading

Mirrors `profile_manager.load_profile`'s exists-check + `model_validate_json` pattern.

- `load_partner_config(path="config/partner_config.json") -> PartnerFilesConfig` — raises `PartnerConfigNotFoundError` if missing.
- `resolve_file_format(config, market, partner_code, et) -> str` — looks up `f"{market}/{partner_code}/{et}"` in `config.file_formats`, falls back to `config.default_file_format`.
- `resolve_encoding_hint(config, market, partner_code, et) -> str | None` — same key into `config.encoding_hints`; `None` if not configured (auto-detection then applies unhinted).
- `resolve_header_override(config, market, partner_code, et) -> HeaderOverride | None` — same key into `config.header_overrides`.

### `core/partner_paths.py` — the two genuinely new hard parts

Kept together because both exist purely to satisfy the spec's "same code, no modification" requirement — across local vs. UNC roots, and across month boundaries.

- **Path normalization:** `normalize_root(partnerfiles_root) -> PureWindowsPath` is the *only* place separator style is handled — it parses either `D:/SASData/Partnerfiles` (local, forward slashes) or `\\server\SASData\Partnerfiles` (UNC) deterministically, regardless of host OS. `resolve_et_dir(root, market, partner_code, et) -> Path` joins onto it (`{root}/{market}/{partner_code}/{et}`) and raises `PartnerPathError` if the resulting directory doesn't exist — kept deliberately distinct from "no files matched" (`NoMatchingFilesError`, in `partner_monitor.py`) so a dead network mount doesn't look identical to an empty month. `resolve_pattern(pattern, yymm)` substitutes the `YYMM` placeholder. `list_matching_files(et_dir, pattern, yymm)` returns sorted glob matches.
- **Month arithmetic:** `yymm_to_date` / `date_to_yymm` convert a `"2610"`-style token to/from a `datetime.date` (assumes `2000 + YY`). `decrement_yymm(yymm, months=1)` always goes through `dateutil.relativedelta` — never string or modulo math, because `2601 - 1 month` must produce `2512`, which naive arithmetic gets wrong. `walk_back_yymm(target_yymm, max_months)` yields `target-1, target-2, ..., target-max_months`, the exact sequence the bootstrap search walks.

### `core/preamble_detector.py` — header-location detection

The core design decision this module implements: never store "skip N lines" as truth.
Partner files carry a variable-length, drifting metadata preamble before the real
header — the header's **column-name token signature** (already persisted on every
`PartnerSchemaSnapshot.columns`, no parallel save mechanism needed) is what gets
matched against; the physical preamble line count is a derived, informational
observation, re-computed every run, never the thing being trusted.

- **`detect_header(file_path, file_format, encoding_hint=None, baseline_tokens=None, baseline_header_line_index=None, header_override=None, scan_window=40) -> HeaderDetectionResult`** — the one public entry point. `file_format` (`delimited`/`fixed_width`) is assumed already known via `partner_config.resolve_file_format`, not detected here.
  1. **Encoding** — BOM check first (UTF-16/UTF-8-SIG, unambiguous when present), else a per-source `encoding_hint` *only if it actually decodes the sample cleanly* (never trusted blindly — encoding can drift for a source between months), else `charset_normalizer`'s best guess. Lives on `profiler.detect_encoding` (extended in place with the BOM+hint logic) so SFVF and the Schema Monitor can't drift on what "the encoding" means.
  2. **Delimiter** (delimited format only — skipped for fixed-width, since format is already known) — `detect_delimiter` tests `;`/`\t`/`,`/`|` and picks whichever has the **longest contiguous run of consecutive lines sharing the same field count**, not the modal count over the whole scan window — deliberately, since a preamble block that outnumbers the real header+data lines would otherwise dominate the mode and pick the wrong (or no) delimiter. The "`;` for UTF-8 exports / TAB for UTF-16 exports" pattern is used only as a tiny tie-break bias, never a rule.
  3. **Locate header**, tokenizing each candidate line for matching purposes only (never the final column boundaries, which fixed-width still infers via the existing `infer_fixed_width_colspecs` once the header/data block start is known — delimited splits by the detected delimiter, fixed-width slices by colspecs inferred, via that same heuristic, over the whole scan window, since a naive whitespace-run split is too fragile when a column's internal gap is a single space in data rows but wide in the header):
     - **Primary** (a baseline's tokens were passed in): scores every non-blank line in the first `scan_window` lines by Jaccard overlap (`|intersection|/|union|`, order-insensitive — reordering is a separately detected, legitimate diff) against `baseline_tokens`. Best match above a threshold wins → `OK` (same physical line as `baseline_header_line_index`) or `PREAMBLE_DRIFT` (moved). Nothing clears the threshold anywhere in the window → `SCHEMA_MISMATCH`.
     - **Fallback** (cold start, no baseline yet): the first line whose token count equals the modal token count of the block below it, tokens non-numeric, columns type-consistent below (no ASCII/case assumptions — works for CJK/Cyrillic token sets). Exactly one such line → `OK`, persisted as the new baseline via the normal path. Zero or multiple plausible candidates → `LOW_CONFIDENCE_STOP`, returning the candidates for one human confirmation, nothing saved.
  4. **Explicit override** (`header_override`, from `partner_config.resolve_header_override`) is checked before any of the above and always wins: `header_line_index` skips detection entirely and trusts that physical line; `header_tokens` is used as the signature in place of whatever baseline is on disk.
- Threshold values (the Jaccard "found" cutoff, the cold-start unambiguity check) are starting defaults — reasonable, but not yet validated against real partner data (no real Big5/GB18030/UTF-16 samples exist in this repo); expect to tune them.
- "Preamble moved" and "columns changed" are never conflated — same principle as rename-candidates never being asserted, and `schema_diff.compare_schemas` being a different question from `validator.check_schema` (§9).

### `core/schema_readers.py` — pluggable schema reading via a formal interface

```python
class SchemaReader(ABC):
    @abstractmethod
    def read(self, file_path: Path, skip_rows: int = 0, encoding_hint: str | None = None) -> list[PartnerColumnSchema]: ...
```

Every format-specific reader implements this one-method interface; nothing outside this file ever branches on file format:

- `DelimitedSchemaReader` — `.read()` calls `core.profiler.profile_file(file_path, skip_rows=skip_rows, encoding_hint=encoding_hint)` and projects `(name, order, data_type)` off the result. Works now.
- `FixedWidthSchemaReader` — `.read()` calls `core.profiler.profile_fixed_width_file(file_path, skip_lines=skip_rows, encoding_hint=encoding_hint)`. Works now. (`profiler.py`'s `skip_rows`/`skip_lines` params default to `0`, so SFVF's own callers of these same functions are unaffected.)
- `SasSchemaReader` — `.read()` raises `NotImplementedError`. Needs `pyreadstat` and a real `.sas7bdat` sample to implement against (neither available yet — see the spec's Requirement 1 OPEN item). Filling this in is the *only* change required to add SAS support: implement `.read()`, nothing else in this file or downstream (`schema_diff.py`, `partner_monitor.py`) changes.

`_READERS: dict[str, SchemaReader]` maps a `file_format` string (`"delimited"`, `"fixed_width"`, `"sas7bdat"`) to a reader instance — keyed on that explicit string from `partner_config.resolve_file_format`, **never** on file extension, because the spec's own filename patterns (`YYMM.M*`, `YYMM.T*`) are partner-assigned feed-type codes, not real extensions; sniffing off them would be actively wrong.

`read_partner_schema(file_path, market, partner_code, et, captured_yymm, file_format, encoding_hint=None, baseline_tokens=None, baseline_header_line_index=None, header_override=None) -> tuple[PartnerSchemaSnapshot, HeaderDetectionResult]` is the module's one public entry point, and now the orchestrator for header-location detection, not just a dispatch-and-wrap:

- For **binary/non-line-based formats** (currently only `sas7bdat`), header-location detection doesn't apply — it calls the reader directly and lets `NotImplementedError` propagate untouched.
- For `delimited`/`fixed_width`, it calls `core.preamble_detector.detect_header(...)` first. On `HeaderDetectionOutcome.LOW_CONFIDENCE_STOP` it raises `LowConfidenceHeaderError`; on `SCHEMA_MISMATCH` it raises `HeaderNotFoundError` — both exceptions carry the full `HeaderDetectionResult` as `.result` (candidate lines included, for the low-confidence case) so a caller can still report exactly what happened rather than losing that detail to a bare exception. On `OK`/`PREAMBLE_DRIFT`, it calls the reader with `skip_rows=detection.header_line_index`, assembles the `PartnerSchemaSnapshot` (now carrying `partner_code`, `encoding`, `delimiter`, `preamble_line_count` from the detection), and returns `(snapshot, detection)` — the detection result is deliberately **not** persisted on the snapshot itself, since it describes this run's relationship to whatever baseline was passed in, which would be meaningless once this snapshot becomes tomorrow's baseline.
- `SchemaReadError` is still raised directly for an unregistered `file_format`, or wrapped around a `ProfilingError` from the underlying reader/detector (a genuinely unreadable file, as opposed to a located-but-mismatched header).

### `core/schema_diff.py` — the actual comparison logic

**Not a reuse of `validator.check_schema`** (see Part I §2's validator section) — that function is a pass/fail name-set gate with no notion of order, type, or rename. This is a different, purpose-built comparison.

- `compare_schemas(baseline, current) -> PartnerSchemaDiff` — matches columns by name between the two snapshots: a name present in both with a changed `order` → `ColumnReordered`; a changed `data_type` → `ColumnTypeChanged`; names only in `baseline` → candidates for `removed`; names only in `current` → candidates for `added`.
- `_find_rename_candidates(removed, added)` — before finalizing `added`/`removed`, checks whether a removed column and an added column share the exact same `order` index *and* the same `data_type`; if so, it's a `ColumnRenameCandidate` instead, and both are pulled out of their respective add/remove lists. Deliberately conservative — "same position" means *exact* order-index equality, not proximity, so an unrelated shift earlier in the file (which pushes every later column's order up or down by one) makes a real rename fall back to a plain add+remove rather than risk flagging the wrong pair. This matches the spec's explicit instruction to flag ambiguity rather than guess.
- `format_diff_summary(diff) -> str` — human-readable bullet-list rendering (the `summary.txt` content); prefixes with a note when `diff.is_bootstrap_baseline` is true, prefixes a `preamble_drift_note` (clearly labeled "not a schema change") when the header simply moved, and says plainly "No schema changes detected" when `diff.has_changes` is false.

### `core/schema_baseline_manager.py` — baseline persistence

Mirrors `core/profile_manager.py`'s save/load-by-key pattern (`write_text(model.model_dump_json(indent=2))` / `Model.model_validate_json(...)`), with one deliberate difference: **no version suffix**. Every schema read overwrites the baseline for its `{market}/{partner_code}/{et}` — per the spec's "every read becomes the next baseline" — so this is a single current value, not a version history.

- `baseline_path(baselines_dir, market, partner_code, et) -> Path` → `partner_baselines/<market>/<partner_code>/<et>.json`.
- `save_baseline(snapshot, baselines_dir)` / `load_baseline(market, partner_code, et, baselines_dir)` (raises `BaselineNotFoundError`) / `list_baselines(baselines_dir)` (sorted by market, then partner_code, then et; empty list if the directory doesn't exist yet).

### `core/partner_monitor.py` — the orchestrator

- **`check_schema(config, market, partner_code, et, pattern, target_yymm, baselines_dir) -> SchemaCheckResult`** — in-memory only, no report files. Resolves the target directory and current file (raises `NoMatchingFilesError` if the pattern matches nothing for `target_yymm`), **then tries `load_baseline` first** — on `BaselineNotFoundError`, walks backward via `walk_back_yymm` up to `config.bootstrap_lookback_months` times, reading the first prior month that has a matching file (itself via a cold-start `read_partner_schema` call, since no signature exists yet either). Only then reads the **current** file's schema, passing the baseline's column names (if any) as `baseline_tokens` and its `preamble_line_count` as `baseline_header_line_index` so `preamble_detector.detect_header` can relocate this month's header. Diffs (if a baseline was found either way) via `compare_schemas`, tagging `is_bootstrap_baseline` when relevant and `preamble_drift_note` when the detection outcome was `PREAMBLE_DRIFT`. **Always** calls `save_baseline(current_snapshot)` before returning, regardless of whether a baseline or diff exists — except when `read_partner_schema` raised `HeaderNotFoundError`/`LowConfidenceHeaderError`, which propagate out of `check_schema` uncaught (nothing gets saved).
- **`run_schema_check_report(...) -> dict[str, Path]`** — calls `check_schema` once, then writes `diff.json` (the `PartnerSchemaDiff` serialized, or the literal string `"null"` when no diff was computed) and `summary.txt` (via `format_diff_summary`, prefixed with notes for any skipped multi-matched files, or an explanatory "no baseline available" message) to `output_dir`. On `HeaderNotFoundError`/`LowConfidenceHeaderError`, it still writes `diff.json` (the `HeaderDetectionResult`) and a `summary.txt` explaining the outcome (including candidate lines, for the low-confidence case) **before re-raising** — a human needs this on disk, same as any other report in this repo; the exception still propagates so a CLI/UI caller's own error handling (and exit code) still fires. This is the function to call for the full flow — the Schema Monitor's equivalent of `report_writer.generate_reports`.

### `cli.py` — the Schema Monitor's subcommands

```bash
python cli.py partner-schema-check --market US --partner-code k031 --et UNP --pattern "YYMM.M*" --yymm 2610 \
    [--config config/partner_config.json] [--baselines-dir partner_baselines] [--output-dir reports/partner_schema]
python cli.py partner-list-baselines [--baselines-dir partner_baselines]
```

`cmd_partner_schema_check` loads the config, calls `run_schema_check_report`, prints the summary and output paths, then **reads `diff.json` back** (not a separate in-memory result — same "persisted file is the source of truth" principle as everywhere else in this repo) and calls `sys.exit(1)` if `has_changes` is true, so a scheduler/cron caller can alert on real drift without parsing stdout. It does **not** wrap the call in a `try`/`except` — a `HeaderNotFoundError`/`LowConfidenceHeaderError` (or any other exception) propagates via Python's default uncaught-exception behavior (traceback to stderr, exit code 1), deliberately not softened into a quieter exit path, since "the header genuinely couldn't be located" deserves the same loud failure as any other hard stop. `cmd_partner_list_baselines` just calls `list_baselines` and prints one line per snapshot (now including partner code and preamble line count).

### `app_schema_detector.py` — Gradio UI (presentation only, POC)

A separate Gradio entry point from `app.py`, on a different default port (`7861` vs. `7860`) so both can run side by side. Two tabs, same brevity principle as `app.py`'s `handle_*` functions:

1. **Schema Check** — collects `market`/`partner_code`/`et`/`pattern`/`target_yymm` (+ an "Advanced" accordion for `config_path`/`baselines_dir`/`output_dir`, pre-filled with each module's own `DEFAULT_*` constant) → `handle_schema_check` calls `load_partner_config` then `run_schema_check_report`, catching `PartnerConfigNotFoundError`/`PartnerPathError`/`NoMatchingFilesError`/`SchemaReadError`/`ValueError` into `gr.Error` (same pattern as `app.py`'s handlers), plus `HeaderNotFoundError`/`LowConfidenceHeaderError` into a more specific `gr.Error` message pointing at where the report (with candidate lines, for the low-confidence case) was written on disk → on success, reads `summary.txt`/`diff.json` back from disk to render (never holds a separate in-memory copy), plus offers both as downloads.
2. **Saved Baselines** — `handle_list_baselines` calls `schema_baseline_manager.list_baselines` directly and renders it as a table (market, partner code, et, captured YYMM, column count, format, preamble line count, source file).

No SFVF code is imported here, and nothing in `core/partner_monitor.py` (or anything it calls) imports `gradio` — the same decoupling proof `cli.py` provides for this feature.

---

## 9. Why this split exists

- **Config vs. path handling are deliberately separate modules** (`partner_config.py` vs `partner_paths.py`), even though both feed into the same flow. The spec explicitly wants "one helper used everywhere" for path building, distinct from "a small top-level settings file" for config — collapsing them would let ad hoc path string-building creep back in, which is exactly what the spec warns against.
- **The `SchemaReader` interface exists so adding a file format never touches comparison or persistence logic.** `schema_diff.py`, `schema_baseline_manager.py`, and `partner_monitor.py` all operate on `PartnerColumnSchema`/`PartnerSchemaSnapshot` only — none of them know or care which reader produced a snapshot. Implementing real SAS support later means writing `SasSchemaReader.read()` and nothing else.
- **`schema_diff.compare_schemas` is not built on `validator.check_schema`,** even though both compare column sets, because they answer different questions: `check_schema` is "can row-level validation proceed at all" (binary gate, name-set only); `compare_schemas` is "what exactly changed, structurally" (a full report, order/type/rename-aware). Forcing one into the other would have made both worse at their actual job.
- **The current snapshot is always persisted as the new baseline**, independent of whether a diff was computed — because the spec's model is "every read becomes the next comparison point," not "only save a baseline when something changed." (Exception: nothing is persisted when the header couldn't be located at all — `HeaderNotFoundError`/`LowConfidenceHeaderError` — since that's not a valid schema to save forward.)
- **`core/preamble_detector.py` matches against the baseline's column-name tokens, not a stored line number,** for the same reason `schema_diff.compare_schemas` is a separate module from `validator.check_schema`: a stored "skip N lines" count would rot the moment a partner's preamble drifts, exactly the way name-set-only schema checking can't answer "what changed, structurally." The signature is already persisted (it's just `PartnerSchemaSnapshot.columns`) — no parallel save mechanism was needed.

---

## 10. Calling it from plain Python (no CLI, no UI)

```python
from pathlib import Path
from core.partner_config import load_partner_config
from core.partner_monitor import check_schema, run_schema_check_report, NoMatchingFilesError
from core.partner_paths import PartnerPathError
from core.schema_readers import HeaderNotFoundError, LowConfidenceHeaderError

config = load_partner_config(Path("config/partner_config.json"))

try:
    result = check_schema(
        config, market="US", partner_code="k031", et="UNP", pattern="YYMM.M*", target_yymm="2610",
    )
except PartnerPathError as exc:
    raise SystemExit(f"Can't reach the partner directory: {exc}")
except NoMatchingFilesError as exc:
    raise SystemExit(f"Nothing to check: {exc}")
except LowConfidenceHeaderError as exc:
    raise SystemExit(f"Cold start, ambiguous — candidates: {exc.result.candidate_lines}")
except HeaderNotFoundError as exc:
    raise SystemExit(f"Header no longer matches the baseline: {exc.result.message}")

print(result.baseline_status)          # "existing_config" | "bootstrapped" | "unavailable"
if result.diff is not None:
    print(result.diff.has_changes)
    print(result.diff.preamble_drift_note)  # None unless the header simply moved
    for candidate in result.diff.rename_candidates:
        print(f"{candidate.previous_name} -> {candidate.current_name} (unconfirmed)")

# Or, if you also want diff.json + summary.txt written to disk:
paths = run_schema_check_report(
    config, market="US", partner_code="k031", et="UNP", pattern="YYMM.M*", target_yymm="2610",
    output_dir=Path("reports/partner_schema/us_k031_unp_2610"),
)
```

`check_schema` is the one to use for scripting/embedding (in-memory only); `run_schema_check_report` when you also want the two report files — same in-memory-vs-on-disk split as SFVF's `validate_file` vs `generate_reports` (§4). `LowConfidenceHeaderError`/`HeaderNotFoundError` come from `core.schema_readers`, not `core.partner_monitor` — they propagate up through `check_schema` unchanged.

---

## 11. Where the Schema Monitor's things live on disk

```
config/partner_config.json                            ← PartnerFilesConfig (partnerfiles_root, lookback,
                                                            formats, encoding_hints, header_overrides)
partner_baselines/<market>/<partner_code>/<et>.json    ← latest PartnerSchemaSnapshot, one file per
                                                            market/partner_code/et (overwritten each run)
reports/partner_schema/<output_dir>/
    diff.json                            ← PartnerSchemaDiff (or a HeaderDetectionResult on a hard
                                              stop), or "null" if no baseline was ever found
    summary.txt                          ← human-readable rendering of the same
```

`partner_baselines/<market>/<partner_code>/` and `reports/partner_schema/<output_dir>/` are created automatically (`Path.mkdir(parents=True, exist_ok=True)`), same as SFVF's `profiles/`/`reports/`.

---

## 12. Known limitations worth knowing before you extend this

**v1 simplifications — deliberate, not oversights:**
- **One `{market, partner_code, et}` triple per invocation.** No batch config listing multiple targets; a scheduler/cron job loops externally by calling the CLI once per target.
- **First-sorted-file-wins on a multi-file match.** If a pattern matches more than one file for the target month, the alphabetically-first is read; the others are now noted in `summary.txt` (`SchemaCheckResult.ignored_current_files`/`ignored_baseline_files`) rather than silently dropped, but still not validated for schema agreement.
- **Latest-baseline-only, no version history.** Each `save_baseline` overwrites the previous one — there's no way to ask "what did this schema look like 4 months ago" from the baseline store alone (only from re-reading the actual partner files, if they're still on disk).
- **Header-location confidence thresholds are starting defaults.** `core/preamble_detector.py`'s Jaccard "found" cutoff and cold-start unambiguity check are reasonable but not yet validated against real partner data (no real Big5/GB18030/UTF-16 samples exist in this repo) — expect to tune them once run against actual files.

**Other things worth knowing:**
- **Type inference runs on whatever rows are in that month's file** — same `profile_column` logic SFVF uses, so a column that's usually one type could coincidentally look like another in a small/unusual sample and produce a false `ColumnTypeChanged` entry. Not specially guarded against; treat an isolated type-change diff with the same skepticism SFVF's own docs apply to date-format ambiguity.
- **`PartnerPathError` vs. `NoMatchingFilesError` vs. `SchemaReadError` vs. `HeaderNotFoundError` vs. `LowConfidenceHeaderError`** are five distinct failure modes, deliberately not collapsed: an unreachable directory (bad root, dead network mount, typo'd market/partner_code/et), an empty month (directory reachable, nothing matched the pattern), an unreadable/misconfigured file format, a baseline signature that no longer matches anywhere (real drift, or an unreadable file), and a cold-start read too ambiguous to trust, respectively. The last two exist specifically so "the preamble moved" (harmless) is never confused with "the columns changed" (real drift) or "I genuinely can't tell yet" (needs a human) — see `core/preamble_detector.py`.
- **The SAS reader is a stub, not a partial implementation.** `SasSchemaReader.read()` always raises `NotImplementedError` — there is currently no partial SAS support to accidentally rely on. Header-location detection doesn't apply to it either (binary metadata, not line-based) — `read_partner_schema` skips straight to the reader for any non-line-based format.

**Requirement 3 (AI-assisted quick fix) is not built.** `PartnerSchemaDiff.rename_candidates` is the extension seam a future implementation would consume directly — proposing a mapping for human approval. Per the spec, any such feature must never overwrite the original partner file (write to a copy or a mapping/normalization config only), must show a dry-run diff before any write, and requires explicit human confirmation — AI proposes, a human approves, never autonomous mutation.
