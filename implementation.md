# Smart File Validation Framework (SFVF) — Implementation Plan

**Document:** IMPLEMENTATION.md
**Source of truth for scope/rules:** [requirements.md](requirements.md)

Status legend: `[ ]` not started · `[~]` in progress · `[x]` done

---

## Guiding Decisions (locked in)

* **Data processing library:** pandas only for the POC. polars is deferred — revisit in a future version only if profiling shows pandas is a real bottleneck on large files.
* **UI/Backend decoupling:** Gradio (`app.py`) contains zero business logic. All profiling/validation/report logic lives in `src/` and must be callable headlessly via `cli.py` or pytest, with no Gradio import. Backend functions persist outputs to disk (`profiles/`, `reports/`); Gradio triggers a backend call, then reads back the persisted file to render a capped preview (e.g. first 100–500 rows). Preview and downloadable file are always the same artifact.
* **Format rollout order:** CSV first, end-to-end through every step below. Only after CSV works do we extend to pipe/tab/other delimited formats (mechanically similar). Fixed-width and JSON are a deliberate second pass — they have real structural differences (see Edge Cases & Known Gaps in requirements.md).
* **Validation execution behavior:** all configured rules on a cell are evaluated; all failures are recorded (no short-circuit on first failure). Schema (column count/order) is checked before row-level validation begins.

---

## Step 0 — Project Scaffolding

`[x]` Create folder structure: `src/`, `tests/`, `profiles/`, `reports/`, `logs/`, `sample_files/`, `config/`. (`app.py`/`cli.py` deferred to the steps that need them.)

Acceptance: folders exist; empty `__init__.py` where needed; project importable as a package. — **Done.** Python 3.12 venv (`.venv/`) created since system default `python` resolved to 3.11; `requirements.txt` added.

---

## Step 1 — `models.py`

`[x]` Define data models (Pydantic/dataclass), no behavior:
* File metadata (name, extension, file type, encoding, delimiter, quote char, escape char, header exists, column count, sample record count)
* Column metadata (name, data type, max/min/avg length, nullable, sample values, leading zero flag, numeric flag, possible date format)
* Validation rule models (mandatory, length, data type, date, prefix, suffix, contains, character class, regex, allowed values, unique)
* JSON profile schema (profile name, version, description, file type, delimiter, header info, column metadata, validation rules, created date)

Acceptance: models import cleanly with no Gradio/pandas dependency where avoidable; a profile object can be constructed and serialized to JSON and back. — **Done.** `src/models.py` implemented with `FileType`/`DataType` enums, `FileMetadata`, `ColumnMetadata`, per-rule models (`LengthRule`, `DateRule`, `PrefixRule`, `SuffixRule`, `ContainsRule`, `CharacterClassRule`, `RegexRule`, `AllowedValuesRule`), `ColumnValidationRules`, `ColumnProfile`, `UniqueConstraint`, and top-level `ValidationProfile`. Verified by `tests/test_models.py` (construction + JSON round-trip) — `pytest tests/test_models.py` passes 2/2 under the Python 3.12 venv.

---

## Step 2 — `profiler.py`

`[x]` Auto-detect file metadata from a sample CSV (encoding via charset-normalizer, delimiter/quote via `csv.Sniffer`, header detection).
`[x]` Auto-detect column metadata per column (datatype, lengths, nullable, sample values, leading zero, numeric, possible date format).
`[x]` Handle malformed/corrupt sample files with a clear error instead of crashing (Edge Cases).

