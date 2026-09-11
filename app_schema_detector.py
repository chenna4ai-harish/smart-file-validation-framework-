"""Gradio UI for the PartnerFiles Schema Monitor — presentation only, POC.

Same UI/Backend Decoupling principle as app.py (see CLAUDE.md): every handler
here only collects inputs, calls a function from core/, and renders the
result. No path resolution, schema reading, diffing, or baseline persistence
logic lives here — that's all core/partner_config.py, core/partner_paths.py,
core/schema_readers.py, core/schema_diff.py, core/schema_baseline_manager.py,
and core/partner_monitor.py.

Deliberately a separate file/entry point from app.py — independent of SFVF's
UI, wired to a different backend (the Schema Monitor, not SFVF), so the two
features' UIs can be run, iterated on, and eventually deployed independently.
"""

from __future__ import annotations

from pathlib import Path

import gradio as gr
import pandas as pd

from core.partner_config import DEFAULT_CONFIG_PATH, PartnerConfigNotFoundError, load_partner_config
from core.partner_monitor import DEFAULT_OUTPUT_DIR, NoMatchingFilesError, run_schema_check_report
from core.partner_paths import PartnerPathError
from core.schema_baseline_manager import DEFAULT_BASELINES_DIR, list_baselines
from core.schema_readers import HeaderNotFoundError, LowConfidenceHeaderError, SchemaReadError

# --- Tab 1: Schema Check ---


def handle_schema_check(
    market: str,
    partner_code: str,
    et: str,
    pattern: str,
    target_yymm: str,
    config_path: str,
    baselines_dir: str,
    output_dir: str,
):
    if not market or not partner_code or not et or not pattern or not target_yymm:
        raise gr.Error(
            "Market, Partner Code, ET, Filename Pattern, and Target YYMM are all required."
        )

    try:
        config = load_partner_config(Path(config_path))
        paths = run_schema_check_report(
            config,
            market=market,
            partner_code=partner_code,
            et=et,
            pattern=pattern,
            target_yymm=target_yymm,
            baselines_dir=Path(baselines_dir),
            output_dir=Path(output_dir),
        )
    except (
        PartnerConfigNotFoundError,
        PartnerPathError,
        NoMatchingFilesError,
        SchemaReadError,
        ValueError,
    ) as exc:
        raise gr.Error(str(exc)) from exc
    except LowConfidenceHeaderError as exc:
        raise gr.Error(
            f"Couldn't confidently locate the header on a first read (cold start) — "
            f"no baseline was saved. {exc.result.message} Candidate lines were written "
            f"to summary.txt/diff.json under {output_dir} — review them, then either "
            f"re-run once the file is less ambiguous or add an explicit header_overrides "
            f"entry for this source in the config."
        ) from exc
    except HeaderNotFoundError as exc:
        raise gr.Error(
            f"Could not relocate this source's header against its saved baseline — "
            f"{exc.result.message}"
        ) from exc

    summary_text = paths["summary_report"].read_text(encoding="utf-8")
    diff_text = paths["diff_report"].read_text(encoding="utf-8")

    return summary_text, diff_text, str(paths["summary_report"]), str(paths["diff_report"])


# --- Tab 2: Saved Baselines ---


def handle_list_baselines(baselines_dir: str):
    snapshots = list_baselines(Path(baselines_dir))
    rows = [
        {
            "Market": s.market,
            "Partner Code": s.partner_code,
            "ET": s.et,
            "Captured YYMM": s.captured_yymm,
            "Columns": len(s.columns),
            "Format": s.file_format,
            "Preamble Lines": s.preamble_line_count,
            "Source File": s.source_file_name,
        }
        for s in snapshots
    ]
    return pd.DataFrame(
        rows,
        columns=[
            "Market",
            "Partner Code",
            "ET",
            "Captured YYMM",
            "Columns",
            "Format",
            "Preamble Lines",
            "Source File",
        ],
    )


with gr.Blocks(title="PartnerFiles Schema Monitor") as demo:
    gr.Markdown("# PartnerFiles Schema Monitor (POC)")
    gr.Markdown(
        "Part of the **Schema Drift Detection** project — see "
        "`partnerfiles_schema_monitor_spec.md` for the full requirements, and "
        "`TECHNICAL_DOCUMENTATION.md` Part II for the execution-flow reference."
    )

    with gr.Tab("1. Schema Check"):
        with gr.Row():
            market_input = gr.Textbox(label="Market", placeholder="US")
            partner_code_input = gr.Textbox(label="Partner Code", placeholder="k031")
            et_input = gr.Textbox(label="ET", placeholder="UNP")
        with gr.Row():
            pattern_input = gr.Textbox(
                label="Filename Pattern (YYMM is resolved to the target month)",
                placeholder="YYMM.M*",
            )
            yymm_input = gr.Textbox(label="Target YYMM", placeholder="2610")

        with gr.Accordion("Advanced (paths — sensible defaults already filled in)", open=False):
            config_path_input = gr.Textbox(label="Config Path", value=str(DEFAULT_CONFIG_PATH))
            baselines_dir_input = gr.Textbox(
                label="Baselines Directory", value=str(DEFAULT_BASELINES_DIR)
            )
            output_dir_input = gr.Textbox(
                label="Report Output Directory", value=str(DEFAULT_OUTPUT_DIR)
            )

        check_button = gr.Button("Check Schema", variant="primary")

        gr.Markdown("### Summary")
        summary_output = gr.Textbox(lines=8, interactive=False, show_label=False)

        gr.Markdown("### Structured Diff")
        diff_output = gr.Code(label="diff.json", language="json")

        with gr.Row():
            summary_download = gr.File(label="Download summary.txt", interactive=False)
            diff_download = gr.File(label="Download diff.json", interactive=False)

        check_button.click(
            handle_schema_check,
            inputs=[
                market_input,
                partner_code_input,
                et_input,
                pattern_input,
                yymm_input,
                config_path_input,
                baselines_dir_input,
                output_dir_input,
            ],
            outputs=[summary_output, diff_output, summary_download, diff_download],
        )

    with gr.Tab("2. Saved Baselines") as baselines_tab:
        baselines_dir_list_input = gr.Textbox(
            label="Baselines Directory", value=str(DEFAULT_BASELINES_DIR)
        )
        refresh_button = gr.Button("Refresh")
        baselines_table_output = gr.Dataframe(interactive=False)

        refresh_button.click(
            handle_list_baselines,
            inputs=[baselines_dir_list_input],
            outputs=[baselines_table_output],
        )
        baselines_tab.select(
            handle_list_baselines,
            inputs=[baselines_dir_list_input],
            outputs=[baselines_table_output],
        )


if __name__ == "__main__":
    # Different port than app.py's default (7860) so both POC UIs can run
    # side by side without a conflict.
    demo.launch(server_port=7861)
