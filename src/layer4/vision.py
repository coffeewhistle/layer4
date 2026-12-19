from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from layer4.paths import data_dir
from layer4.rules import evaluate_rules

VALID_SEVERITIES = frozenset({"low", "medium", "high"})
VALID_VERDICTS = frozenset({"pass", "warn", "fail"})
VALID_ACTIONS = frozenset({"continue", "pause_and_check", "adjust_and_reprint"})
VALID_STAGES = frozenset({"layer4", "final"})

# Defects that map onto analyzer flags reuse the sourced tuning rules in
# data/rules/core.json via evaluate_rules (so filament-aware values, e.g. the
# wider ABS brim, are preserved).
_DEFECT_FLAG_MAP: dict[str, list[str]] = {
    "corner_lifting": ["sharp_corner_warp_risk"],
    "drooping_overhangs": ["overhang_risk"],
}

# Remaining defects use starter overrides aligned with existing rule values and
# OrcaSlicer defaults: first-layer speeds mirror data/rules/core.json,
# retraction 0.8 mm is the direct-drive default, elephant-foot compensation
# 0.15 mm is the bundled process-template default, and hole compensation
# starts at a 0.1 mm increment to adjust after caliper checks.
_DEFECT_DIRECT_OVERRIDES: dict[str, dict[str, str]] = {
    "poor_first_layer_adhesion": {
        "brim_width": "5",
        "initial_layer_speed": "30",
        "initial_layer_infill_speed": "45",
    },
    "stringing": {"retraction_length": "0.8"},
    "elephant_foot": {"elefant_foot_compensation": "0.15"},
    "tight_holes": {"xy_hole_compensation": "0.1"},
}


@dataclass(frozen=True)
class InspectionValidation:
    """Result of validating one vision-model inspection response."""

    ok: bool
    stage: str | None
    verdict: str | None
    recommended_action: str | None
    errors: list[str]
    warnings: list[str]
    findings: list[dict]
    defect_ids: list[str]
    recommended_overrides: dict[str, str]

    def to_dict(self) -> dict:
        return asdict(self)


def load_defects(path: Path | None = None) -> list[dict]:
    target = path or (data_dir() / "defects.json")
    return json.loads(target.read_text(encoding="utf-8"))


def build_inspection_prompt(stage: str) -> dict:
    """Return a standardized prompt and JSON schema for vision checkpoints."""
    if stage not in {"layer4", "final"}:
        raise ValueError(f"Unsupported stage '{stage}'. Choose 'layer4' or 'final'.")

    defects = [
        d for d in load_defects()
        if d.get("stage") in {stage, "both"}
    ]
    defect_ids = [d["id"] for d in defects]

    if stage == "layer4":
        focus = (
            "Inspect this 3D printer bed photo captured around the end of layer 4. "
            "Look specifically for corner lifting/warping, detached perimeters, poor "
            "first-layer squish, or loose strands dragged by the nozzle."
        )
    else:
        focus = (
            "Inspect this finished 3D print photo. Look for warping at the base, "
            "drooping overhangs, stringing/oozing, elephant foot, and visible surface defects."
        )

    return {
        "stage": stage,
        "instructions": (
            f"{focus} Only report defects visible in the image using IDs from "
            f"{defect_ids}. Respond strictly with JSON matching `response_schema`."
        ),
        "allowed_defect_ids": defect_ids,
        "response_schema": {
            "stage": stage,
            "verdict": "pass | warn | fail",
            "findings": [
                {
                    "defect_id": "string (one of allowed_defect_ids)",
                    "severity": "low | medium | high",
                    "confidence": "number (0.0 to 1.0)",
                    "observation": "short plain-English description of what is visible",
                }
            ],
            "recommended_action": "continue | pause_and_check | adjust_and_reprint",
        },
    }


# When multiple valid defects touch the same numeric override, keep the more
# conservative value regardless of finding order (wider brim, slower first layer).
_MAX_OVERRIDE_KEYS = frozenset({"brim_width"})
_MIN_OVERRIDE_KEYS = frozenset({"initial_layer_speed", "initial_layer_infill_speed"})


def _merge_overrides(target: dict[str, str], incoming: dict[str, str]) -> None:
    for key, value in incoming.items():
        if key not in target:
            target[key] = value
            continue
        if key in _MAX_OVERRIDE_KEYS or key in _MIN_OVERRIDE_KEYS:
            try:
                cur_num = float(target[key])
                new_num = float(value)
            except ValueError:
                target[key] = value
                continue
            if (key in _MAX_OVERRIDE_KEYS and new_num > cur_num) or (
                key in _MIN_OVERRIDE_KEYS and new_num < cur_num
            ):
                target[key] = value
        else:
            target[key] = value


def _overrides_for_defect(defect_id: str, filament: str) -> dict[str, str]:
    flags = _DEFECT_FLAG_MAP.get(defect_id)
    if flags:
        overrides, _matched = evaluate_rules(flags, filament=filament)
        return overrides
    return dict(_DEFECT_DIRECT_OVERRIDES.get(defect_id, {}))


