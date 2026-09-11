"""Headless command-line entry point for SFVF.

Proves the backend (core/) has zero Gradio coupling — every operation app.py
exposes through buttons is also reachable here as a plain command.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from core.json_generator import apply_column_layout, build_profile, parse_layout_definition
from core.partner_config import load_partner_config
from core.partner_monitor import run_schema_check_report
from core.profile_manager import list_profiles, load_profile, save_profile
from core.profiler import (
    profile_file,
    profile_fixed_width_file,
    profile_fixed_width_file_from_colspecs,
    profile_json_file,
)
from core.report_writer import generate_reports
from core.schema_baseline_manager import list_baselines


def cmd_profile(args: argparse.Namespace) -> None:
    if args.file_type == "fixed-width":
        file_metadata, columns_metadata, _ = profile_fixed_width_file(
            args.sample_file, header_exists=not args.no_header
        )
    elif args.file_type == "json":
        file_metadata, columns_metadata = profile_json_file(args.sample_file)
    else:
        file_metadata, columns_metadata = profile_file(args.sample_file)

    if args.layout_file:
        column_names, colspecs = parse_layout_definition(args.layout_file)
        if colspecs is not None and args.file_type == "fixed-width":
            file_metadata, columns_metadata = profile_fixed_width_file_from_colspecs(
                args.sample_file, colspecs, header_exists=not args.no_header
            )
        columns_metadata = apply_column_layout(columns_metadata, column_names)

    profile = build_profile(
        profile_name=args.profile_name,
        file_metadata=file_metadata,
        columns_metadata=columns_metadata,
        version=args.version,
        description=args.description,
    )
    path = save_profile(profile, profiles_dir=Path(args.profiles_dir))
    print(f"Saved profile: {path} (file_type={profile.file_type.value})")


def cmd_validate(args: argparse.Namespace) -> None:
    profile = load_profile(Path(args.profile_path))
    paths = generate_reports(profile, args.file, output_dir=Path(args.output_dir))
    summary = json.loads(paths["summary_report"].read_text(encoding="utf-8"))
    print(json.dumps(summary, indent=2))
    for label, path in paths.items():
        print(f"{label}: {path}")


def cmd_list_profiles(args: argparse.Namespace) -> None:
    for profile in list_profiles(Path(args.profiles_dir)):
        print(f"{profile.profile_name} v{profile.version} ({profile.file_type.value})")


def cmd_partner_schema_check(args: argparse.Namespace) -> None:
    config = load_partner_config(Path(args.config))
    paths = run_schema_check_report(
        config,
        market=args.market,
        partner_code=args.partner_code,
        et=args.et,
        pattern=args.pattern,
        target_yymm=args.yymm,
        baselines_dir=Path(args.baselines_dir),
        output_dir=Path(args.output_dir),
    )
    print(paths["summary_report"].read_text(encoding="utf-8"))
    for label, path in paths.items():
        print(f"{label}: {path}")

    # Read the persisted diff back rather than holding a separate in-memory
    # copy, consistent with how the rest of this repo treats report files as
    # the single source of truth (see CLAUDE.md).
    diff_text = paths["diff_report"].read_text(encoding="utf-8")
    if diff_text != "null" and json.loads(diff_text).get("has_changes"):
        sys.exit(1)  # non-zero on real drift, so a scheduler/cron caller can alert on it


def cmd_partner_list_baselines(args: argparse.Namespace) -> None:
    for snapshot in list_baselines(Path(args.baselines_dir)):
        print(
            f"{snapshot.market}/{snapshot.partner_code}/{snapshot.et}: "
            f"captured_yymm={snapshot.captured_yymm} ({len(snapshot.columns)} columns, "
            f"format={snapshot.file_format}, preamble_lines={snapshot.preamble_line_count})"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Smart File Validation Framework CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    profile_parser = subparsers.add_parser(
        "profile", help="Profile a sample file and save a profile (no rules configured)"
    )
    profile_parser.add_argument("sample_file")
    profile_parser.add_argument("profile_name")
    profile_parser.add_argument(
        "--file-type",
        choices=["delimited", "fixed-width", "json"],
        default="delimited",
        help="delimited (CSV/pipe/tab, auto-detected), fixed-width, or json (flat array of objects)",
    )
    profile_parser.add_argument(
        "--no-header",
        action="store_true",
        help="fixed-width only: the sample file has no header row",
    )
    profile_parser.add_argument(
        "--layout-file",
        default=None,
        help=(
            "optional layout definition CSV ('column_name[,start,end]') to override "
            "detected column names (and colspecs, for fixed-width)"
        ),
    )
    profile_parser.add_argument("--version", default="1.0")
    profile_parser.add_argument("--description", default="")
    profile_parser.add_argument("--profiles-dir", default="profiles")
    profile_parser.set_defaults(func=cmd_profile)

    validate_parser = subparsers.add_parser("validate", help="Validate a file against a saved profile")
    validate_parser.add_argument("profile_path")
    validate_parser.add_argument("file")
    validate_parser.add_argument("--output-dir", default="reports")
    validate_parser.set_defaults(func=cmd_validate)

    list_parser = subparsers.add_parser("list-profiles", help="List saved profiles")
    list_parser.add_argument("--profiles-dir", default="profiles")
    list_parser.set_defaults(func=cmd_list_profiles)

    partner_check_parser = subparsers.add_parser(
        "partner-schema-check",
        help="Check a partner file's schema against its saved baseline (or bootstrap one) and report drift",
    )
    partner_check_parser.add_argument("--market", required=True)
    partner_check_parser.add_argument(
        "--partner-code", required=True, help="Partner sub-code between MARKET and ET, e.g. 'k031'"
    )
    partner_check_parser.add_argument("--et", required=True)
    partner_check_parser.add_argument(
        "--pattern", required=True, help="Filename pattern with a YYMM placeholder, e.g. 'YYMM.M*'"
    )
    partner_check_parser.add_argument("--yymm", required=True, help="Target year-month, e.g. '2610'")
    partner_check_parser.add_argument("--config", default="config/partner_config.json")
    partner_check_parser.add_argument("--baselines-dir", default="partner_baselines")
    partner_check_parser.add_argument("--output-dir", default="reports/partner_schema")
    partner_check_parser.set_defaults(func=cmd_partner_schema_check)

    partner_list_parser = subparsers.add_parser(
        "partner-list-baselines", help="List saved partner schema baselines"
    )
    partner_list_parser.add_argument("--baselines-dir", default="partner_baselines")
    partner_list_parser.set_defaults(func=cmd_partner_list_baselines)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
