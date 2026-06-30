# Smart File Validation Framework (SFVF)

**Version:** 1.0

**Document:** REQUIREMENTS.md

---

# Project Overview

## Objective

Develop a metadata-driven Smart File Validation Framework using Python and Gradio that allows users to create reusable validation profiles from sample files and validate future files against those profiles.

The framework should require **zero code changes** when validating new file formats. Instead, validation behavior should be driven entirely by configurable JSON profile files.

This project is intended as a **Proof of Concept (POC)** but should follow clean, modular, and production-quality architecture.

---

# Project Goals

The system should:

* Detect file structure automatically
* Profile uploaded sample files
* Allow users to configure validation rules
* Generate reusable JSON validation profiles
* Validate any incoming file using a selected profile
* Display validation summaries
* Generate downloadable error reports
* Support multiple validation profiles
* Be modular and extensible

---

# Supported File Types (POC)

The initial version should support:

* CSV
* Delimited Text Files
* Pipe Delimited Files
* Tab Delimited Files
* Fixed Width Files
* JSON (basic support)

Future versions may support:

* Excel (.xlsx)
* XML
* Parquet
* Avro

---

# Technology Stack

## Backend

* Python 3.12+

## UI

* Gradio

## Data Processing

* pandas (primary dataframe engine for the POC)

Note: polars was considered but dropped for the POC to avoid maintaining two dataframe libraries with overlapping responsibility. Revisit polars in a future version only if profiling shows pandas is a real bottleneck on large files.

## Validation

* pydantic
* python-dateutil
* regex

## File Detection

* csv
* clevercsv
* charset-normalizer

## JSON

* orjson

## Logging

* loguru

## Charts (Optional)

* plotly

---

# Project Architecture

The application consists of three primary screens.

```
Upload Sample File
        │
        ▼
Automatic File Profiling
        │
        ▼
Create Validation Rules
        │
        ▼
Generate JSON Profile
        │
        ▼
Store Profile
        │
        ▼
Select Profile
        │
        ▼
Upload Actual File
        │
        ▼
Validation Engine
        │
        ▼
Dashboard + Reports
```

---

# Architecture Principle: UI / Backend Decoupling

Gradio is a presentation layer only. It must contain no business logic.

* All profiling, validation, and report-generation logic lives in `src/` as plain Python functions/classes with **no Gradio imports**.
* Every backend operation must be callable and fully testable from plain Python (pytest, a CLI script, a notebook) without launching the Gradio app.
* Gradio event handlers only collect inputs, call a backend function, and render the result. No parsing, validation, or rule logic inside `app.py`.
* Backend functions persist their outputs (profiles, validation reports, summaries) to disk (`profiles/`, `reports/`) as the single source of truth.
* For display, Gradio reads back the persisted output file and renders a capped preview (e.g., first 100–500 rows) rather than re-deriving results separately from what gets downloaded. This guarantees the on-screen preview and the downloadable file can never drift apart.
* A minimal `cli.py` should exist to run profiling/validation headlessly, proving the backend has zero UI coupling.

---

# Screen 1 – Profile Creator

Purpose

Create reusable validation profiles.

Workflow

```
Upload Sample File

↓

Automatically Detect File Metadata

↓

Automatically Detect Columns

↓

Display Column Information

↓

User Configures Validation Rules

↓

Save Profile

↓

Generate JSON
```

---

# Automatic File Profiling

The framework should automatically detect:

## File Information

* File Name
* File Extension
* File Type
* File Encoding
* Delimiter
* Quote Character
* Escape Character
* Header Exists
* Number of Columns
* Sample Record Count

---

## Column Profiling

For every column detect:

* Column Name
* Data Type
* Maximum Length
* Minimum Length
* Average Length
* Nullable
* Sample Values
* Leading Zero Detection
* Numeric Detection
* Possible Date Format

Example

```
Customer_ID

Datatype : String

Maximum Length : 10

Minimum Length : 10

Leading Zero : Yes

Sample : 0001234567
```

