# Schema Drift Detection

This project holds two related, independently usable tools, sharing one backend package (`core/`):

1. **Smart File Validation Framework (SFVF)** — profile a sample file (CSV / delimited / pipe / tab / fixed-width / JSON), attach validation rules per column, save it as a reusable JSON profile, and validate any future file against that profile — no code changes per file format.
2. **PartnerFiles Schema Monitor** — point at partner-submitted files (by `MARKET` / `PARTNER_CODE` / `ET` / filename pattern), locate the file's header row (partner files carry a variable-length, drifting metadata preamble before the real header — detected structurally, never a hardcoded skip count), compare its schema against a saved baseline (bootstrapping one from a prior month if none exists yet), and report exactly what changed: added, removed, renamed-candidate, reordered columns, and type changes — while never confusing "the preamble moved" with "the columns changed."

Both are proof-of-concept quality, built to be genuinely runnable and testable end to end — not mockups.

---

## Table of contents

- [Architecture](#architecture)
- [Project structure](#project-structure)
- [Setup](#setup)
- [Running SFVF](#running-sfvf)
- [Running the PartnerFiles Schema Monitor](#running-the-partnerfiles-schema-monitor)
- [Configuration](#configuration)
- [Testing](#testing)
- [Module reference](#module-reference)
- [Known limitations & what's deliberately not built](#known-limitations--whats-deliberately-not-built)
- [Documentation map](#documentation-map)

---

## Architecture

### The core principle: UI is a demo harness, never where logic lives

```
demo/dev
   │
   ▼
app.py  /  app_schema_detector.py     Gradio UI — input collection + rendering
   │        (zero business logic)      only. No parsing, validation, or
   │                                    comparison logic lives here.
   ▼
cli.py                                argparse subcommands — same thin-wrapper
   │        (zero business logic)      shape, calling the exact same core/
   │                                    functions the UIs call.
   ▼
core/                                 ALL business logic. Pure Python, zero UI
            (importable by any UI)     imports. Every function is callable
   ▲                                   and testable headlessly.
   │
a future production UI
```

`core/` never imports `gradio`. `cli.py` existing and working end to end is the proof this actually holds — it's not just a convention on paper. If a UI ever needs new behavior, that behavior goes into `core/`, never inline in `app.py` or `app_schema_detector.py`.

### Persisted files are the single source of truth

Every backend operation writes its result to disk — `profiles/*.json`, `reports/<dir>/*.csv,*.json`, `partner_baselines/<market>/<partner_code>/<et>.json` — and any preview the UI/CLI shows is built by **reading that exact file back**, never from a separate in-memory copy. This guarantees what you see on screen and what you download (or what the diff report says) can never drift apart.

### Never mutate a file you're validating or monitoring

Neither tool ever writes to an incoming/partner file — only to profiles, reports, and baselines. This is a hard rule, not an oversight: it's what makes a future "quick fix" feature (see [below](#known-limitations--whats-deliberately-not-built)) safe to build later without redesigning anything.

### SFVF's two flows

```
Flow A — Profile Creation                    Flow B — File Validation
──────────────────────────                    ─────────────────────────
sample file                                   saved profile + incoming file
    │                                                    │
    ▼                                                    ▼
profiler.py                                   validator.py
  profile_file / profile_fixed_width_file /      load_file_for_profile
  profile_json_file                                (schema check — whole file
    │  -> (FileMetadata, list[ColumnMetadata])       fails on any mismatch)
    ▼                                              validate_dataframe
(you attach validation rules per column)             (every rule, every cell,
    │                                                  no short-circuit)
    ▼                                                    │
json_generator.py                                        ▼
  build_profile(...)                            report_writer.py
    │  -> ValidationProfile                        generate_reports(...)
    ▼                                                    │
profile_manager.py                                        ▼
  save_profile(...)                             reports/<dir>/
    │                                              error_report.csv
    ▼                                              passed_records.csv
profiles/<name>_v<version>.json                    summary_report.json
```

### PartnerFiles Schema Monitor's one flow

Baseline lookup happens **before** reading the current file, not after — locating this
month's header needs last month's column-name signature as an input, not just something
to diff against afterward.

```
config/partner_config.json + --market --partner-code --et --pattern --yymm
    │
    ▼
partner_paths.py           resolve_et_dir(root, market, partner_code, et)
                            -> {root}/{market}/{partner_code}/{et}
                            (raises PartnerPathError if unreachable — local or UNC,
                             one normalize_root() handles both, no branching)
    │
    ▼
                            list_matching_files(et_dir, pattern, yymm)
                            -> current file (first sorted match; raises
                               NoMatchingFilesError if nothing matched; other matches
                               are now noted, not silently dropped)
    │
    ▼
schema_baseline_manager.py load_baseline(market, partner_code, et)
  + partner_paths.py         — if missing, walk_back_yymm() tries prior months
                                (with correct year rollover, e.g. 2601 -> 2512),
                                each read via a cold-start header detection (no
                                signature exists yet either), up to N months until
                                one is found, or gives up
    │  baseline (or None) — its columns ARE the header token signature
    ▼
core/preamble_detector.py  detect_header(file, file_format, baseline_tokens=...)
  (via schema_readers.py)    -> relocates the header wherever it now sits by matching
                                column-name tokens, not a hardcoded skip count (partner
                                files carry a variable, drifting metadata preamble).
                                Re-detects encoding/delimiter fresh every run (both can
                                drift too). Four outcomes:
                                  OK                 — header found where expected
                                  PREAMBLE_DRIFT      — found, but moved; non-fatal note
                                  SCHEMA_MISMATCH     — signature not found -> hard stop
                                  LOW_CONFIDENCE_STOP — cold start, ambiguous -> stop,
                                                         nothing saved, human needed
    │  (OK / PREAMBLE_DRIFT only — the other two raise before this point)
    ▼
schema_readers.py          read_partner_schema(...) -> PartnerSchemaSnapshot (current)
    │
    ▼
schema_diff.py              compare_schemas(baseline, current) -> PartnerSchemaDiff
                             (added / removed / rename-candidates / reordered /
                              type-changed — skipped if no baseline was ever found;
                              tagged with a preamble_drift_note, never a schema-change
                              signal, when the header simply moved)
    │
    ▼  (always, regardless of whether a diff was computed)
schema_baseline_manager.py  save_baseline(current_snapshot)
                             "the current read becomes the next baseline"
    │
    ▼
partner_monitor.py          run_schema_check_report(...)
                             (on SCHEMA_MISMATCH/LOW_CONFIDENCE_STOP, still writes the
                              report — including candidate lines for the low-confidence
                              case — before re-raising, rather than losing that detail)
    │
    ▼
reports/partner_schema/<dir>/
    diff.json      ← machine-readable PartnerSchemaDiff
    summary.txt    ← human-readable rendering of the same
```

---

## Project structure

```
.
├── app.py                          Gradio demo UI for SFVF (port 7860)
├── app_schema_detector.py          Gradio demo UI for the PartnerFiles Schema Monitor (port 7861)
├── cli.py                          Headless CLI for both tools (argparse)
├── core/                           ALL business logic — zero UI coupling
│   │
│   ├── models.py                   SFVF: FileType/DataType enums, FileMetadata,
│   │                                 ColumnMetadata, rule models, ValidationProfile,
│   │                                 ValidationResult, etc.
│   ├── utils.py                    SFVF: date-format parsing shared by profiler + validator
│   ├── profiler.py                 SFVF: "what does this file look like?" (3 entry points)
│   ├── json_generator.py           SFVF: build_profile + Gradio rule-table plumbing
│   ├── profile_manager.py          SFVF: save/load/list/delete/clone profiles
│   ├── validator.py                SFVF: schema check + per-cell rule evaluation
│   ├── report_writer.py            SFVF: writes error/passed/summary reports
│   │
│   ├── partner_models.py           Schema Monitor: PartnerFilesConfig, PartnerColumnSchema,
│   │                                 PartnerSchemaSnapshot, PartnerSchemaDiff,
│   │                                 HeaderOverride/HeaderDetectionResult, etc.
│   ├── partner_config.py           Schema Monitor: loads config/partner_config.json
│   ├── partner_paths.py            Schema Monitor: YYMM rollover math + UNC/local path
│   │                                 normalization
│   ├── preamble_detector.py        Schema Monitor: locates a partner file's header row
│   │                                 by matching column-name tokens against the saved
│   │                                 baseline — never a hardcoded skip count
│   ├── schema_readers.py           Schema Monitor: pluggable SchemaReader interface
│   │                                 (Delimited / FixedWidth working, Sas stubbed)
│   ├── schema_diff.py              Schema Monitor: the actual comparison + rename heuristic
│   ├── schema_baseline_manager.py  Schema Monitor: save/load/list baselines
│   └── partner_monitor.py          Schema Monitor: orchestrator (check_schema,
│                                      run_schema_check_report)
│
├── config/
│   └── partner_config.json         Schema Monitor settings (partnerfiles_root, etc.)
├── profiles/                       Saved SFVF ValidationProfile JSON files (generated)
├── reports/                        SFVF validation reports + Schema Monitor diff reports (generated)
├── partner_baselines/              Saved schema baselines, one file per {market}/{partner_code}/{et} (generated)
├── sample_files/                   Example input files used by tests and manual exploration
├── tests/                          pytest suite — 151 tests, one file per core/ module
│
├── CLAUDE.md                       Guidance for AI coding assistants working in this repo
├── TECHNICAL_DOCUMENTATION.md      Deep execution-flow + module-by-module reference (both tools)
├── requirements.md                 SFVF's original requirements/rule catalog/edge cases
├── implementation.md               SFVF's build log, step by step
├── partnerfiles_schema_monitor_spec.md   Schema Monitor's requirements spec
└── requirements.txt                Python dependencies
```

`profiles/`, `reports/`, and `partner_baselines/` are created automatically on first use (`Path.mkdir(parents=True, exist_ok=True)`) — you never need to pre-create them.

---

## Setup

Requires **Python 3.12+**.

```powershell
# Create and activate a virtual environment
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

(On a machine with multiple Python versions installed, point directly at a 3.12 interpreter if `python` resolves to something else, e.g. `& "C:\Path\To\Python312\python.exe" -m venv .venv`.)

No lint/format tooling is configured in this repo — it's a POC, kept intentionally lean.

---

## Running SFVF

### Option A — Gradio UI

```powershell
.venv\Scripts\python.exe app.py
```

Opens a local web UI with three tabs:

1. **Profile Creator** — upload a sample file (+ optional Layout Definition CSV for headerless/fixed-width files), review the auto-detected column metadata, edit the rule table, save as a named/versioned profile.
2. **Profile Management** — list, view (as JSON), delete, and clone saved profiles.
3. **File Validation** — pick a saved profile, upload a file to validate, see the summary + error/passed-record previews, download the three report files.

### Option B — CLI

```powershell
# Profile a sample file and save a profile (no rules — quick scaffolding, not interactive rule authoring)
.venv\Scripts\python.exe cli.py profile sample_files/customers_sample.csv my_profile --file-type delimited

# Fixed-width, with a layout override CSV
.venv\Scripts\python.exe cli.py profile sample.txt my_profile --file-type fixed-width --layout-file layout.csv

# Validate a file against a saved profile
.venv\Scripts\python.exe cli.py validate profiles/my_profile_v1.0.json incoming.csv --output-dir reports/run1

# List saved profiles
.venv\Scripts\python.exe cli.py list-profiles
```

### Option C — Plain Python (no UI, no CLI)

```python
from core.profiler import profile_file
from core.json_generator import build_profile
from core.profile_manager import save_profile
from core.report_writer import generate_reports
from core.profile_manager import load_profile

# Profile + save
file_metadata, columns_metadata = profile_file("sample_files/orders_validation_sample.csv")
profile = build_profile(profile_name="orders", file_metadata=file_metadata,
                         columns_metadata=columns_metadata, version="1.0")
save_profile(profile)

# Validate
profile = load_profile("profiles/orders_v1.0.json")
paths = generate_reports(profile, "incoming/orders_today.csv", output_dir="reports/orders_today")
```

See `TECHNICAL_DOCUMENTATION.md` §4 for the full set of scripting examples (in-memory-only validation, exception handling, profile management without the UI).

---

## Running the PartnerFiles Schema Monitor

Has its own Gradio UI, separate from SFVF's — a dedicated `app_schema_detector.py`, on a different default port (7861) so both can run side by side.

### Option A — Gradio UI

```powershell
.venv\Scripts\python.exe app_schema_detector.py
```

Two tabs:

1. **Schema Check** — enter `Market` / `Partner Code` / `ET` / `Pattern` (with `YYMM` as the month placeholder, e.g. `YYMM.M*`) / target `YYMM`, click **Check Schema**. Renders the human-readable summary and the structured `diff.json`, with download links for both. An "Advanced" section exposes the config/baselines/output-dir paths, pre-filled with the same defaults the CLI uses. If the header can't be confidently located (a genuine column change, or an ambiguous first read), this surfaces as an error banner rather than a silent guess — the same detail is also written to `summary.txt`/`diff.json` on disk.
2. **Saved Baselines** — lists every persisted baseline (market, partner code, et, captured month, column count, format, preamble line count, source file).

### Option B — CLI

```powershell
# Check one {MARKET, PARTNER_CODE, ET} triple for one target month
.venv\Scripts\python.exe cli.py partner-schema-check ^
    --market US --partner-code k031 --et UNP --pattern "YYMM.M*" --yymm 2610 ^
    --config config/partner_config.json ^
    --baselines-dir partner_baselines ^
    --output-dir reports/partner_schema

# List every saved baseline
.venv\Scripts\python.exe cli.py partner-list-baselines --baselines-dir partner_baselines
```

`--config`, `--baselines-dir`, and `--output-dir` all have sensible defaults (shown above) — only `--market`, `--partner-code`, `--et`, `--pattern`, and `--yymm` are required.

**What happens on a run:**
- The file's header is located by matching column-name tokens against the saved baseline (see [Architecture](#architecture)) — never a hardcoded skip count, since partner files carry a variable-length metadata preamble that can itself drift over time (e.g. 8 lines becomes 10). A moved-but-matching header is reported as a non-fatal note, never as schema drift.
- If no baseline exists yet for `{market}/{partner_code}/{et}`, it automatically searches backward through prior months (`bootstrap_lookback_months` in the config, default 6) until it finds a readable file to use as the starting baseline.
- The command prints the human-readable summary and the paths to `diff.json` / `summary.txt`.
- **Exit code is non-zero (`1`) whenever real schema drift is detected**, and also (via an uncaught exception + traceback) when the header genuinely can't be located — either a real column change with no baseline match, or an ambiguous first read with no baseline yet at all — wire this into a scheduler/cron job to alert without parsing output. Either way, a report explaining exactly what happened is still written to disk first.
- The current read is always saved as the new baseline for next time, whether or not a diff was computed — except when the header couldn't be located at all, since that's not a valid schema to save.

### Option C — Plain Python

```python
from pathlib import Path
from core.partner_config import load_partner_config
from core.partner_monitor import check_schema, run_schema_check_report

config = load_partner_config(Path("config/partner_config.json"))

result = check_schema(
    config, market="US", partner_code="k031", et="UNP", pattern="YYMM.M*", target_yymm="2610",
)
print(result.baseline_status)          # "existing_config" | "bootstrapped" | "unavailable"
if result.diff is not None:
    print(result.diff.has_changes)
    print(result.diff.preamble_drift_note)  # None unless the header simply moved
    for candidate in result.diff.rename_candidates:
        print(f"{candidate.previous_name} -> {candidate.current_name} (unconfirmed)")

# Or, to also write diff.json + summary.txt to disk:
paths = run_schema_check_report(
    config, market="US", partner_code="k031", et="UNP", pattern="YYMM.M*", target_yymm="2610",
)
```

`check_schema`/`run_schema_check_report` raise `core.schema_readers.HeaderNotFoundError` (a real column change, or an unreadable file) or `LowConfidenceHeaderError` (cold start, ambiguous — nothing was saved) instead of silently guessing a header location; both carry a `.result` (`HeaderDetectionResult`) with the detection outcome and, for the low-confidence case, the candidate lines a human should look at.

See `TECHNICAL_DOCUMENTATION.md` Part II for the full module reference, the exact rename-candidate and header-location heuristics, and every known limitation.

---

## Configuration

`config/partner_config.json` (only used by the Schema Monitor):

```json
{
  "partnerfiles_root": "D:/SASData/Partnerfiles",
  "bootstrap_lookback_months": 6,
  "default_file_format": "delimited",
  "file_formats": {
    "US/k031/UNP": "fixed_width"
  },
  "encoding_hints": {
    "HK/k031/UNP": "big5"
  },
  "header_overrides": {}
}
```

| Field | Meaning |
|---|---|
| `partnerfiles_root` | Base folder for all partner files. Accepts either a local path (`D:/SASData/Partnerfiles`) or a UNC path (`\\server\SASData\Partnerfiles`) — same code handles both, no branching required. Files resolve to `{partnerfiles_root}/{MARKET}/{PARTNER_CODE}/{ET}/...`. |
| `bootstrap_lookback_months` | How many months to search backward when no baseline exists yet for a `{market}/{partner_code}/{et}` triple. |
| `default_file_format` | Which `SchemaReader` to use (`delimited`, `fixed_width`, or `sas7bdat`) when a `{market}/{partner_code}/{et}` triple isn't listed in `file_formats`. |
| `file_formats` | Per-`"{market}/{partner_code}/{et}"` format overrides, e.g. `"US/k031/UNP": "fixed_width"`. Two different partners under the same market/ET (e.g. `k031` and `k144`, both feed `.T1`) are distinct keys — they don't collide. |
| `encoding_hints` | Per-`"{market}/{partner_code}/{et}"` preferred encoding (e.g. `"big5"`, `"utf-16"`). A hint, not a fact — validated (must actually decode the file) rather than trusted blindly, since encoding can drift for a source between months. Optional; omit to auto-detect (BOM check, then `charset_normalizer`). |
| `header_overrides` | Per-`"{market}/{partner_code}/{et}"` explicit header location, skipping detection entirely — `{"header_line_index": 6}` (trust this physical line) or `{"header_tokens": ["Order_ID", "Amount"]}` (use this literal signature instead of whatever baseline is on disk). Rarely needed; the point of `core/preamble_detector.py` is that this shouldn't be required per file. |

This file is currently committed as an example/template (it's not in `.gitignore`). If you're about to point `partnerfiles_root` at a real environment path, consider whether that value should move to a local, untracked override instead of living in git.

---

## Testing

```powershell
.venv\Scripts\python.exe -m pytest tests/                          # full suite (151 tests)
.venv\Scripts\python.exe -m pytest tests/test_validator.py -v      # one file
.venv\Scripts\python.exe -m pytest tests/test_validator.py::test_name -v   # one test
```

Every `core/` module has a matching `tests/test_*.py` file. Tests are fully headless (no Gradio, no network) — SFVF tests exercise real sample files under `sample_files/`; Schema Monitor tests use `tmp_path`-isolated synthetic partner directories, so nothing in the test suite touches a real network path.

---

## Module reference

Full detail (execution-flow diagrams, every function signature, design rationale) lives in **`TECHNICAL_DOCUMENTATION.md`** — Part I for SFVF, Part II for the Schema Monitor. Short version:

| Module | One-line job |
|---|---|
| `core/models.py` | SFVF's data model — enums, per-rule models, `ValidationProfile` |
| `core/utils.py` | Shared date-format parsing |
| `core/profiler.py` | Detects a file's structure (columns, types, encoding, delimiter/colspecs) |
| `core/json_generator.py` | Builds a `ValidationProfile`; Gradio rule-table plumbing |
| `core/profile_manager.py` | Saves/loads/lists/deletes/clones profiles |
| `core/validator.py` | Schema check + per-cell rule evaluation |
| `core/report_writer.py` | Writes the three SFVF report files |
| `core/partner_models.py` | Schema Monitor's data model |
| `core/partner_config.py` | Loads `config/partner_config.json` |
| `core/partner_paths.py` | YYMM month math + UNC/local path normalization |
| `core/preamble_detector.py` | Locates a partner file's header row by matching column-name tokens against the saved baseline — never a hardcoded skip count |
| `core/schema_readers.py` | Pluggable `SchemaReader` interface (per file format) |
| `core/schema_diff.py` | The structured schema comparison + rename-candidate heuristic |
| `core/schema_baseline_manager.py` | Saves/loads/lists baselines |
| `core/partner_monitor.py` | Orchestrates a full schema check end to end |

---

## Known limitations & what's deliberately not built

**SFVF:**
- A schema mismatch fails the *whole file*, never a partial validation — an explicit design decision, not a gap (see `requirements.md` Edge Cases: Schema Drift).
- Fixed-width column boundaries are inferred once at profiling time and never re-inferred at validation time; a known whitespace-gap heuristic limitation (false-splitting multi-word values) is mitigated via a manual Layout Definition CSV, not "fixed" in the heuristic itself.

**PartnerFiles Schema Monitor — v1 simplifications (deliberate, not oversights):**
- One `{market, partner_code, et}` triple per CLI invocation — no batch mode yet; a scheduler loops externally.
- If a pattern matches more than one file for a month, the first (sorted) match is used; the others are now noted in `summary.txt` rather than silently skipped, but still not checked.
- Baselines are latest-only — every run overwrites the previous baseline, no version history.
- Real SAS (`.sas7bdat`) reading is **not implemented** — `SasSchemaReader.read()` raises `NotImplementedError`. It needs `pyreadstat` and a real sample file to build against; the interface seam is ready for whenever that becomes available. Header-location detection doesn't apply to it either (binary metadata, not line-based).
- Header-location detection (`core/preamble_detector.py`) uses confidence thresholds (Jaccard token overlap, a structural cold-start heuristic) that are reasonable starting defaults, not yet validated against real partner data — expect to tune them once run against actual files. When a source's header can't be confidently placed, the tool stops and asks for one human confirmation (cold start) or hard-fails (an existing baseline that no longer matches anywhere) rather than guessing either way.

**Not built at all — Requirement 3, AI-assisted "quick fix":** proposing an automatic fix for a detected rename (or other drift) is explicitly out of scope for this build. `PartnerSchemaDiff.rename_candidates` is left as the extension seam a future feature would consume. Per the spec, any such feature must: never overwrite the original partner file (write to a copy or a mapping config only), always show a dry-run diff before any write, and require explicit human confirmation — AI proposes, a human approves, never autonomous mutation.

---

## Documentation map

| File | What's in it |
|---|---|
| `README.md` | This file — overview, architecture, how to run, config, testing |
| `CLAUDE.md` | Condensed guidance for AI coding assistants working in this repo |
| `TECHNICAL_DOCUMENTATION.md` | The deep reference — execution flows, every module/function, design rationale, known edge cases, for both tools |
| `requirements.md` | SFVF's original requirements, full validation-rule catalog, edge cases (predates the `core/` rename — its `src/` paths mean `core/`) |
| `implementation.md` | SFVF's step-by-step build log and decisions (also predates the rename) |
| `partnerfiles_schema_monitor_spec.md` | The Schema Monitor's requirements spec, including still-open items (e.g. real SAS support) and a few resolved ones (header-location detection, the `PARTNER_CODE` path segment), annotated inline |
