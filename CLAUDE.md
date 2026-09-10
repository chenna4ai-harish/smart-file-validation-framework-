# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

This repo holds two things:

1. **Smart File Validation Framework (SFVF)** — a metadata-driven POC that profiles a sample file (CSV/delimited/pipe/tab/fixed-width/JSON), lets a user attach per-column validation rules, saves the result as a reusable JSON profile, and validates future files against that profile with zero code changes.
2. **PartnerFiles Schema Monitor** — watches partner-submitted files (by `MARKET`/`ET`/filename pattern) for schema drift: reads a file's current column structure, compares it to a saved baseline (bootstrapping one from a prior month if none exists), and reports what changed (added/removed/renamed-candidate/reordered columns, type changes).

Both live under the same `core/` package and follow the same architecture principle (see below). `app.py` (Gradio) is a demo/dev harness only.

Companion docs worth reading before non-trivial changes:
- `TECHNICAL_DOCUMENTATION.md` — execution-flow walkthrough and module-by-module reference for **both** features (Part I: SFVF, Part II: PartnerFiles Schema Monitor), fully up to date with the `core/` package name. Read this first if tracing how a file moves through either system.
- `requirements.md` — SFVF's full rule catalog, edge cases, and design-decision reasoning (schema-mismatch behavior, fixed-width limitations, JSON scope). Predates the `core/` rename — its `src/` paths mean `core/`.
- `implementation.md` — SFVF's running build log per step (useful history, not just status). Also predates the `core/` rename.
- `partnerfiles_schema_monitor_spec.md` — PartnerFiles Schema Monitor's requirements spec, including OPEN items not yet resolved (e.g. real SAS reading).

## Commands

No venv is currently checked out (`.venv/` is gitignored). Python 3.12 is required; on this machine it's at `C:\Users\91917\AppData\Local\Programs\Python\Python312\python.exe` (system `python`/`python3` resolve to other versions). Create a venv before doing any work:

```powershell
& "C:\Users\91917\AppData\Local\Programs\Python\Python312\python.exe" -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

Run tests (from repo root, after activating or using the venv's python directly):

```powershell
.venv\Scripts\python.exe -m pytest tests/                       # full suite
.venv\Scripts\python.exe -m pytest tests/test_validator.py -v   # one module
.venv\Scripts\python.exe -m pytest tests/test_validator.py::test_name -v  # one test
```

Run the Gradio demo app:

```powershell
.venv\Scripts\python.exe app.py
```

Run the CLI (proves the backend has zero UI coupling — use this to sanity-check backend changes without the UI):

```powershell
# SFVF
.venv\Scripts\python.exe cli.py profile sample_files/customers_sample.csv my_profile --file-type delimited
.venv\Scripts\python.exe cli.py validate profiles/my_profile_v1.0.json incoming.csv --output-dir reports/run1
.venv\Scripts\python.exe cli.py list-profiles