---

# Validation Rules

Each column should support independent validation rules.

## Mandatory

* Mandatory
* Optional

---

## Length

* Exact Length
* Minimum Length
* Maximum Length

---

## Data Type

* String
* Integer
* Decimal
* Boolean
* Date

---

## Date Validation

Supported formats:

* yyyy-MM-dd
* dd/MM/yyyy
* dd-MM-yyyy
* dd.MM.yyyy
* MM/dd/yyyy
* MM-dd-yyyy
* MM.dd.yyyy
* yyyy/MM/dd
* yyyy.MM.dd
* yyyyMMdd
* dd-MMM-yyyy (e.g. 15-Jan-2024)
* dd MMM yyyy (e.g. 15 Jan 2024)
* MMM dd, yyyy (e.g. Jan 15, 2024)

Notes:
* All formats beyond the original four (yyyy-MM-dd, dd/MM/yyyy, MM/dd/yyyy, yyyyMMdd) were added after real files surfaced gaps — dash/dotted/year-first separators weren't covered by the slash-only originals.
* Numeric formats use first-match-wins ambiguity resolution — day-first formats are tried before month-first, so e.g. `01-02-2024` is read as 1 Feb, not Jan 2.
* Month-name formats (MMM) are parsed against a fixed English abbreviation table (Jan/Feb/.../Dec), not via locale-dependent date parsing — this keeps behavior identical regardless of the OS locale running the app.
* A column can be configured to accept multiple formats at once (e.g. both `dd/MM/yyyy` and `dd-MM-yyyy`) by listing them together in its Date Formats rule — a value matching any one of them is valid.

Optional:

* Future Date Allowed
* Past Date Allowed
* Custom Date Range

---

## Prefix Validation

Examples

```
Starts With

00

EMP

CUS
```

---

## Suffix Validation

Examples

```
Ends With

IN

USD

TXT
```

---

## Contains Validation

Examples

```
Contains

$

₹

%

#
```

---

## Character Validation

* Alphabet Only
* Numbers Only
* Alpha Numeric
* Allow Special Characters
* Disallow Special Characters

---

## Regex Validation

Optional advanced validation.

Example

```
^[A-Z]{5}[0-9]{4}[A-Z]$
```

---

## Allowed Values

Example

```
Status

Open

Closed

Pending
```

Optional: case-sensitive vs case-insensitive comparison flag.

---

## Unique Validation

Detect duplicate values within a column (or a composite key across multiple columns).

Example

```
Unique Columns

Customer_ID

[Order_ID, Line_Number]
```

---

# JSON Profile

Each profile should contain:

* Profile Name
* Version
* Description
* File Type
* Delimiter
* Header Information
* Column Metadata
* Validation Rules
* Created Date

Example

```
profiles/

Customer_v1.json

Orders_v1.json

Employee_v1.json
```

The JSON must be reusable without modifying application code.

---

# Screen 2 – Profile Management

Purpose

Manage reusable profiles.

Functions

* View Profiles
* Load Profile
* Edit Profile
* Delete Profile
* Clone Profile
* Download JSON

Display

| Profile  | Version | File Type   |
| -------- | ------- | ----------- |
| Customer | 1.0     | CSV         |
| Orders   | 1.0     | Pipe        |
| Employee | 2.0     | Fixed Width |

---

# Screen 3 – File Validation

Purpose

Validate files using existing profiles.

Workflow

```
Select Validation Profile

↓

Upload File

↓

Validate

↓

Display Summary

↓

Download Reports
```

The user should select a profile from a dropdown instead of selecting a JSON file manually.

---

# Validation Engine

The engine should:

* Read JSON profile
* Read uploaded file
* Validate every row
* Validate every configured column
* Capture all validation failures
* Continue validation even if errors occur
* Produce summary statistics

## Execution Behavior

* For a given cell, all configured rules are evaluated and **all** failures are recorded — the engine does not stop at the first failing rule for that column.
* Schema is checked before row-level validation begins (see Edge Cases below).