def validate_inspection_response(
    payload: object,
    *,
    stage: str | None = None,
    filament: str = "pla",
    defects: list[dict] | None = None,
) -> InspectionValidation:
    """Validate a Layer 4/final vision response and map defects to overrides.

    The expected shape is the ``response_schema`` returned by
    :func:`build_inspection_prompt`. Defect IDs must exist in
    ``data/defects.json`` and be allowed at the effective stage; severities,
    verdicts, actions, and confidences are checked against that schema.
    Only individually valid findings contribute to ``recommended_overrides``.
    """
    errors: list[str] = []
    warnings: list[str] = []
    valid_findings: list[dict] = []

    if not isinstance(payload, dict):
        return InspectionValidation(
            ok=False,
            stage=stage,
            verdict=None,
            recommended_action=None,
            errors=["payload must be a JSON object matching the inspection response schema."],
            warnings=warnings,
            findings=[],
            defect_ids=[],
            recommended_overrides={},
        )

    if stage is not None and stage not in VALID_STAGES:
        raise ValueError(f"Unsupported stage '{stage}'. Choose 'layer4' or 'final'.")

    raw_stage = payload.get("stage")
    if not isinstance(raw_stage, str) or raw_stage not in VALID_STAGES:
        errors.append("stage must be 'layer4' or 'final'.")
        effective_stage = stage
    elif stage is not None and raw_stage != stage:
        errors.append(f"stage '{raw_stage}' does not match expected stage '{stage}'.")
        effective_stage = stage
    else:
        effective_stage = raw_stage

    verdict = payload.get("verdict")
    if not isinstance(verdict, str) or verdict not in VALID_VERDICTS:
        errors.append("verdict must be one of 'pass', 'warn', or 'fail'.")
        verdict = None

    action = payload.get("recommended_action")
    if not isinstance(action, str) or action not in VALID_ACTIONS:
        errors.append(
            "recommended_action must be one of 'continue', 'pause_and_check', or 'adjust_and_reprint'."
        )
        action = None

    defects_by_id = {d.get("id"): d for d in (defects if defects is not None else load_defects())}
    raw_findings = payload.get("findings")
    if not isinstance(raw_findings, list):
        errors.append("findings must be a list (possibly empty).")
        raw_findings = []

    seen_defect_ids: set[str] = set()
    for index, finding in enumerate(raw_findings):
        label = f"findings[{index}]"
        if not isinstance(finding, dict):
            errors.append(f"{label} must be an object.")
            continue
        errors_before = len(errors)

        defect_id = finding.get("defect_id")
        if not isinstance(defect_id, str) or not defect_id.strip():
            errors.append(f"{label}.defect_id must be a non-empty string.")
            defect_id = ""
        else:
            defect_id = defect_id.strip()
            defect = defects_by_id.get(defect_id)
            if defect is None:
                errors.append(f"{label}.defect_id '{defect_id}' does not exist in defects.json.")
            elif effective_stage is not None and defect.get("stage") not in {effective_stage, "both"}:
                errors.append(
                    f"{label}.defect_id '{defect_id}' is not allowed at stage '{effective_stage}'."
                )

        severity = finding.get("severity")
        if not isinstance(severity, str) or severity not in VALID_SEVERITIES:
            errors.append(f"{label}.severity must be one of 'low', 'medium', or 'high'.")
            severity = None

        confidence = finding.get("confidence")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            errors.append(f"{label}.confidence must be a number between 0.0 and 1.0.")
            confidence = None
        elif not 0.0 <= float(confidence) <= 1.0:
            errors.append(f"{label}.confidence must be between 0.0 and 1.0.")
            confidence = None

        observation = finding.get("observation")
        if not isinstance(observation, str) or not observation.strip():
            errors.append(f"{label}.observation must be a non-empty string describing what is visible.")
            observation = None

        if len(errors) == errors_before:
            normalized = {
                "defect_id": defect_id,
                "severity": severity,
                "confidence": float(confidence),
                "observation": observation.strip(),
            }
            valid_findings.append(normalized)
            if defect_id in seen_defect_ids:
                warnings.append(f"duplicate finding for defect_id '{defect_id}'.")
            seen_defect_ids.add(defect_id)

    if verdict == "pass" and any(f["severity"] == "high" for f in valid_findings):
        warnings.append("verdict is 'pass' but a high-severity finding is present.")
    if verdict == "fail" and not valid_findings:
        warnings.append("verdict is 'fail' but no valid findings were reported.")

    recommended_overrides: dict[str, str] = {}
    defect_ids: list[str] = []
    for finding in valid_findings:
        defect_id = finding["defect_id"]
        if defect_id not in defect_ids:
            defect_ids.append(defect_id)
        _merge_overrides(recommended_overrides, _overrides_for_defect(defect_id, filament))

    return InspectionValidation(
        ok=not errors,
        stage=effective_stage,
        verdict=verdict,
        recommended_action=action,
        errors=errors,
        warnings=warnings,
        findings=valid_findings,
        defect_ids=defect_ids,
        recommended_overrides=recommended_overrides,
    )