# PartnerFiles Schema Monitor
.venv\Scripts\python.exe cli.py partner-schema-check --market US --et UNP --pattern "YYMM.M*" --yymm 2610
.venv\Scripts\python.exe cli.py partner-list-baselines
```

There is no lint/format tooling configured in this repo (no ruff/black/flake8 config) — don't invent one unasked.

## Architecture

**UI is demo-only, never where logic lives.** `app.py` (Gradio) is a demo/dev harness with **zero business logic** — every button click does exactly three things: collect inputs → call a function in `core/` → render what that function returned or persisted to disk. `cli.py` calls the *same* `core/` functions. Nothing in `core/` imports `gradio`. A future production UI would import the same `core/` package — if a UI needs new behavior, add it to `core/` and call it from there; never inline it in `app.py`.

**Persisted files are the single source of truth.** Backend functions write their output to disk (`profiles/*.json`, `reports/<dir>/*.csv,*.json`, `partner_baselines/<market>/<et>.json`); the UI/CLI never holds a separate in-memory copy of what gets downloaded — it reads the just-written files back to build previews/output. Preserve this when touching `report_writer.py`, `partner_monitor.py`, or `app.py`'s preview code.

**Never mutate a source file you're monitoring/validating.** Neither SFVF nor the Schema Monitor ever writes to an incoming/partner file — only to profiles, reports, and baselines. This matters more once a future "quick fix" feature exists (see Req 3 below): any fix must go to a copy or a mapping config, never the original.

### SFVF — two flows, and the modules behind them

**Flow A — Profile Creation:** sample file → `profiler.py` (`profile_file` / `profile_fixed_width_file` / `profile_json_file` → `(FileMetadata, list[ColumnMetadata])`) → caller attaches rules per column → `json_generator.build_profile(...)` assembles a `ValidationProfile` → `profile_manager.save_profile(...)` writes `profiles/<name>_v<version>.json`.

**Flow B — File Validation:** saved profile + incoming file → `validator.load_file_for_profile` (dispatches on `profile.file_type` to a delimited/fixed-width/JSON loader, aligns columns to the profile, raises `SchemaMismatchError` on any mismatch — **whole file fails, by design**, never partial validation) → `validator.validate_dataframe` (evaluates every rule on every cell, no short-circuiting, plus cross-row uniqueness checks) → `report_writer.generate_reports(...)` writes `error_report.csv`, `passed_records.csv`, `summary_report.json` to `reports/<dir>/`.

`report_writer.generate_reports` is the one function that ties Flow B together end-to-end — reach for it, not the `validate_file` convenience wrapper, whenever you also need the report files on disk.

#### SFVF module map (`core/`)

- **`models.py`** — pure Pydantic models, zero logic/I/O. `FileType`, `DataType` enums; `FileMetadata`, `ColumnMetadata` (profiler output); one model per rule type (all fields optional, `None` = "not configured"); `ColumnValidationRules`, `ColumnProfile`, `ValidationProfile` (the complete saved thing); `ValidationErrorDetail`/`ValidationSummary`/`ValidationResult` are validator output.
- **`utils.py`** — shared primitives used by both `profiler.py` and `validator.py` so they can't drift on what "a valid date" means. `DATE_FORMATS`/`MONTH_NAME_DATE_FORMATS` catalog, `parse_date` (first-match-wins, day-first before month-first), `detect_date_format`. Month-name parsing uses a fixed English abbreviation table, not locale-dependent `strptime`, deliberately.
- **`profiler.py`** — "what does this file look like?" Three entry points (`profile_file`, `profile_fixed_width_file`, `profile_json_file`) plus `profile_fixed_width_file_from_colspecs` (re-reads with caller-supplied boundaries, used by the Layout Definition CSV feature). Shared per-column logic in `profile_column`. Raises `ProfilingError`. Drops trailing `Unnamed: N` columns with no data.
- **`json_generator.py`** — `build_profile(...)` (the function to call when scripting profile creation) plus Gradio-only rule-table conversion (`build_rule_table`/`parse_rule_table` — skip when scripting), `parse_unique_constraints`, `colspecs_to_text`/`parse_colspecs_text`, Layout Definition CSV parsing.
- **`profile_manager.py`** — `save_profile`, `load_profile` (raises `ProfileNotFoundError`), `list_profiles`/`list_profiles_with_paths`, `delete_profile`, `clone_profile`.
- **`validator.py`** — `load_file_for_profile` (schema alignment + dispatch), `check_schema` (whole-file-fails, **name-set membership only** — no order/type/rename comparison, see below), `validate_cell`, `validate_dataframe`, `validate_file`. Raises `SchemaMismatchError`.
- **`report_writer.py`** — `generate_reports(profile, file_path, output_dir="reports")`.

#### Two things worth knowing before extending SFVF's fixed-width or schema handling

- **Schema mismatch fails the whole file**, never a partial/best-effort validation (see `requirements.md` Edge Cases: Schema Drift, `implementation.md` Step 4).
- **Fixed-width colspecs are never re-inferred at validation time** — inferred once at profiling time (or via a Layout Definition CSV) and persisted on the `ValidationProfile`; `_load_fixed_width_dataframe` raises `SchemaMismatchError` if colspecs are missing. The whitespace-gap heuristic has a known false-split limitation on multi-word values — accepted, not "fixed"; the Layout Definition CSV is the intended mitigation.

### PartnerFiles Schema Monitor — modules and design points

`config/partner_config.json` (`PartnerFilesConfig`) → `partner_paths.resolve_et_dir`/`list_matching_files` (resolves `{partnerfiles_root}/{MARKET}/{ET}/<pattern with YYMM resolved>`) → `schema_readers.read_partner_schema` (current schema) → locate baseline (`schema_baseline_manager.load_baseline`, or bootstrap by walking backward via `partner_paths.walk_back_yymm`) → `schema_diff.compare_schemas` → `partner_monitor.run_schema_check_report` writes `diff.json`/`summary.txt` and always persists the current snapshot as the new baseline.

- **`partner_models.py`** — `PartnerFilesConfig`, `PartnerColumnSchema` (name/order/type only — deliberately not `ColumnMetadata`: a baseline is long-lived and persisted, so profiling noise like sample values would leak partner data and cause diff noise unrelated to real schema changes), `PartnerSchemaSnapshot`, diff-entry models, `PartnerSchemaDiff`, `SchemaCheckResult`.
- **`partner_paths.py`** — the two genuinely new hard parts: YYMM rollover (always via `dateutil.relativedelta`, never string/modulo math — `2601`→`2512` is the case naive math gets wrong) and UNC/local root normalization (`normalize_root`, via `PureWindowsPath` — the *only* place separator style is handled; everything downstream works off a `pathlib.Path`). `resolve_et_dir` raises `PartnerPathError` when the directory doesn't exist — kept distinct from "no files matched this month" (`NoMatchingFilesError` in `partner_monitor.py`), since a dead network mount and an empty month shouldn't look identical.
- **`schema_readers.py`** — schema reading goes through the `SchemaReader` interface (`abc.ABC`, one `.read(file_path) -> list[PartnerColumnSchema]` method). `DelimitedSchemaReader`/`FixedWidthSchemaReader` reuse SFVF's `profiler.py` directly; `SasSchemaReader` is a stub (`NotImplementedError` — needs `pyreadstat` and a real `.sas7bdat` sample, not yet available). Dispatch (`_READERS`, keyed by an explicit `file_format` string from `partner_config.resolve_file_format`) is **never** keyed on file extension — partner filenames (`YYMM.M*`) carry feed-type codes, not real extensions. Adding a format later means writing one new `SchemaReader` subclass and registering it — no other file changes.
- **`schema_diff.py`** — the actual comparison logic (add/remove/reorder/type-change/rename-candidate). **Not** a reuse of `validator.check_schema` — that function only does order-independent name-set membership as a validation gate, with no notion of order, type, or rename. Rename-candidate heuristic: same exact `order` index + same `data_type` on one removed + one added column → candidate, never asserted. Deliberately conservative (exact order match, not proximity) — an unrelated shift elsewhere makes a real rename fall back to plain add+remove rather than risk a wrong candidate.
- **`schema_baseline_manager.py`** — `save_baseline`/`load_baseline`/`list_baselines` under `partner_baselines/<market>/<et>.json`. Latest-only (overwritten every run per the spec's "every read becomes the next baseline") — no version history.
- **`partner_monitor.py`** — `check_schema(...)` (in-memory: resolves files, reads current schema, loads-or-bootstraps baseline, diffs, always persists current as new baseline) and `run_schema_check_report(...)` (writes `diff.json`/`summary.txt`, mirrors `report_writer.generate_reports`'s role for this feature).

**v1 simplifications, deliberate, not oversights:** one `{MARKET, ET}` pair per CLI invocation (no batch mode); first-sorted-file-wins when a pattern matches multiple files for one month; `cli.py`'s `partner-schema-check` exits non-zero when `diff.has_changes` is true, so a scheduler/cron caller can alert on drift without parsing output.

**Requirement 3 (AI-assisted quick fix) is not built.** `PartnerSchemaDiff.rename_candidates` is the extension seam — a future module would consume that list directly to propose a mapping for human approval. Per the spec: never overwrite the original partner file, always a dry-run diff + explicit human confirmation before any write, AI proposes/human approves only.
