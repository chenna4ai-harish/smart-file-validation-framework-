"""Gradio UI for SFVF — presentation only.

Per the UI/Backend Decoupling principle (requirements.md), every handler here
only collects inputs, calls a backend function from core/, and renders the
result. No parsing, validation, or rule logic lives in this file. Previews of
generated reports are read back from the files the backend just persisted, so
the on-screen preview and the downloadable file can never drift apart.
"""

from __future__ import annotations

import json
from pathlib import Path

import gradio as gr
import pandas as pd

from core.json_generator import (
    apply_column_layout,
    build_profile,
    build_rule_table,
    colspecs_to_text,
    parse_colspecs_text,
    parse_layout_definition,
    parse_rule_table,
    parse_unique_constraints,
)
from core.profile_manager import (
    ProfileNotFoundError,
    clone_profile,
    delete_profile,
    list_profiles_with_paths,
    load_profile,
    save_profile,
)
from core.models import FileType
from core.profiler import (
    ProfilingError,
    profile_file,
    profile_fixed_width_file,
    profile_fixed_width_file_from_colspecs,
    profile_json_file,
)
from core.report_writer import DEFAULT_REPORTS_DIR, generate_reports
from core.validator import SchemaMismatchError

PREVIEW_ROW_LIMIT = 100
FILE_TYPE_CHOICES = ["Delimited (CSV / Pipe / Tab — auto-detected)", "Fixed Width", "JSON"]


# --- Screen 1: Profile Creator ---


def handle_detect_metadata(
    sample_file: str | None,
    file_type_choice: str,
    header_exists: bool,
    layout_file: str | None,
):
    if not sample_file:
        raise gr.Error("Upload a sample file first.")
    try:
        if file_type_choice == "Fixed Width":
            file_metadata, columns_metadata, _ = profile_fixed_width_file(
                sample_file, header_exists=header_exists
            )
        elif file_type_choice == "JSON":
            file_metadata, columns_metadata = profile_json_file(sample_file)
        else:
            file_metadata, columns_metadata = profile_file(sample_file)

        if layout_file:
            column_names, colspecs = parse_layout_definition(layout_file)
            if colspecs is not None and file_type_choice == "Fixed Width":
                file_metadata, columns_metadata = profile_fixed_width_file_from_colspecs(
                    sample_file, colspecs, header_exists=header_exists
                )
            columns_metadata = apply_column_layout(columns_metadata, column_names)
    except (ProfilingError, ValueError) as exc:
        raise gr.Error(str(exc)) from exc

    file_info_df = pd.DataFrame([file_metadata.model_dump()])
    columns_info_df = pd.DataFrame([c.model_dump() for c in columns_metadata])
    rule_table = build_rule_table(columns_metadata)
    colspecs_text = colspecs_to_text(file_metadata.colspecs)

    state = {"file_metadata": file_metadata, "columns_metadata": columns_metadata}
    return state, file_info_df, columns_info_df, rule_table, colspecs_text


def handle_save_profile(
    state: dict,
    profile_name: str,
    version: str,
    description: str,
    rule_table: pd.DataFrame,
    unique_constraints_text: str,
    colspecs_text: str,
):
    if not state:
        raise gr.Error("Detect metadata from a sample file before saving a profile.")
    if not profile_name:
        raise gr.Error("Profile name is required.")

    column_rules = parse_rule_table(rule_table)
    unique_constraints = parse_unique_constraints(unique_constraints_text)

    file_metadata = state["file_metadata"]
    if file_metadata.file_type == FileType.FIXED_WIDTH:
        file_metadata.colspecs = parse_colspecs_text(colspecs_text)

    profile = build_profile(
        profile_name=profile_name,
        file_metadata=file_metadata,
        columns_metadata=state["columns_metadata"],
        column_rules=column_rules,
        unique_constraints=unique_constraints,
        version=version or "1.0",
        description=description or "",
    )
    saved_path = save_profile(profile)
    return f"Saved profile: {saved_path}", str(saved_path)


# --- Screen 2: Profile Management ---


def _profiles_table():
    pairs = list_profiles_with_paths()
    rows = [
        {"Profile": p.profile_name, "Version": p.version, "File Type": p.file_type.value}
        for _, p in pairs
    ]
    choices = [f"{p.profile_name} v{p.version}" for _, p in pairs]
    path_by_choice = {f"{p.profile_name} v{p.version}": path for path, p in pairs}
    return pd.DataFrame(rows, columns=["Profile", "Version", "File Type"]), choices, path_by_choice


