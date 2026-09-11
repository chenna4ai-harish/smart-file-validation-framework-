# PartnerFiles Schema Monitor — Requirements Spec

> Purpose: a tool that lets a user point at a set of partner files (by market /
> entity-type / filename pattern), read their structure, detect schema changes
> against a known baseline, report those changes clearly, and (later,
> experimentally) offer AI-assisted quick fixes.
>
> This document is written to be handed to an AI coding CLI. Items marked
> **OPEN** are decisions the author still needs to make; items marked
> **ASSUMPTION** are my working guesses that should be confirmed or corrected.

> **Status update (post-build):** two things resolved since this was written,
> annotated inline below where most relevant rather than rewriting the
> document — see `core/preamble_detector.py` and `TECHNICAL_DOCUMENTATION.md`
> Part II for the full design:
> 1. **Header presence (§1)** — real partner files turned out to carry a header
>    row, but preceded by a variable-length, drifting metadata preamble (e.g. 8
>    lines of title/metadata becomes 10 the next month). The header is located
>    structurally (matching the previous read's column-name tokens, or a
>    cold-start heuristic on the first read) — never a hardcoded skip count.
> 2. **Path shape (§0, §2, §3)** — real partner paths turned out to be one level
>    deeper than assumed: `{partnerfiles_root}/{MARKET}/{PARTNER_CODE}/{ET}/...`,
>    e.g. `HK/k031/UNP`. Two different partners can share a `{MARKET, ET}` pair
>    (`k031` and `k144`, both feed `.T1`, with different layouts) — `ET`/feed
>    code alone doesn't identify a layout. Every `{MARKET}/{ET}` key below
>    (schema config, `file_formats`, baseline storage) is actually keyed by
>    `{MARKET}/{PARTNER_CODE}/{ET}`.

---

## 0. Configuration (from the original task)

Extract the base PartnerFiles location out of the code and store it as a
configurable JSON parameter named `partnerfiles_root`.

**Rules**
- Do not hardcode local or network paths in the code.
- Build all input/output paths dynamically as:
  `{partnerfiles_root}/{MARKET}/{ET}/...`

**Local config example**
```json
{
  "partnerfiles_root": "D:/SASData/Partnerfiles"
}
```

**Remote / Production config example**
```json
{
  "partnerfiles_root": "\\\\adtriwebg2pw01.dnbint.net\\SASData\\Partnerfiles"
}
```

The same code must run against both configs with **no code changes**.

- Example resolved input path: `{partnerfiles_root}/{MARKET}/{ET}/UNP`
- Example file patterns: `YYMM.M*`, `YYMM.T*`

**Path-handling note (important):** the local example uses forward slashes and
the remote uses escaped backslashes. To truly satisfy "same code, no
modification," the code must **normalize separators** when joining paths (e.g.
`os.path.join` / `pathlib`, then correct for UNC), not string-concatenate with a
hardcoded `/`. A stray `/` inside a `\\server\...` UNC path can fail.

---

## 1. Assumptions & Open Questions (read first)

- **OPEN — Deliverable form.** "Tabs" implies a GUI; "CLI" implies command
  line. Which is the target? The spec below is written so each "tab" maps to
  either a GUI screen or a CLI subcommand.
- **OPEN — File format.** What are the partner files? Delimited text (CSV/pipe),
  fixed-width, or actual SAS datasets (`.sas7bdat`)? "Read the first few lines"
  works for text files with a header; it does **not** work for SAS datasets,
  whose schema is binary metadata (needs `pyreadstat`/SAS). All of Requirement 1
  depends on this.
- **OPEN — Header presence.** Do the files carry a header row, or is the column
  layout defined elsewhere (fixed-width spec)? **RESOLVED:** files do carry a
  header row (for the delimited/fixed-width formats implemented), but it isn't
  necessarily the first line — see the status update above.
- **OPEN — `YYMM` semantics.** Is `YYMM` in the pattern a placeholder the tool
  fills based on the target month, or does the user type the literal digits?
  **ASSUMPTION:** it is a placeholder the tool resolves per target month.
- **OPEN — Baseline precedence.** When both a saved schema config and previous
  files exist, which wins? **ASSUMPTION:** saved config is the source of truth;
  previous-month read is only a one-time bootstrap when no config exists.
- **OPEN — "Connect to server."** With a UNC `partnerfiles_root` this is just a
  filesystem path. Is any actual remote protocol (SFTP/SSH) involved, or is it
  always a mounted/UNC path? **ASSUMPTION:** filesystem/UNC access only.
- **ASSUMPTION — `ET`** = entity/extract type token (confirm meaning).
- **ASSUMPTION — `MARKET`** = country code.

---

## 2. Input step ("first/second tab")