Acceptance: running the profiler on a sample CSV via `cli.py` (no Gradio) returns a populated metadata model; tested against at least 2–3 varied sample files. — **Done.** `src/profiler.py` implemented (`profile_file`, `profile_column`, `ProfilingError`). Verified with `tests/test_profiler.py` against `sample_files/customers_sample.csv` (leading-zero string ID, nullable date column, decimal, boolean, allowed-values-style string) plus error-path tests for a missing file and an empty file. Full suite: `pytest tests/` → 9/9 passed.
Known limitation carried into Edge Cases: escape-char detection is not implemented (`csv.Sniffer` doesn't reliably infer it) — defaults to `None`; revisit if a real sample needs it. Date-format ambiguity (e.g. dd/MM vs MM/dd) is resolved by first-match-wins order, not statistical inference.

---

## Step 3 — `json_generator.py` + `profile_manager.py`

`[x]` Build a JSON profile from profiler output + user-selected validation rules.
`[x]` Save profile to `profiles/<name>_v<version>.json`.
`[x]` List / load / delete / clone profiles.

Acceptance: a profile can be created, saved, reloaded, cloned, and deleted entirely from plain Python, independent of Gradio. — **Done.** `src/json_generator.py` (`build_profile`) assembles a `ValidationProfile` from profiler output + a `column_rules` dict. `src/profile_manager.py` implements `save_profile`, `load_profile`, `list_profiles`, `delete_profile`, `clone_profile`, and `ProfileNotFoundError`. Verified by `tests/test_json_generator.py` and `tests/test_profile_manager.py` (round-trip, listing, missing-dir, delete, clone). Full suite: `pytest tests/` → 16/16 passed.

---

## Step 4 — `validator.py`

`[x]` Load a JSON profile and an incoming file.
`[x]` Schema check: detect column count/order mismatch before row validation; report clearly (missing/unexpected columns).
`[x]` Row-level validation against all configured rules per column (mandatory, length, datatype, date, prefix, suffix, contains, character class, regex, allowed values, unique/duplicate detection).
`[x]` Collect all rule failures per cell (no short-circuit); continue validation even if errors occur.
`[x]` Produce summary statistics (total/passed/failed/success %/execution time) and error details (row, column, value, validation type, message) in memory.

Acceptance: validating a sample file against a profile via `cli.py` produces correct summary stats and error details, verified against a hand-checked sample with known-bad rows. — **Done.** `src/validator.py` implements `validate_file`, `validate_cell`, `check_schema`, `_check_unique_constraints`, and `SchemaMismatchError`. Added `ValidationErrorDetail` / `ValidationSummary` / `ValidationResult` to `src/models.py`. Shared primitives (`is_int`/`is_float`/`parse_date`/etc.) factored out of `profiler.py` into `src/utils.py` to avoid duplicating them in the validator.

Verified against `sample_files/orders_validation_sample.csv` — a 7-row file with one fully-valid row and 6 deliberately broken rows (short Customer_ID, invalid Status, missing Order_ID, non-numeric Amount, invalid Country_Code, and a duplicate Order_ID pair). All error counts/rows/columns were hand-computed first, then asserted — every assertion passed on first run. Also verified `SchemaMismatchError` is raised for a missing column and for an unexpected extra column (Edge Cases: Schema Drift). Full suite: `pytest tests/` → 25/25 passed.

Decision recorded (resolves the open question in Edge Cases → Schema Drift): schema mismatch **fails the entire file**, not just the affected rows — chosen because partial validation on a mismatched schema risks silently validating misaligned data.

**Bug fix (found via real usage, not by pytest):** user reported a DATE column producing two error rows (`Datatype` + `Date`) for the same bad value, and traced it to a date format (`dd-MM-yyyy`, dash-separated) that wasn't in `DATE_FORMATS` at all — only `dd/MM/yyyy` (slash) was supported, so even explicitly configuring `dd-MM-yyyy` in a profile would have silently never matched. Fixed both:
1. `src/utils.py` `DATE_FORMATS` gained `dd-MM-yyyy` and `MM-dd-yyyy` (dash variants of the existing slash formats). `requirements.md`'s Date Validation section updated to match.
2. `validate_cell` in `src/validator.py` now skips the generic Datatype check for a column when a more specific Date rule is also configured, instead of running both and reporting the same bad value twice.

Covered by three new tests in `tests/test_validator.py` (single error when both checks would apply, dash-format date accepted, Datatype check still fires when there's no Date rule). Full suite: `pytest tests/` → 37/37 passed.

**Follow-up: expanded date format catalog.** User asked (a) how to accept multiple valid formats on one column, and (b) to broaden the supported format list. (a) already worked with no code change — `DateRule.formats` is a list, and a value matching *any* listed format is accepted (e.g. `["dd/MM/yyyy", "dd-MM-yyyy"]` accepts both `15/01/2024` and `15-01-2024`); confirmed by `test_parse_date_multiple_formats_accepts_either` in `tests/test_utils.py`. (b) added three groups to `src/utils.py`: dotted separators (`dd.MM.yyyy`, `MM.dd.yyyy`, `yyyy.MM.dd`), year-first slash (`yyyy/MM/dd`), and month-name formats (`dd-MMM-yyyy`, `dd MMM yyyy`, `MMM dd, yyyy`). Month-name formats are parsed with a fixed English abbreviation table rather than `strptime`'s locale-dependent `%b`, so behavior doesn't silently change based on the OS locale of whatever machine runs the app. `requirements.md`'s Date Validation section updated with the full catalog and ambiguity-resolution notes. Covered by 8 new tests in `tests/test_utils.py`. Full suite: `pytest tests/` → 45/45 passed.

**Follow-up: profiler was baking meaningless trailing blank columns into profiles.** User added a column to a real test file and got a schema-mismatch error listing 5 missing `Unnamed: 11`..`Unnamed: 15` columns they'd never heard of. Root cause: their original sample file had 5 stray trailing commas (a common Excel/export artifact), and the profiler treated those blank-header, blank-data columns as real schema columns — so any file that didn't reproduce that exact same stray-comma pattern would trip a mismatch, independent of any real change. Fixed in `src/profiler.py`: `profile_file` now drops any column whose name matches pandas' auto-generated `Unnamed: <n>` pattern **and** has zero non-empty sample values; a blank-header column that actually contains data is kept (it might be a real field just missing a header). `FileMetadata.column_count` now reflects the post-filter count. Also improved `SchemaMismatchError`'s message in `src/validator.py` to state expected-vs-actual column counts and explicitly list missing/unexpected columns with labels, plus a one-line explanation of the fail-whole-file design choice — the old message was technically correct but gave no context for diagnosing *why*. Covered by 2 new profiler tests (drops blank-only Unnamed column; keeps an Unnamed column that has real data) and an updated validator test asserting the new message content. Full suite: `pytest tests/` → 47/47 passed.

Note: this fix is forward-looking only — it changes what *new* profiling runs produce. It does not retroactively fix already-saved profiles (`profile1`, `profile_test`, etc.) that were built before this fix and may still contain baked-in `Unnamed: N` columns; those need to be re-profiled from a clean sample or hand-edited.

---

## Step 5 — Report Writer

`[x]` Persist Error Report (row, column, actual value, rule, message) to `reports/`.
`[x]` Persist Passed Records to `reports/`.
`[x]` Persist Validation Summary Report (profile used, time, counts, error distribution) to `reports/`.

Acceptance: all three reports are written as real files on disk after a headless validation run, with no Gradio involved. — **Done.** `src/report_writer.py` implements `generate_reports` (+ `write_error_report`, `write_passed_records`, `write_summary_report`). Refactored `validator.py` to split `load_file_for_profile` (read + schema-align, raises `SchemaMismatchError`) from `validate_dataframe` (pure rule evaluation) so the report writer loads the file once and reuses the same validation logic — no duplicated CSV-reading code, no double validation pass.

Verified with `tests/test_report_writer.py` against the same 7-row `orders_validation_sample.csv` used in Step 4: error_report.csv has the expected 7 error rows with correct columns, passed_records.csv contains exactly the 1 fully-valid row, and summary_report.json's counts/error_distribution match the validator's in-memory result exactly. Full suite: `pytest tests/` → 29/29 passed.

---

## Step 6 — `app.py` (Gradio)

`[x]` Screen 1 — Profile Creator: upload sample → call profiler → display detected metadata → collect rule config → call profile_manager/json_generator to save.
`[x]` Screen 2 — Profile Management: list/load/delete/clone/download profiles (table view). (Edit-in-place not built — clone-then-resave covers the POC need; editing would require re-rendering the rule table from an existing profile's rules, deferred as a small follow-up if needed.)
`[x]` Screen 3 — File Validation: select profile from dropdown → upload file → call validator → read back persisted reports → show capped preview + summary cards/tables → download buttons.

Acceptance: every event handler in `app.py` only collects inputs, calls a backend function, and renders persisted output — no parsing/validation/rule logic inside `app.py`. — **Done.**

Full rule editor implemented as a single wide editable `gr.Dataframe` (one row per column, one column per rule field) rather than per-column dynamic widgets — Gradio can't cleanly render a variable number of components, so `src/json_generator.py` gained `build_rule_table` (metadata → editable table with sensible defaults) and `parse_rule_table` (edited table → `ColumnValidationRules` per column), plus `parse_unique_constraints` for the unique-keys textbox. `src/profile_manager.py` gained `list_profiles_with_paths` so the UI can map a dropdown choice back to its file path for load/delete/clone.

Added `cli.py` (`profile` / `validate` / `list-profiles` subcommands) as the headless proof required by the Architecture Principle — smoke-tested directly: profiled `sample_files/customers_sample.csv`, saved a profile, validated the same file against it, and got correct summary output, all with zero Gradio involvement.

**Browser-verified** (Playwright driving real Chromium against the running app, headless `chromium-cli` wasn't available so a small driver script was used instead): full Screen 1 → 2 → 3 workflow — upload sample, detect metadata, edit/save rules as a profile, see it listed in Profile Management, load its JSON, then select it in File Validation, upload a file, and see the summary/error/passed-records tables and three download links all populate correctly. No browser console errors.

Two real bugs caught and fixed by this browser pass (not caught by pytest, since pytest never reads the preview through pandas' default-inference path):
1. Validation summary's `error_distribution` dict rendered as `[object Object]` — fixed by reading the summary JSON manually and building a clean Field/Value table instead of `pd.read_json(..., typ="series")`.
2. Passed-records preview stripped leading zeros from `Customer_ID` (e.g. `0001234567` → `1234567`) — fixed by reading the preview CSVs with `dtype=str, keep_default_na=False, na_filter=False`, matching how the rest of the backend reads files. The underlying downloaded CSV was always correct; only the on-screen preview was wrong.

Full suite after these fixes: `pytest tests/` → 34/34 passed.

---

## Step 7 — Format Rollout (after Steps 1–6 work for CSV)

`[x]` Extend profiler/validator to delimited / pipe-delimited / tab-delimited files.
`[x]` Extend to Fixed Width files (manual column boundary adjustment if auto-detection is unreliable).
`[x]` Extend to JSON (flat array-of-objects only, per Edge Cases scope).

Acceptance: each of the three new shapes can be profiled, saved as a profile, and validated end-to-end through both `cli.py` and the live `app.py` UI, with reports identical in structure to the CSV case. — **Done.**

**FileType tagging.** `profile_file` no longer hardcodes `FileType.CSV`. A new `_infer_delimited_file_type(delimiter)` maps `,`→`CSV`, `|`→`PIPE_DELIMITED`, `\t`→`TAB_DELIMITED`, anything else→`DELIMITED`. The underlying read path was already delimiter-agnostic (via `csv.Sniffer`); this only fixes the *label* persisted in the profile. Covered by `test_profile_file_detects_pipe_delimited_file_type` / `..._tab_delimited_file_type`.

**Fixed Width.** `infer_fixed_width_colspecs` uses a whitespace-gap heuristic over sampled lines (a character position is a "gap" only if blank — or past line length — in *every* sampled line); contiguous non-gap runs become `[start, end)` colspecs. `profile_fixed_width_file` reads raw lines, infers colspecs, then loads via `pd.read_fwf(..., colspecs=colspecs, dtype=str)` and reuses `profile_column` for type inference, returning the colspecs alongside metadata. Colspecs are persisted on both `FileMetadata` and `ValidationProfile` so validation reuses the exact boundaries inferred at profiling time — it never re-infers at validation time (re-inferring against a different file could silently produce different boundaries). The UI exposes the auto-detected colspecs in an editable "Column Positions" textbox (`colspecs_to_text`/`parse_colspecs_text` round-trip), giving a manual-override escape hatch per Edge Cases.

Known, explicitly-documented limitation (not fixed, by design — same treatment as date-format ambiguity in Step 4): the gap heuristic false-splits a single logical column when a value's internal space happens to align at the same character position across every sampled row (e.g. multi-word names in a fixed-width name field). Demonstrated directly by `test_infer_fixed_width_colspecs_false_split_on_multi_word_value` rather than hidden. This is exactly the caveat already called out under Edge Cases → Fixed-Width Column Detection in requirements.md; the manual-override textbox is the mitigation.

**JSON.** Scope held to flat array-of-objects per Edge Cases: `load_json_records` rejects non-list top-level values, empty arrays, and non-dict elements with a clear `ProfilingError`. `json_value_to_str` rejects nested dict/list cell values (also `ProfilingError`) rather than silently stringifying them, since flattening nested JSON is out of scope for this POC. `None` → empty string (treated as missing, consistent with CSV's empty-string-as-missing convention); native booleans → lowercase `"true"`/`"false"` strings, so the rest of the pipeline (which is entirely string-based) doesn't need a JSON-specific code path downstream of loading.

**Validator dispatch.** `load_file_for_profile` is now a three-way dispatcher (`_load_delimited_dataframe` / `_load_fixed_width_dataframe` / `_load_json_dataframe`) keyed on `profile.file_type`, all funneling into the same `validate_dataframe`/`check_schema` used since Step 4. Confirms the Step 5 decision to split "load" from "validate" paid off — `report_writer.py` needed zero changes to support the two new formats.

**App.py UI.** Screen 1 gained a `file_type_input` dropdown (Delimited / Fixed Width / JSON), a `header_exists_input` checkbox (Fixed Width only), and the colspecs textbox described above; upload `file_types` broadened to `.csv`/`.txt`/`.json` on both Screen 1 and Screen 3.

**Browser-verified** (Playwright, same driver pattern as Step 6 — `wait_until="load"` not `networkidle`; label-scoped XPath for file inputs; page reload between independent format runs since Gradio's `gr.File` widget hides its original upload label once a file is loaded, breaking the label-scoped locator on a second use within the same page). Full Screen 1 → 3 flow exercised for both new formats: uploaded a fixed-width sample, confirmed colspecs auto-populated (`0-10,11-20,22-29`) and the profile saved; uploaded a JSON sample, confirmed the profile saved with no colspecs; validated a fixed-width file and a JSON file against their respective saved profiles and confirmed the summary/error/passed tables rendered.

**Bug caught and fixed by this browser pass:** `error_distribution_by_column` (a field added alongside the paused dashboard work) rendered as `[object Object]` in the summary table — the same dict-rendering issue fixed for `error_distribution` in Step 6 was never extended to this newer field. Fixed in `app.py`'s `handle_validate_file` by `json.dumps`-ing it the same way before building the Field/Value table.

Full suite after Step 7: `pytest tests/` → 68/68 passed.

---

## Step 7.1 — Layout Definition CSV (post-Step-7 follow-up)

`[x]` Optional upload to supply real column names for a headerless delimited file (no way to recover real names from `csv.Sniffer` alone).
`[x]` Optional upload to supply/override column boundaries + names for a fixed-width file (scales better than typing `start-end` pairs by hand, and the same mechanism doubles as the fix for the Fixed-Width false-split limitation).

User's framing: "if there is a file that will not have headers... maybe there should be a mechanism to upload the metadata, the column names of that file" — i.e. a small companion file describing column layout, uploaded alongside the sample, rather than the user typing names/positions into widgets one at a time.

**Format.** A single CSV: `column_name[,start,end]`. `start`/`end` are optional (when both are present, `end` is exclusive — same `[start, end)` convention as the existing colspecs textbox/`colspecs_to_text`). One mechanism serves both cases: a headerless-delimited layout omits `start`/`end` and just supplies names; a fixed-width layout supplies all three.

**Parsing (`src/json_generator.py`):**
* `parse_layout_definition(file_path) -> (column_names, colspecs | None)` — requires a `column_name` column, rejects blank names, returns `colspecs=None` unless both `start` and `end` columns are present, raises `ValueError` (not `ProfilingError`, since this isn't the *sample* file) with a clear message for any of: missing `column_name` column, blank name, non-integer `start`/`end`.
* `apply_column_layout(columns_metadata, column_names) -> list[ColumnMetadata]` — pure positional rename. Raises `ValueError` on a count mismatch (renaming positionally past a count mismatch would silently misalign columns, the same reasoning as `check_schema`'s fail-whole-file design in Step 4).

**Design correction caught before shipping:** the first cut of `apply_column_layout` accepted a `colspecs` override and just patched it onto the already-detected metadata. That's wrong for fixed-width — correcting a false split changes the *column count* (e.g. a falsely-split `NAME`/`Unnamed: 2` pair becomes one `NAME` column), so the already-profiled `columns_metadata` has the wrong shape entirely; renaming it positionally would silently misalign data. Fixed by adding `profiler.profile_fixed_width_file_from_colspecs(file_path, colspecs, header_exists)` — a sibling to `profile_fixed_width_file` (both now share a `_profile_fixed_width_with_colspecs` helper) that re-reads the sample with the *given* boundaries instead of inferring them, producing correctly-shaped metadata before any renaming happens. `apply_column_layout` itself no longer touches colspecs at all — it only renames.

**Wiring:** `app.py` Screen 1 gained a `layout_file_input` (`gr.File`, optional, `.csv`). `handle_detect_metadata` and `cli.py`'s `cmd_profile` (`--layout-file`) both: profile the sample normally first, then if a layout file is given — re-profile via `profile_fixed_width_file_from_colspecs` when the layout supplies `start`/`end` *and* the file type is Fixed Width, then call `apply_column_layout` to rename. For a headerless delimited layout (no `start`/`end`), this just renames the already-correctly-shaped columns.

**Demo/test fixtures added** (`sample_files/`): `orders_headerless_sample.csv` (genuinely headerless — confirmed `csv.Sniffer` detects `header_exists=False` and assigns `column_1..column_5`) + `orders_headerless_layout.csv` (names only). `customers_fixed_width_multiword_sample.txt` (multi-word names chosen so the false-split actually reproduces through the real `profile_fixed_width_file` entry point, not just the in-memory heuristic unit test — confirmed it splits `NAME` into `NAME`/`Unnamed: 2`) + `customers_fixed_width_multiword_layout.csv` (corrected `start`/`end` that collapses it back to one `NAME` column).

Covered by 7 new tests in `tests/test_rule_table.py` (parser happy paths, missing-column-name-header, blank-name, non-integer positions, rename happy path, count-mismatch) and 2 new tests in `tests/test_profiler.py` (false-split reproduces via the real sample file; `profile_fixed_width_file_from_colspecs` corrects it). Full suite: `pytest tests/` → 77/77 passed.

**Browser-verified** (same Playwright pattern as Step 7): uploaded the headerless CSV + its name-only layout in Screen 1, confirmed the Column Metadata table showed real names (`Order_ID`, `Customer_ID`, `Status`, `Amount`, `Country_Code`) instead of placeholders, saved, then validated the same file against the saved profile and got a clean summary. Repeated for the fixed-width multi-word case: uploaded the sample + corrective layout, confirmed the Column Positions textbox updated to the corrected boundaries (`0-10,11-21,22-29`) and the Column Metadata table showed `NAME` as one column with full two-word values (`John Doe`, `Jane Smith`, `Mary Wong`) rather than split in two, saved, then validated successfully.

---

## Step 8 — Polish (time permitting)

`[ ]` Dashboard summary cards (Total/Passed/Failed/Success Rate/Execution Time).
`[ ]` Optional charts (error distribution, top columns with errors, passed vs failed) via plotly — only if it doesn't add significant complexity; otherwise keep cards + tables.
`[ ]` Logging via loguru across backend modules.
`[ ]` Basic pytest coverage for models/profiler/validator.

---

## How this file is maintained

Each checkbox above is updated to `[x]` immediately when that piece is implemented and verified (not when merely started). This file is the running status tracker referenced alongside [requirements.md](requirements.md); it does not duplicate the rule catalog or edge cases already documented there.