---

# Validation Summary

Display

```
Total Records

Passed Records

Failed Records

Success Percentage

Validation Time
```

Example

```
Total Records : 10000

Passed : 9850

Failed : 150

Success : 98.5%

Execution Time : 2.1 seconds
```

---

# Error Summary

Display error counts grouped by validation type.

Example

| Validation | Count |
| ---------- | ----- |
| Mandatory  | 20    |
| Length     | 30    |
| Date       | 18    |
| Datatype   | 25    |
| Prefix     | 8     |

---

# Error Details

Display searchable table.

| Row | Column      | Value      | Validation | Message            |
| --- | ----------- | ---------- | ---------- | ------------------ |
| 12  | Customer_ID | 123        | Length     | Expected Length 10 |
| 50  | DOB         | 33/15/2024 | Date       | Invalid Date       |

---

# Download Reports

Generate:

## Error Report

Contains only failed records.

Columns

* Row Number
* Column Name
* Actual Value
* Validation Rule
* Error Message

---

## Passed Records

Contains only successfully validated rows.

---

## Validation Summary Report

Contains

* Profile Used
* Validation Time
* Record Count
* Passed Count
* Failed Count
* Error Distribution

---

# Edge Cases & Known Gaps

These behaviors must be handled explicitly, not left implicit.

## Schema Drift

* If the uploaded file's column count/order does not match the selected profile, the engine must detect this before row-level validation and report it clearly (e.g., "Missing column: DOB", "Unexpected column: Notes").
* Define whether a schema mismatch fails the entire file or proceeds with row-level validation on the matching columns only.

## Fixed-Width Column Detection

* Automatic boundary detection for fixed-width files is a best-effort heuristic. If detection is unreliable, allow the user to manually adjust column start/end positions during profiling rather than requiring perfect auto-detection.
* **Implemented (Step 7):** boundaries are inferred from whitespace gaps that are blank across every sampled line; a manual "Column Positions" textbox in Screen 1 lets the user override the auto-detected boundaries before saving the profile. Known limitation, left as-is rather than engineered around: a column whose values contain a space that happens to align at the same character position across every sampled row (e.g. multi-word names) gets false-split into two columns — the manual override is the intended mitigation, not a heuristic fix.
* **Layout Definition CSV (added after Step 7):** the manual textbox doesn't scale past a handful of columns and typos are easy to make positionally. Screen 1 now also accepts an optional **Layout Definition CSV** upload (`column_name[,start,end]`) — for fixed-width files with `start`/`end` present, the sample is *re-profiled* against those exact boundaries (not patched onto the auto-detected shape, since correcting a false split also corrects the column count) and the resulting columns are then renamed positionally to the given `column_name` values. See implementation.md for the parser/applier design.

## Headerless File Column Naming

* A delimited file with no header row gets placeholder names (`column_1`, `column_2`, …) from `csv.Sniffer`'s best-effort header detection — there's no way to recover real column names from the file's content alone.
* **Implemented (after Step 7):** the same Layout Definition CSV upload accepts a `column_name`-only file (no `start`/`end`) to assign real names to a headerless delimited file's columns, positionally, before the profile is saved.

## JSON File Scope

* POC JSON support is limited to a flat array of objects (one record per object, no nesting). Nested/hierarchical JSON is out of scope.
* **Implemented (Step 7):** non-array top-level values, empty arrays, non-dict elements, and nested dict/list cell values all raise a clear profiling error instead of being silently flattened or stringified.

## Upload Limits

* Define an explicit max file size / row count for the POC (e.g., 50MB / 200K rows) to avoid memory issues, and fail gracefully with a clear message above the limit.

## Malformed Sample File

* If the sample file itself cannot be parsed during profiling (corrupt encoding, broken structure), the profiler must catch this and return a clear error rather than crashing.

---

# Dashboard (Optional)

If feasible within Gradio, display a lightweight dashboard after validation.

Summary Cards

* Total Records
* Passed Records
* Failed Records
* Success Rate
* Execution Time