User provides:
- `MARKET` — country code
- `ET` — entity/extract type
- `pattern` — filename pattern (e.g. `YYMM.M*`, `YYMM.T*`)
- (implied) target month, so `YYMM` can be resolved

On submit, the tool:
1. Resolves the folder: `{partnerfiles_root}/{MARKET}/{ET}/...`
2. Resolves `YYMM` in the pattern to the target year-month.
3. Lists files matching the resolved pattern.
4. Reads enough of each matched file to determine its **schema** (columns; and,
   where determinable, order and types). *Read strategy depends on file format —
   see OPEN items in §1.*

---

## 3. Requirement 1 — Schema discovery & comparison

**Goal:** determine the current schema for the matched files and compare it to a
baseline.

1. **Read current schema** from the matched file(s) for the target `YYMM`.
2. **Locate baseline:**
   - **If a saved schema config exists** for this `{MARKET}/{ET}` → use it as the
     baseline.
   - **If no saved schema config exists** → bootstrap by reading the previous
     month's file:
     - Decrement `YYMM` **with year rollover** (e.g. `2610 → 2609`; `2601 →
       2512`). Never do naive string math (`2600` is wrong).
     - If the immediately previous month is missing, **search back up to N
       months** (N configurable, e.g. 6) until a readable file is found; if none,
       report "no baseline available."
     - Derive the schema from that previous month and use it as the baseline;
       optionally save it as the initial config.
3. **Compare** current vs baseline and produce a structured diff (see Req 2).
4. **Persist** the current schema to the schema config (versioned, keyed by
   `{MARKET}/{ET}`, tagged with the `YYMM` it was captured from) so it becomes
   the next baseline.

**Schema config — ASSUMPTION of shape:**
```json
{
  "market": "…",
  "et": "…",
  "captured_yymm": "2610",
  "columns": [
    { "name": "col_a", "order": 1, "type": "string" },
    { "name": "col_b", "order": 2, "type": "number" }
  ]
}
```

**RESOLVED (actual persisted shape, `core/partner_models.py`'s `PartnerSchemaSnapshot`):**
adds `partner_code` (see the status update above), plus `source_file_name`, `file_format`,
`encoding`, `delimiter`, `preamble_line_count`, `captured_at` — the last four purely
informational/diagnostic, never re-trusted as authoritative on the next run. The `columns`
list itself **is** the header signature the next run's header-location matches against.

---

## 4. Requirement 2 — Schema-change report (Python)

When Req 1 finds a difference, produce a clear, structured report of **previous
structure vs current structure**. Implemented in Python (deterministic — no AI
in this step).

Detect and report at least:
- **Added** column(s)
- **Removed** column(s)
- **Renamed** column(s) — best-effort (e.g. same position/type, different name).
  Flag renames as *candidates*, since rename vs (drop + add) is ambiguous.
- **Reordered** column(s)
- **Type change(s)** where types are determinable

Output: both a machine-readable diff (JSON) and a human-readable summary. Make it
clear this is a **detection/report** step, not a mutation step.

---

## 5. Requirement 3 — AI-assisted quick fix (FUTURE / experimental)

> Author's note: build Requirements 1 & 2 first; treat this as exploratory.

**Goal:** when a low-risk schema change is detected (e.g. a column rename), let
the user request a "quick fix" that reconciles the current file to the expected
schema.

**Safety constraints (non-negotiable — see rationale below):**
- **Never overwrite the partner's original source file.** Apply fixes to a
  **copy**, or store a **mapping/normalization config** that downstream reads
  honor.
- Always show a **dry-run diff** of exactly what would change before applying.
- Require **explicit human confirmation** before any write.
- Keep a **backup** and an audit record of every applied fix.
- **AI suggests, human approves.** AI proposes the mapping (e.g. "`custName` →
  `customer_name`"); it does not autonomously mutate data.

**Why not just rename the column back and re-save the original:**
- Destroys the record of what the partner actually sent (audit/compliance risk).
- If the rename reflects a *real* change in meaning, forcing the old name
  silently corrupts the data.
- Can break concurrent/production reads of the same file.

**OPEN:** exact fix types in scope for v1 (rename-remap only? reorder? added
column with default?), and whether the output is a corrected copy or a mapping
config consumed at read time.

---

## 6. Suggested implementation notes

- Language: Python (matches Req 1 & 2 being "done in Python").
- Config: single JSON for `partnerfiles_root` + a schema-config store keyed by
  `{MARKET}/{ET}`.
- Path building: `pathlib`/`os.path` with UNC-aware normalization; one helper
  used everywhere so local vs remote is transparent.
- Keep detection (Req 2) fully deterministic; isolate any AI use to Req 3 behind
  a confirmation gate.
- If files turn out to be SAS datasets, plan for `pyreadstat` (or a SAS bridge)
  instead of line reading — this is the single biggest fork in the design.
```
