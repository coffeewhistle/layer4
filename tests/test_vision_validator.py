from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from layer4.cli import main
from layer4.vision import validate_inspection_response


def _layer4_payload() -> dict:
    return {
        "stage": "layer4",
        "verdict": "warn",
        "findings": [
            {
                "defect_id": "corner_lifting",
                "severity": "medium",
                "confidence": 0.82,
                "observation": "front-left base corner is lifting off the plate",
            }
        ],
        "recommended_action": "pause_and_check",
    }


def _final_payload() -> dict:
    return {
        "stage": "final",
        "verdict": "warn",
        "findings": [
            {
                "defect_id": "drooping_overhangs",
                "severity": "high",
                "confidence": 0.91,
                "observation": "steep underside sags between supports",
            },
            {
                "defect_id": "stringing",
                "severity": "low",
                "confidence": 0.66,
                "observation": "fine strands between the two towers",
            },
        ],
        "recommended_action": "adjust_and_reprint",
    }


class VisionResponseValidatorTests(unittest.TestCase):
    def test_valid_layer4_response_maps_corner_lifting_to_brim_overrides(self) -> None:
        result = validate_inspection_response(_layer4_payload(), stage="layer4")

        payload = result.to_dict()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["defect_ids"], ["corner_lifting"])
        self.assertEqual(payload["recommended_overrides"]["brim_type"], "outer_only")
        self.assertEqual(payload["recommended_overrides"]["brim_width"], "5")
        self.assertEqual(payload["recommended_overrides"]["brim_object_gap"], "0.1")
        self.assertEqual(payload["recommended_overrides"]["initial_layer_speed"], "30")
        self.assertEqual(payload["findings"][0]["confidence"], 0.82)

    def test_corner_lifting_uses_filament_aware_brim_width(self) -> None:
        pla = validate_inspection_response(_layer4_payload(), filament="pla")
        abs_result = validate_inspection_response(_layer4_payload(), filament="abs")

        self.assertEqual(pla.recommended_overrides["brim_width"], "5")
        self.assertEqual(abs_result.recommended_overrides["brim_width"], "8")

    def test_conflicting_numeric_overrides_keep_conservative_values(self) -> None:
        corner = {
            "defect_id": "corner_lifting",
            "severity": "high",
            "confidence": 0.9,
            "observation": "front corner lifting off the plate",
        }
        adhesion = {
            "defect_id": "poor_first_layer_adhesion",
            "severity": "medium",
            "confidence": 0.8,
            "observation": "first-layer lines barely sticking",
        }
        for findings in ([corner, adhesion], [adhesion, corner]):
            payload = {
                "stage": "layer4",
                "verdict": "fail",
                "findings": findings,
                "recommended_action": "adjust_and_reprint",
            }
            result = validate_inspection_response(payload, stage="layer4", filament="abs")
            self.assertTrue(result.ok)
            self.assertEqual(result.recommended_overrides["brim_width"], "8")
            self.assertEqual(result.recommended_overrides["initial_layer_speed"], "25")
            self.assertEqual(result.recommended_overrides["initial_layer_infill_speed"], "45")

    def test_valid_final_response_maps_overhang_and_stringing(self) -> None:
        result = validate_inspection_response(_final_payload(), stage="final")

        self.assertTrue(result.ok)
        self.assertEqual(result.defect_ids, ["drooping_overhangs", "stringing"])
        self.assertEqual(result.recommended_overrides["enable_support"], "1")
        self.assertEqual(result.recommended_overrides["support_type"], "tree(auto)")
        self.assertEqual(result.recommended_overrides["support_threshold_angle"], "30")
        self.assertEqual(result.recommended_overrides["retraction_length"], "0.8")

    def test_direct_defect_mappings_cover_remaining_defects(self) -> None:
        payload = {
            "stage": "final",
            "verdict": "warn",
            "findings": [
                {
                    "defect_id": "elephant_foot",
                    "severity": "medium",
                    "confidence": 0.7,
                    "observation": "first layers flare wider than the wall above",
                },
                {
                    "defect_id": "tight_holes",
                    "severity": "medium",
                    "confidence": 0.75,
                    "observation": "holes measure undersized",
                },
            ],
            "recommended_action": "adjust_and_reprint",
        }
        result = validate_inspection_response(payload, stage="final")

        self.assertTrue(result.ok)
        self.assertEqual(result.recommended_overrides["elefant_foot_compensation"], "0.15")
        self.assertEqual(result.recommended_overrides["xy_hole_compensation"], "0.1")

    def test_malformed_payloads_report_errors(self) -> None:
        for payload in (None, [], "not an object"):
            result = validate_inspection_response(payload)
            self.assertFalse(result.ok)
            self.assertTrue(result.errors)

        bad = _layer4_payload()
        bad["findings"] = [
            {
                "defect_id": "made_up_defect",
                "severity": "severe",
                "confidence": 1.5,
                "observation": "",
            }
        ]
        result = validate_inspection_response(bad, stage="layer4")
        self.assertFalse(result.ok)
        self.assertEqual(result.findings, [])
        self.assertEqual(result.recommended_overrides, {})
        joined = " ".join(result.errors)
        self.assertIn("does not exist in defects.json", joined)
        self.assertIn("severity", joined)
        self.assertIn("confidence", joined)
        self.assertIn("observation", joined)

    def test_stage_mismatch_and_wrong_stage_defect_are_rejected(self) -> None:
        payload = _layer4_payload()
        payload["stage"] = "final"
        result = validate_inspection_response(payload, stage="layer4")
        self.assertFalse(result.ok)
        self.assertIn("does not match expected stage", " ".join(result.errors))

        wrong_stage = _final_payload()
        wrong_stage["findings"] = [
            {
                "defect_id": "poor_first_layer_adhesion",
                "severity": "low",
                "confidence": 0.5,
                "observation": "loose first-layer lines",
            }
        ]
        wrong_stage["stage"] = "final"
        result = validate_inspection_response(wrong_stage, stage="final")
        self.assertFalse(result.ok)
        self.assertIn("not allowed at stage 'final'", " ".join(result.errors))

    def test_missing_top_level_fields_are_errors(self) -> None:
        result = validate_inspection_response({"stage": "layer4"})

        self.assertFalse(result.ok)
        joined = " ".join(result.errors)
        self.assertIn("verdict", joined)
        self.assertIn("recommended_action", joined)
        self.assertIn("findings", joined)

    def test_mixed_findings_only_map_valid_defects(self) -> None:
        payload = _final_payload()
        payload["findings"].append(
            {
                "defect_id": "unknown_defect",
                "severity": "low",
                "confidence": 0.4,
                "observation": "something odd",
            }
        )

        result = validate_inspection_response(payload, stage="final")

        self.assertFalse(result.ok)
        self.assertEqual(result.defect_ids, ["drooping_overhangs", "stringing"])
        self.assertIn("retraction_length", result.recommended_overrides)

    def test_cli_validate_inspection_file_and_stdin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "inspection.json"
            path.write_text(json.dumps(_layer4_payload()), encoding="utf-8")

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = main(["validate-inspection", str(path), "--stage", "layer4"])
            self.assertEqual(rc, 0)
            payload = json.loads(stdout.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["recommended_overrides"]["brim_width"], "5")

            bad_path = Path(tmp) / "bad.json"
            bad_path.write_text(json.dumps({"stage": "layer4", "verdict": "maybe"}), encoding="utf-8")
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = main(["validate-inspection", str(bad_path)])
            self.assertEqual(rc, 1)
            bad_payload = json.loads(stdout.getvalue())
            self.assertFalse(bad_payload["ok"])
            self.assertTrue(bad_payload["errors"])

        stdout = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(_final_payload()))):
            with redirect_stdout(stdout):
                rc = main(["validate-inspection", "--stage", "final", "--filament", "petg"])
        self.assertEqual(rc, 0)
        stdin_payload = json.loads(stdout.getvalue())
        self.assertTrue(stdin_payload["ok"])
        self.assertEqual(stdin_payload["recommended_overrides"]["enable_support"], "1")


if __name__ == "__main__":
    unittest.main()