def handle_refresh_profiles():
    table, choices, path_by_choice = _profiles_table()
    return table, gr.update(choices=choices, value=None), path_by_choice


def handle_load_profile(selected: str | None, path_by_choice: dict):
    if not selected or selected not in path_by_choice:
        raise gr.Error("Select a profile first.")
    profile = load_profile(path_by_choice[selected])
    return profile.model_dump_json(indent=2)


def handle_delete_profile(selected: str | None, path_by_choice: dict):
    if not selected or selected not in path_by_choice:
        raise gr.Error("Select a profile first.")
    try:
        delete_profile(path_by_choice[selected])
    except ProfileNotFoundError as exc:
        raise gr.Error(str(exc)) from exc
    table, choices, new_path_by_choice = _profiles_table()
    return table, gr.update(choices=choices, value=None), new_path_by_choice, f"Deleted: {selected}"


def handle_clone_profile(
    selected: str | None, path_by_choice: dict, new_name: str, new_version: str
):
    if not selected or selected not in path_by_choice:
        raise gr.Error("Select a profile first.")
    if not new_name:
        raise gr.Error("New profile name is required to clone.")
    cloned_path = clone_profile(
        path_by_choice[selected], new_profile_name=new_name, new_version=new_version or "1.0"
    )
    table, choices, new_path_by_choice = _profiles_table()
    return table, gr.update(choices=choices, value=None), new_path_by_choice, f"Cloned to: {cloned_path}"


# --- Screen 3: File Validation ---


def handle_validate_file(selected: str | None, path_by_choice: dict, incoming_file: str | None):
    if not selected or selected not in path_by_choice:
        raise gr.Error("Select a profile first.")
    if not incoming_file:
        raise gr.Error("Upload a file to validate.")

    profile = load_profile(path_by_choice[selected])
    run_dir = DEFAULT_REPORTS_DIR / f"{profile.profile_name}_{Path(incoming_file).stem}"

    try:
        paths = generate_reports(profile, incoming_file, output_dir=run_dir)
    except (SchemaMismatchError, ProfilingError) as exc:
        raise gr.Error(str(exc)) from exc

    summary_dict = json.loads(paths["summary_report"].read_text(encoding="utf-8"))
    summary_dict["error_distribution"] = json.dumps(summary_dict["error_distribution"])
    summary_dict["error_distribution_by_column"] = json.dumps(
        summary_dict["error_distribution_by_column"]
    )
    summary_df = pd.DataFrame(list(summary_dict.items()), columns=["Field", "Value"])

    preview_kwargs = {"dtype": str, "keep_default_na": False, "na_filter": False}
    error_preview = pd.read_csv(paths["error_report"], **preview_kwargs).head(PREVIEW_ROW_LIMIT)
    passed_preview = pd.read_csv(paths["passed_records"], **preview_kwargs).head(PREVIEW_ROW_LIMIT)

    return (
        summary_df,
        error_preview,
        passed_preview,
        str(paths["error_report"]),
        str(paths["passed_records"]),
        str(paths["summary_report"]),
    )


def handle_refresh_validation_profiles():
    _, choices, path_by_choice = _profiles_table()
    return gr.update(choices=choices, value=None), path_by_choice


