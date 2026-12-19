from __future__ import annotations

import io
import json
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from layer4.analyzer import analyze_stl, analyze_triangles, Triangle
from layer4.calibration import append_measurement
from layer4.cli import main
from layer4.orca_plugin import build_process_override_profile
from layer4.rules import evaluate_rules
from layer4.validator import validate_repo_data
from layer4.vision import build_inspection_prompt


def _make_box_triangles(dx: float, dy: float, dz: float, z0: float = 0.0) -> list[Triangle]:
    x0, x1 = 0.0, dx
    y0, y1 = 0.0, dy
    z1 = z0 + dz
    p000 = (x0, y0, z0)
    p100 = (x1, y0, z0)
    p110 = (x1, y1, z0)
    p010 = (x0, y1, z0)
    p001 = (x0, y0, z1)
    p101 = (x1, y0, z1)
    p111 = (x1, y1, z1)
    p011 = (x0, y1, z1)

    return [
        # Bottom (-Z)
        Triangle(p000, p010, p110),
        Triangle(p000, p110, p100),
        # Top (+Z)
        Triangle(p001, p101, p111),
        Triangle(p001, p111, p011),
        # Front (-Y)
        Triangle(p000, p100, p101),
        Triangle(p000, p101, p001),
        # Back (+Y)
        Triangle(p010, p011, p111),
        Triangle(p010, p111, p110),
        # Left (-X)
        Triangle(p000, p001, p011),
        Triangle(p000, p011, p010),
        # Right (+X)
        Triangle(p100, p110, p111),
        Triangle(p100, p111, p101),
    ]


def _write_binary_stl(path: Path, triangles: list[Triangle]) -> None:
    header = b"layer4 synthetic test mesh".ljust(80, b"\x00")
    chunks = [header, struct.pack("<I", len(triangles))]
    for tri in triangles:
        normal, _ = tri.cross_and_area()
        chunks.append(
            struct.pack(
                "<12fH",
                normal[0], normal[1], normal[2],
                tri.v1[0], tri.v1[1], tri.v1[2],
                tri.v2[0], tri.v2[1], tri.v2[2],
                tri.v3[0], tri.v3[1], tri.v3[2],
                0,
            )
        )
    path.write_bytes(b"".join(chunks))


def _write_ascii_stl(path: Path, triangles: list[Triangle]) -> None:
    lines = ["solid test_box"]
    for tri in triangles:
        n, _ = tri.cross_and_area()
        lines.append(f"  facet normal {n[0]} {n[1]} {n[2]}")
        lines.append("    outer loop")
        for v in (tri.v1, tri.v2, tri.v3):
            lines.append(f"      vertex {v[0]} {v[1]} {v[2]}")
        lines.append("    endloop")
        lines.append("  endfacet")
    lines.append("endsolid test_box")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class AnalyzerTests(unittest.TestCase):
    def test_wide_box_flags_sharp_corner_warp_risk(self) -> None:
        report = analyze_triangles(_make_box_triangles(60.0, 40.0, 10.0))
        self.assertEqual(report.size_xyz_mm, (60.0, 40.0, 10.0))
        self.assertEqual(report.sharp_base_corners, 4)
        self.assertIn("sharp_corner_warp_risk", report.flags)
        self.assertNotIn("low_bed_contact_stability", report.flags)
        self.assertNotIn("overhang_risk", report.flags)

    def test_tall_narrow_tower_flags_low_stability(self) -> None:
        report = analyze_triangles(_make_box_triangles(10.0, 10.0, 60.0))
        self.assertIn("low_bed_contact_stability", report.flags)
        self.assertNotIn("sharp_corner_warp_risk", report.flags)

    def test_elevated_overhang_face_flags_overhang_risk(self) -> None:
        tris = _make_box_triangles(20.0, 20.0, 20.0, z0=0.0)
        # Add a downward-facing 20x20 shelf floating at z=15
        tris.append(Triangle((20.0, 0.0, 15.0), (20.0, 20.0, 15.0), (40.0, 20.0, 15.0)))
        tris.append(Triangle((20.0, 0.0, 15.0), (40.0, 20.0, 15.0), (40.0, 0.0, 15.0)))
        report = analyze_triangles(tris)
        self.assertIn("overhang_risk", report.flags)
        self.assertGreater(report.overhang_area_mm2, 300.0)

    def test_binary_and_ascii_stl_roundtrip(self) -> None:
        tris = _make_box_triangles(40.0, 40.0, 15.0)
        with tempfile.TemporaryDirectory() as tmp:
            bin_path = Path(tmp) / "box_bin.stl"
            asc_path = Path(tmp) / "box_asc.stl"
            _write_binary_stl(bin_path, tris)
            _write_ascii_stl(asc_path, tris)

            r_bin = analyze_stl(bin_path)
            r_asc = analyze_stl(asc_path)
            self.assertEqual(r_bin.to_dict(), r_asc.to_dict())


