from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from layer4.analyzer import analyze_model
from layer4.calibration import append_measurement, recommend_compensation
from layer4.orca_plugin import (
    DEFAULT_BASE_PROCESS_PRESET,
    write_process_override_profile,
)
from layer4.rules import evaluate_rules
from layer4.validator import validate_repo_data
from layer4.vision import (
    InspectionValidation,
    build_inspection_prompt,
    load_defects,
    validate_inspection_response,
)


def _analysis_warnings(report) -> list[str]:
    warnings: list[str] = []
    if "floating_island_risk" in report.flags:
        min_height = report.floating_island_min_height_mm or 0.0
        warnings.append(
            f"Floating-island warning: {report.floating_island_count} horizontal downward-facing "
            f"surface(s) ({report.floating_island_area_mm2:.1f} mm² total) sit "
            f"{min_height:.2f} mm above the build plate and will print in mid-air without support."
        )
    return warnings


def _cmd_analyze(args: argparse.Namespace) -> int:
    report = analyze_model(
        args.model,
        thin_wall_threshold_mm=args.thin_wall_threshold,
        floating_island_height_threshold_mm=args.floating_island_height_threshold,
    )
    overrides, matched = evaluate_rules(report.flags, filament=args.filament)

    payload = {
        "model": str(args.model),
        "filament": args.filament.lower(),
        "analysis": report.to_dict(),
        "warnings": _analysis_warnings(report),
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


def _cmd_validate_inspection(args: argparse.Namespace) -> int:
    try:
        text = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
        payload = json.loads(text)
    except OSError as error:
        result = InspectionValidation(
            ok=False,
            stage=args.stage,
            verdict=None,
            recommended_action=None,
            errors=[f"cannot read inspection input: {error}"],
            warnings=[],
            findings=[],
            defect_ids=[],
            recommended_overrides={},
        )
        print(json.dumps(result.to_dict(), indent=2))
        return 1
    except json.JSONDecodeError as error:
        result = InspectionValidation(
            ok=False,
            stage=args.stage,
            verdict=None,
            recommended_action=None,
            errors=[f"inspection input is not valid JSON: {error.msg}"],
            warnings=[],
            findings=[],
            defect_ids=[],
            recommended_overrides={},
        )
        print(json.dumps(result.to_dict(), indent=2))
        return 1

    result = validate_inspection_response(
        payload,
        stage=args.stage,
        filament=args.filament,
    )
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.ok else 1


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


def _cmd_recommend_compensation(args: argparse.Namespace) -> int:
    payload = recommend_compensation(
        args.log,
        filament=args.filament,
        min_samples=args.min_samples,
    )
    print(json.dumps(payload, indent=2))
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
        "--thin-wall-threshold",
        type=float,
        default=0.8,
        help="Thin-wall risk threshold in millimetres (default: 0.8).",
    )
    p_analyze.add_argument(
        "--floating-island-height-threshold",
        type=float,
        default=0.4,
        help=(
            "Height above the build plate (in mm) at which a downward-facing "
            "surface counts as a floating island (default: 0.4)."
        ),
    )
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

    p_rec = sub.add_parser(
        "recommend-compensation",
        help="Compute xy_hole_compensation / xy_contour_compensation from a calibration log.",
    )
    p_rec.add_argument("--log", default="calibration_log.jsonl")
    p_rec.add_argument(
        "--filament",
        default=None,
        help="Only use measurements recorded for this filament (e.g. pla, petg).",
    )
    p_rec.add_argument(
        "--min-samples",
        type=int,
        default=1,
        help="Minimum measurements required per feature class before recommending (default: 1).",
    )
    p_rec.set_defaults(func=_cmd_recommend_compensation)

    p_validate_inspection = sub.add_parser(
        "validate-inspection",
        help="Validate a vision inspection JSON response and map defects to OrcaSlicer overrides.",
    )
    p_validate_inspection.add_argument(
        "input",
        nargs="?",
        default="-",
        help="Path to inspection JSON file, or '-' to read stdin (default: stdin).",
    )
    p_validate_inspection.add_argument(
        "--stage",
        choices=["layer4", "final"],
        help="Expected inspection stage; defaults to the stage in the payload.",
    )
    p_validate_inspection.add_argument("--filament", default="pla", help="Filament type (e.g. pla, abs).")
    p_validate_inspection.set_defaults(func=_cmd_validate_inspection)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
