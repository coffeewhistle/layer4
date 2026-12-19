from __future__ import annotations

import argparse
import json
import sys

from layer4.analyzer import analyze_model
from layer4.calibration import append_measurement
from layer4.orca_plugin import (
    DEFAULT_BASE_PROCESS_PRESET,
    write_process_override_profile,
)
from layer4.rules import evaluate_rules
from layer4.validator import validate_repo_data
from layer4.vision import build_inspection_prompt, load_defects


def _cmd_analyze(args: argparse.Namespace) -> int:
    report = analyze_model(args.model)
    overrides, matched = evaluate_rules(report.flags, filament=args.filament)

    payload = {
        "model": str(args.model),
        "filament": args.filament.lower(),
        "analysis": report.to_dict(),
        "recommended_overrides": overrides,
        "matched_rules": [
            {
                "id": m.id,
                "reason": m.reason,
                "source": m.source,
                "overrides": m.overrides,
            }
            for m in matched
        ],
    }

    if args.export_overrides:
        preset_name = args.preset_name or f"layer4-{args.filament.strip().lower()}-overrides"
        write_process_override_profile(
            args.export_overrides,
            overrides,
            preset_name=preset_name,
            base_preset=args.base_preset,
        )

    print(json.dumps(payload, indent=2))
    return 0


def _cmd_inspect_prompt(args: argparse.Namespace) -> int:
    print(json.dumps(build_inspection_prompt(args.stage), indent=2))
    return 0


def _cmd_defects(_: argparse.Namespace) -> int:
    print(json.dumps(load_defects(), indent=2))
    return 0


def _cmd_validate(_: argparse.Namespace) -> int:
    errors = validate_repo_data()
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print("OK: all data schemas, OrcaSlicer keys, sources, and roadmap items are valid.")
    return 0


def _cmd_log_measurement(args: argparse.Namespace) -> int:
    entry = append_measurement(
        args.log,
        feature=args.feature,
        expected_mm=args.expected,
        actual_mm=args.actual,
        filament=args.filament,
        printer=args.printer,
        notes=args.notes,
    )
    print(json.dumps(entry, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="layer4",
        description="Pre-flight geometry checks, OrcaSlicer rules, and Layer 4 inspection.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser("analyze", help="Analyze an STL or 3MF model and suggest OrcaSlicer overrides.")
    p_analyze.add_argument("model", help="Path to an STL (.stl) or 3MF (.3mf) file.")
    p_analyze.add_argument("--filament", default="pla", help="Filament type (e.g. pla, petg, abs, asa).")
    p_analyze.add_argument(
        "--export-overrides",
        help=(
            "Optional path to write a loadable OrcaSlicer process override preset JSON. "
            "Place the file inside an OrcaSlicer user '<profile>/process/' folder before "
            "passing it to --load-settings."
        ),
    )
    p_analyze.add_argument(
        "--base-preset",
        default=DEFAULT_BASE_PROCESS_PRESET,
        help=(
            "Installed OrcaSlicer process preset that the exported override preset inherits "
            f"(default: '{DEFAULT_BASE_PROCESS_PRESET}')."
        ),
    )
    p_analyze.add_argument(
        "--preset-name",
        help="Display name inside the exported OrcaSlicer process preset (default: layer4-<filament>-overrides).",
    )
    p_analyze.set_defaults(func=_cmd_analyze)

    p_prompt = sub.add_parser("inspect-prompt", help="Print standardized vision inspection prompt + schema.")
    p_prompt.add_argument("--stage", choices=["layer4", "final"], required=True)
    p_prompt.set_defaults(func=_cmd_inspect_prompt)

    p_defects = sub.add_parser("defects", help="List known print defects and OrcaSlicer keys.")
    p_defects.set_defaults(func=_cmd_defects)

    p_validate = sub.add_parser("validate", help="Validate rules, defects, keys, and roadmap JSON.")
    p_validate.set_defaults(func=_cmd_validate)

    p_log = sub.add_parser("log-measurement", help="Record a caliper measurement in a local JSONL log.")
    p_log.add_argument("--log", default="calibration_log.jsonl")
    p_log.add_argument("--feature", required=True, help="e.g. outer_x, outer_y, hole_m3")
    p_log.add_argument("--expected", type=float, required=True)
    p_log.add_argument("--actual", type=float, required=True)
    p_log.add_argument("--filament", default="pla")
    p_log.add_argument("--printer", default="bambu-p1s")
    p_log.add_argument("--notes", default="")
    p_log.set_defaults(func=_cmd_log_measurement)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