with gr.Blocks(title="Smart File Validation Framework") as demo:
    gr.Markdown("# Smart File Validation Framework (POC)")

    with gr.Tab("1. Profile Creator"):
        creator_state = gr.State({})

        sample_file_input = gr.File(
            label="Upload Sample File", file_types=[".csv", ".txt", ".json"]
        )
        with gr.Row():
            file_type_input = gr.Dropdown(
                label="File Type",
                choices=FILE_TYPE_CHOICES,
                value=FILE_TYPE_CHOICES[0],
            )
            header_exists_input = gr.Checkbox(
                label="Header Row Present (Fixed Width only)", value=True
            )
        layout_file_input = gr.File(
            label=(
                "Layout Definition CSV (optional — 'column_name[,start,end]'; use for "
                "headerless files, or to override auto-detected column names/positions)"
            ),
            file_types=[".csv"],
        )
        detect_button = gr.Button("Detect Metadata", variant="primary")

        gr.Markdown("### File Metadata")
        file_info_output = gr.Dataframe(interactive=False)

        gr.Markdown("### Column Metadata (detected)")
        columns_info_output = gr.Dataframe(interactive=False)

        gr.Markdown(
            "### Column Positions (Fixed Width only — 'start-end' per column, comma-separated; "
            "auto-detected from whitespace gaps, edit if detection looks wrong)"
        )
        colspecs_input = gr.Textbox(placeholder="0-10,11-21,22-30")

        gr.Markdown("### Validation Rules (edit per column)")
        rule_table_output = gr.Dataframe(interactive=True)

        gr.Markdown("### Unique Constraints (one per line, comma-separated for composite keys)")
        unique_constraints_input = gr.Textbox(lines=3, placeholder="Customer_ID\nOrder_ID, Line_Number")

        with gr.Row():
            profile_name_input = gr.Textbox(label="Profile Name")
            version_input = gr.Textbox(label="Version", value="1.0")
        description_input = gr.Textbox(label="Description")

        save_button = gr.Button("Save Profile", variant="primary")
        save_status_output = gr.Markdown()
        saved_profile_file = gr.File(label="Download Saved Profile JSON", interactive=False)

        detect_button.click(
            handle_detect_metadata,
            inputs=[sample_file_input, file_type_input, header_exists_input, layout_file_input],
            outputs=[
                creator_state,
                file_info_output,
                columns_info_output,
                rule_table_output,
                colspecs_input,
            ],
        )
        save_button.click(
            handle_save_profile,
            inputs=[
                creator_state,
                profile_name_input,
                version_input,
                description_input,
                rule_table_output,
                unique_constraints_input,
                colspecs_input,
            ],
            outputs=[save_status_output, saved_profile_file],
        )

    with gr.Tab("2. Profile Management") as management_tab:
        path_by_choice_state = gr.State({})

        profiles_table_output = gr.Dataframe(interactive=False)
        refresh_button = gr.Button("Refresh")

        profile_selector = gr.Dropdown(label="Select Profile", choices=[])

        with gr.Row():
            load_button = gr.Button("Load (View JSON)")
            delete_button = gr.Button("Delete")

        loaded_profile_json = gr.Code(label="Profile JSON", language="json")

        with gr.Row():
            clone_name_input = gr.Textbox(label="New Profile Name")
            clone_version_input = gr.Textbox(label="New Version", value="1.0")
        clone_button = gr.Button("Clone")
        management_status_output = gr.Markdown()

        management_tab.select(
            handle_refresh_profiles,
            outputs=[profiles_table_output, profile_selector, path_by_choice_state],
        )
        refresh_button.click(
            handle_refresh_profiles,
            outputs=[profiles_table_output, profile_selector, path_by_choice_state],
        )
        load_button.click(
            handle_load_profile,
            inputs=[profile_selector, path_by_choice_state],
            outputs=[loaded_profile_json],
        )
        delete_button.click(
            handle_delete_profile,
            inputs=[profile_selector, path_by_choice_state],
            outputs=[
                profiles_table_output,
                profile_selector,
                path_by_choice_state,
                management_status_output,
            ],
        )
        clone_button.click(
            handle_clone_profile,
            inputs=[profile_selector, path_by_choice_state, clone_name_input, clone_version_input],
            outputs=[
                profiles_table_output,
                profile_selector,
                path_by_choice_state,
                management_status_output,
            ],
        )

    with gr.Tab("3. File Validation") as validation_tab:
        validation_path_by_choice_state = gr.State({})

        validation_profile_selector = gr.Dropdown(label="Select Validation Profile", choices=[])
        incoming_file_input = gr.File(
            label="Upload File to Validate", file_types=[".csv", ".txt", ".json"]
        )
        validate_button = gr.Button("Validate", variant="primary")

        gr.Markdown("### Validation Summary")
        summary_output = gr.Dataframe(interactive=False)

        gr.Markdown(f"### Error Details (first {PREVIEW_ROW_LIMIT} rows)")
        error_preview_output = gr.Dataframe(interactive=False)

        gr.Markdown(f"### Passed Records (first {PREVIEW_ROW_LIMIT} rows)")
        passed_preview_output = gr.Dataframe(interactive=False)

        with gr.Row():
            error_report_download = gr.File(label="Download Error Report", interactive=False)
            passed_records_download = gr.File(label="Download Passed Records", interactive=False)
            summary_report_download = gr.File(label="Download Summary Report", interactive=False)

        validation_tab.select(
            handle_refresh_validation_profiles,
            outputs=[validation_profile_selector, validation_path_by_choice_state],
        )
        validate_button.click(
            handle_validate_file,
            inputs=[validation_profile_selector, validation_path_by_choice_state, incoming_file_input],
            outputs=[
                summary_output,
                error_preview_output,
                passed_preview_output,
                error_report_download,
                passed_records_download,
                summary_report_download,
            ],
        )


if __name__ == "__main__":
    demo.launch()