class RulesAndVisionTests(unittest.TestCase):
    def test_abs_gets_wider_brim_than_pla(self) -> None:
        pla_overrides, _ = evaluate_rules(["sharp_corner_warp_risk"], filament="pla")
        abs_overrides, _ = evaluate_rules(["sharp_corner_warp_risk"], filament="abs")
        self.assertEqual(pla_overrides["brim_width"], "5")
        self.assertEqual(abs_overrides["brim_width"], "8")

    def test_inspection_prompt_stages(self) -> None:
        layer4_prompt = build_inspection_prompt("layer4")
        self.assertEqual(layer4_prompt["stage"], "layer4")
        self.assertIn("corner_lifting", layer4_prompt["allowed_defect_ids"])

        final_prompt = build_inspection_prompt("final")
        self.assertIn("drooping_overhangs", final_prompt["allowed_defect_ids"])

    def test_log_measurement_writes_delta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "cal.jsonl"
            entry = append_measurement(
                log,
                feature="hole_m3",
                expected_mm=3.0,
                actual_mm=2.82,
                filament="petg",
            )
            self.assertAlmostEqual(entry["delta_mm"], -0.18, places=4)
            loaded = json.loads(log.read_text(encoding="utf-8").strip())
            self.assertEqual(loaded["feature"], "hole_m3")

    def test_repo_data_is_valid(self) -> None:
        self.assertEqual(validate_repo_data(), [])


class OrcaPresetExportTests(unittest.TestCase):
    def test_export_overrides_writes_orca_process_preset(self) -> None:
        tris = _make_box_triangles(60.0, 40.0, 10.0)
        with tempfile.TemporaryDirectory() as tmp:
            stl = Path(tmp) / "warp_box.stl"
            profile_path = Path(tmp) / "process" / "layer4-pla.json"
            _write_binary_stl(stl, tris)

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = main(
                    [
                        "analyze",
                        str(stl),
                        "--filament",
                        "pla",
                        "--export-overrides",
                        str(profile_path),
                        "--preset-name",
                        "layer4 test overrides",
                    ]
                )

            self.assertEqual(rc, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(
                payload["recommended_overrides"],
                {
                    "brim_type": "outer_only",
                    "brim_width": "5",
                    "brim_object_gap": "0.1",
                    "initial_layer_speed": "30",
                },
            )

            profile = json.loads(profile_path.read_text(encoding="utf-8"))
            self.assertEqual(profile["name"], "layer4 test overrides")
            self.assertEqual(profile["print_settings_id"], "layer4 test overrides")
            self.assertEqual(profile["from"], "User")
            self.assertEqual(profile["inherits"], "0.20mm Standard @BBL X1C")
            self.assertEqual(profile["version"], "2.8.0.16")
            for key, value in payload["recommended_overrides"].items():
                self.assertEqual(profile[key], value)
            self.assertNotIn("overrides", profile)

    def test_export_overrides_supports_custom_base_and_default_name(self) -> None:
        tris = _make_box_triangles(60.0, 40.0, 10.0)
        with tempfile.TemporaryDirectory() as tmp:
            stl = Path(tmp) / "warp_box.stl"
            profile_path = Path(tmp) / "out.json"
            _write_binary_stl(stl, tris)

            with redirect_stdout(io.StringIO()):
                rc = main(
                    [
                        "analyze",
                        str(stl),
                        "--filament",
                        "ASA",
                        "--export-overrides",
                        str(profile_path),
                        "--base-preset",
                        "My Custom Process",
                    ]
                )

            self.assertEqual(rc, 0)
            profile = json.loads(profile_path.read_text(encoding="utf-8"))
            self.assertEqual(profile["name"], "layer4-asa-overrides")
            self.assertEqual(profile["inherits"], "My Custom Process")
            self.assertEqual(profile["brim_width"], "8")

    def test_process_override_profile_rejects_blank_metadata(self) -> None:
        with self.assertRaises(ValueError):
            build_process_override_profile({}, preset_name="  ")
        with self.assertRaises(ValueError):
            build_process_override_profile({}, preset_name="layer4", base_preset=" ")


if __name__ == "__main__":
    unittest.main()