Optional Charts

* Error Distribution by Validation Type
* Top Columns with Errors
* Passed vs Failed Records

If charts increase implementation complexity, replace them with summary cards and tables while keeping the architecture ready for future visualization enhancements.

---

# Folder Structure

```
Smart-File-Validation/

README.md

REQUIREMENTS.md

app.py

cli.py

src/

    profiler.py

    validator.py

    profile_manager.py

    json_generator.py

    models.py

    utils.py

tests/

profiles/

reports/

logs/

sample_files/

config/
```

---

# POC Build Sequence

Build module by module, in this order, so each step is independently runnable and testable via `cli.py`/pytest before the next one starts.

1. **`models.py`** — Pydantic/dataclass models for file metadata, column metadata, validation rules, and the JSON profile schema. No behavior, just structure.
2. **`profiler.py`** — Given a sample CSV, detect file metadata + column metadata (Automatic File Profiling section). Output a populated model from step 1. Test headlessly with a few sample CSVs.
3. **`json_generator.py` + `profile_manager.py`** — Turn profiler output + user-selected rules into a saved JSON profile; list/load/delete/clone profiles from `profiles/`.
4. **`validator.py`** — Load a profile, validate a file row-by-row against it (Validation Rules + Execution Behavior sections), produce summary stats and error details in memory.
5. **Report writer** (inside `validator.py` or a small `reports.py`) — Persist error report / passed records / summary report to `reports/`, per the UI/Backend Decoupling principle.
6. **`app.py` (Gradio)** — Wire the three screens to the steps above. No new logic here — only input collection, calling backend functions, and rendering persisted output.

Format coverage order: **CSV first**, end-to-end through all 6 steps. Then extend `profiler.py`/`validator.py` to delimited/pipe/tab (mechanically similar to CSV). Fixed-width and JSON are a deliberate second pass, since they have real structural differences (see Edge Cases & Known Gaps). **Implemented (Step 7)** — see implementation.md for the dispatch design (FileType inference, colspecs persistence, JSON flat-array enforcement) and the browser-verification notes.

---

# Coding Guidelines

The implementation should follow these principles.

* Use Python 3.12+
* Follow SOLID principles
* Use object-oriented design
* Keep business logic separate from UI
* Add type hints to all functions
* Use dataclasses or Pydantic models
* Write reusable validator classes
* Add proper logging
* Handle exceptions gracefully
* Keep code modular
* Avoid duplicate code
* Follow PEP 8 standards

---

# Non-Functional Requirements

* Metadata-driven architecture
* Modular design
* Reusable JSON profiles
* Extensible validation framework
* Efficient processing of large files
* Clean Gradio interface
* Easy addition of future validation rules

---

# Future Enhancements

* Excel Support
* XML Support
* Parquet Support
* AI-generated validation rule suggestions
* Batch validation of multiple files
* REST API
* Database lookup validation
* Validation history
* Authentication
* Role-based access
* Email notifications
* Advanced analytics dashboard

---

# Acceptance Criteria

The POC will be considered complete when:

* A sample file can be uploaded.
* File metadata is detected automatically.
* Column metadata is detected automatically.
* Users can configure validation rules.
* Validation profiles are saved as reusable JSON files.
* Multiple profiles can be managed.
* Users can validate any compatible file using a selected profile.
* Validation results are displayed clearly.
* Error reports can be downloaded.
* Passed records can be downloaded.
* The application is modular, maintainable, and easy to extend.

---

# AI Development Instructions

This project is intended to be developed using AI coding assistants.

Implementation requirements:

* Build incrementally by module.
* Keep each module independently testable.
* Use dependency injection where appropriate.
* Separate UI, business logic, and validation logic.
* Make validation rules metadata-driven.
* Store all validation rules in JSON profiles.
* Design validators so that new rules can be added without changing existing code.
* Prioritize readability, maintainability, and extensibility over premature optimization.
* Produce clean, production-quality Python code with comprehensive docstrings and logging.

```
```
