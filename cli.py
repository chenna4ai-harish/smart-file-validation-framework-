"""Headless command-line entry point for SFVF.

Proves the backend (src/) has zero Gradio coupling — every operation app.py
exposes through buttons is also reachable here as a plain command.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.json_generator import apply_column_layout, build_profile, parse_layout_definition
from src.profile_manager import list_profiles, load_profile, save_profile
from src.profiler import (
    profile_file,
    profile_fixed_width_file,
    profile_fixed_width_file_from_colspecs,
    profile_json_file,
)
from src.report_writer import generate_reports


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

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
