from __future__ import annotations

import json
from pathlib import Path

from layer4.paths import data_dir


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
