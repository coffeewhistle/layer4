from __future__ import annotations

import io
import importlib.util
import json
import struct
import sys
import tempfile
import types
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

from layer4.analyzer import analyze_model, analyze_stl, analyze_triangles, Triangle, load_3mf, load_model
from layer4.analyzer.metrics import detect_floating_islands, detect_thin_walls
from layer4.calibration import append_measurement, load_measurements, recommend_compensation
from layer4.cli import main
from layer4.orca_plugin import build_process_override_profile
from layer4.orca_plugin.layer4_checkpoint import layer4_checkpoint_gcode
from layer4.rules import evaluate_rules
from layer4.validator import validate_repo_data
from layer4.vision import build_inspection_prompt

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
PLUGIN_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "layer4"
    / "orca_plugin"
    / "layer4_checkpoint.py"
)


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


def _make_fin_triangles(thickness: float, height: float = 20.0, length: float = 40.0) -> list[Triangle]:
    """Build a thin rectangular fin standing on the bed (thickness along X)."""
    x0, x1 = 0.0, thickness
    y0, y1 = 0.0, length
    z0, z1 = 0.0, height
    return _make_box_triangles_between(x0, x1, y0, y1, z0, z1)


def _make_box_triangles_between(
    x0: float, x1: float, y0: float, y1: float, z0: float, z1: float
) -> list[Triangle]:
    p000, p100 = (x0, y0, z0), (x1, y0, z0)
    p110, p010 = (x1, y1, z0), (x0, y1, z0)
    p001, p101 = (x0, y0, z1), (x1, y0, z1)
    p111, p011 = (x1, y1, z1), (x0, y1, z1)
    return [
        Triangle(p000, p010, p110), Triangle(p000, p110, p100),
        Triangle(p001, p101, p111), Triangle(p001, p111, p011),
        Triangle(p000, p100, p101), Triangle(p000, p101, p001),
        Triangle(p010, p011, p111), Triangle(p010, p111, p110),
        Triangle(p000, p001, p011), Triangle(p000, p011, p010),
        Triangle(p100, p110, p111), Triangle(p100, p111, p101),
    ]


def _make_floating_shelf_model() -> list[Triangle]:
    """Grounded 20 mm box plus a 20x20 mm downward shelf floating at z=15."""
    tris = _make_box_triangles(20.0, 20.0, 20.0, z0=0.0)
    tris.append(Triangle((20.0, 0.0, 15.0), (20.0, 20.0, 15.0), (40.0, 20.0, 15.0)))
    tris.append(Triangle((20.0, 0.0, 15.0), (40.0, 20.0, 15.0), (40.0, 0.0, 15.0)))
    return tris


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


def _unique_vertices(triangles: list[Triangle]) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    vertices: list[tuple[float, float, float]] = []
    lookup: dict[tuple[float, float, float], int] = {}
    faces: list[tuple[int, int, int]] = []
    for tri in triangles:
        face = []
        for vertex in (tri.v1, tri.v2, tri.v3):
            if vertex not in lookup:
                lookup[vertex] = len(vertices)
                vertices.append(vertex)
            face.append(lookup[vertex])
        faces.append((face[0], face[1], face[2]))
    return vertices, faces


def _mesh_xml(triangles: list[Triangle], *, unit: str = "millimeter") -> str:
    vertices, faces = _unique_vertices(triangles)
    vertex_xml = "".join(
        f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in vertices
    )
    triangle_xml = "".join(
        f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces
    )
    return (
        '<model unit="{unit}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        '<resources><object id="1" type="model"><mesh>'
        f"<vertices>{vertex_xml}</vertices><triangles>{triangle_xml}</triangles>"
        "</mesh></object></resources>"
        '<build><item objectid="1"/></build></model>'
    ).format(unit=escape(unit))


def _write_minimal_3mf(path: Path, triangles: list[Triangle], *, unit: str = "millimeter") -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel-1" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
        )
        archive.writestr("3D/3dmodel.model", _mesh_xml(triangles, unit=unit))


def _write_external_component_3mf(
    path: Path,
    triangles: list[Triangle],
    *,
    component_transform: str = "1 0 0 0 1 0 0 0 1 10 20 5",
    build_transform: str = "1 0 0 0 1 0 0 0 1 100 200 0",
) -> None:
    root_xml = (
        '<model unit="millimeter" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">'
        "<resources>"
        '<object id="2" type="model"><components>'
        f'<component p:path="/3D/Objects/box.model" objectid="1" '
        f'transform="{escape(component_transform, {chr(34): "&quot;"})}"/>'
        "</components></object>"
        "</resources>"
        f'<build><item objectid="2" transform="{escape(build_transform, {chr(34): "&quot;"})}"/></build>'
        "</model>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel-1" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
        )
        archive.writestr("3D/3dmodel.model", root_xml)
        archive.writestr("3D/Objects/box.model", _mesh_xml(triangles))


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

    def test_floating_island_detector_flags_midair_downward_faces(self) -> None:
        report = analyze_triangles(_make_floating_shelf_model())
        self.assertIn("floating_island_risk", report.flags)
        self.assertEqual(report.floating_island_count, 2)
        self.assertAlmostEqual(report.floating_island_area_mm2, 400.0, places=1)
        self.assertAlmostEqual(report.floating_island_min_height_mm or 0.0, 15.0, places=3)
        self.assertEqual(report.floating_island_height_threshold_mm, 0.4)

        high_threshold = analyze_triangles(
            _make_floating_shelf_model(), floating_island_height_threshold_mm=20.0
        )
        self.assertNotIn("floating_island_risk", high_threshold.flags)
        self.assertEqual(high_threshold.floating_island_count, 0)
        self.assertIsNone(high_threshold.floating_island_min_height_mm)

    def test_grounded_box_has_no_floating_island_risk(self) -> None:
        report = analyze_triangles(_make_box_triangles(20.0, 20.0, 20.0))
        self.assertNotIn("floating_island_risk", report.flags)
        self.assertEqual(report.floating_island_count, 0)
        self.assertEqual(report.floating_island_area_mm2, 0.0)
        self.assertIsNone(report.floating_island_min_height_mm)

        zero_thresh = analyze_triangles(
            _make_box_triangles(20.0, 20.0, 20.0), floating_island_height_threshold_mm=0.0
        )
        self.assertNotIn("floating_island_risk", zero_thresh.flags)
        self.assertEqual(zero_thresh.floating_island_count, 0)

    def test_floating_island_detector_edge_cases_and_cli_warning(self) -> None:
        self.assertEqual(detect_floating_islands([]), (0, 0.0, None))
        with self.assertRaises(ValueError):
            detect_floating_islands([], height_threshold_mm=-1.0)

        with tempfile.TemporaryDirectory() as tmp:
            stl_path = Path(tmp) / "island.stl"
            _write_binary_stl(stl_path, _make_floating_shelf_model())

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = main(["analyze", str(stl_path), "--filament", "pla"])
            self.assertEqual(rc, 0)
            payload = json.loads(stdout.getvalue())
            self.assertIn("floating_island_risk", payload["analysis"]["flags"])
            self.assertEqual(payload["analysis"]["floating_island_count"], 2)
            self.assertEqual(len(payload["warnings"]), 1)
            warning = payload["warnings"][0]
            self.assertIn("Floating-island warning", warning)
            self.assertIn("mid-air", warning)
            self.assertIn("15.00 mm", warning)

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

    def test_thin_fin_flags_thin_wall_risk(self) -> None:
        fin = _make_fin_triangles(thickness=0.6)
        report = analyze_triangles(fin)

        self.assertIn("thin_wall_risk", report.flags)
        self.assertEqual(report.thin_wall_count, 4)
        self.assertAlmostEqual(report.thin_wall_min_width_mm or 0.0, 0.6, places=3)
        self.assertEqual(report.thin_wall_threshold_mm, 0.8)

    def test_thin_wall_detection_is_configurable_and_ignores_thick_walls(self) -> None:
        thick = _make_fin_triangles(thickness=3.0)
        report = analyze_triangles(thick)
        self.assertNotIn("thin_wall_risk", report.flags)
        self.assertEqual(report.thin_wall_count, 0)
        self.assertIsNone(report.thin_wall_min_width_mm)

        relaxed = analyze_triangles(thick, thin_wall_threshold_mm=3.2)
        self.assertIn("thin_wall_risk", relaxed.flags)

        self.assertEqual(detect_thin_walls([], threshold_mm=0.8), (0, None))
        with self.assertRaises(ValueError):
            detect_thin_walls([], threshold_mm=0.0)

    def test_thin_wall_rule_selects_arachne_and_cli_reports_metric(self) -> None:
        overrides, matched = evaluate_rules(["thin_wall_risk"], filament="pla")
        self.assertEqual(
            [rule.id for rule in matched],
            ["thin-wall-arachne-generator"],
        )
        self.assertEqual(overrides["wall_generator"], "arachne")
        self.assertEqual(overrides["detect_thin_wall"], "0")

        with tempfile.TemporaryDirectory() as tmp:
            stl_path = Path(tmp) / "fin.stl"
            _write_binary_stl(stl_path, _make_fin_triangles(thickness=0.6))

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = main(["analyze", str(stl_path), "--thin-wall-threshold", "1.0"])
            self.assertEqual(rc, 0)
            payload = json.loads(stdout.getvalue())
            self.assertIn("thin_wall_risk", payload["analysis"]["flags"])
            self.assertEqual(payload["analysis"]["thin_wall_count"], 4)
            self.assertAlmostEqual(payload["analysis"]["thin_wall_min_width_mm"], 0.6, places=3)
            self.assertEqual(payload["analysis"]["thin_wall_threshold_mm"], 1.0)
            self.assertEqual(payload["recommended_overrides"]["wall_generator"], "arachne")

    def test_minimal_3mf_matches_stl_analysis_and_cli(self) -> None:
        tris = _make_box_triangles(60.0, 40.0, 10.0)
        with tempfile.TemporaryDirectory() as tmp:
            stl_path = Path(tmp) / "box.stl"
            model_path = Path(tmp) / "box.3mf"
            _write_binary_stl(stl_path, tris)
            _write_minimal_3mf(model_path, tris)

            loaded = load_3mf(model_path)
            self.assertEqual(len(loaded), len(tris))
            self.assertEqual(sorted(t.v1 for t in loaded), sorted(t.v1 for t in tris))

            stl_report = analyze_stl(stl_path)
            mf_report = analyze_model(model_path)
            self.assertEqual(mf_report.to_dict(), stl_report.to_dict())
            self.assertEqual(mf_report.size_xyz_mm, (60.0, 40.0, 10.0))
            self.assertEqual(load_model(model_path), loaded)

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = main(["analyze", str(model_path), "--filament", "pla"])
            self.assertEqual(rc, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["analysis"]["triangle_count"], len(tris))
            self.assertEqual(payload["analysis"]["size_xyz_mm"], [60.0, 40.0, 10.0])
            self.assertIn("sharp_corner_warp_risk", payload["analysis"]["flags"])

    def test_3mf_external_component_and_build_transforms_are_applied(self) -> None:
        tris = _make_box_triangles(20.0, 10.0, 5.0)
        with tempfile.TemporaryDirectory() as tmp:
            model_path = Path(tmp) / "external.3mf"
            _write_external_component_3mf(model_path, tris)

            loaded = load_3mf(model_path)
            shifted = {
                (v[0] + 110.0, v[1] + 220.0, v[2] + 5.0)
                for tri in tris
                for v in (tri.v1, tri.v2, tri.v3)
            }
            loaded_points = {v for tri in loaded for v in (tri.v1, tri.v2, tri.v3)}
            self.assertEqual(loaded_points, shifted)

            report = analyze_model(model_path)
            self.assertEqual(report.size_xyz_mm, (20.0, 10.0, 5.0))
            self.assertEqual(report.min_z_mm, 5.0)

    def test_3mf_row_vector_rotation_and_composed_transform(self) -> None:
        # Single triangle with asymmetric vertices so a transposed matrix fails.
        root_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
            "<resources>"
            '<object id="1" type="model"><mesh>'
            "<vertices>"
            '<vertex x="0" y="0" z="0"/>'
            '<vertex x="1" y="0" z="0"/>'
            '<vertex x="0" y="2" z="0"/>'
            "</vertices>"
            '<triangles><triangle v1="0" v2="1" v3="2"/></triangles>'
            "</mesh></object>"
            '<object id="2" type="model"><components>'
            # inner: +90 deg Z rotation (row-vector) then translate (+10, 0, 0)
            '<component objectid="1" transform="0 1 0 -1 0 0 0 0 1 10 0 0"/>'
            "</components></object>"
            "</resources>"
            "<build>"
            # outer: +90 deg Z rotation (row-vector) then translate (0, +20, 0)
            '<item objectid="2" transform="0 1 0 -1 0 0 0 0 1 0 20 0"/>'
            "</build></model>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            model_path = Path(tmp) / "rotated.3mf"
            with zipfile.ZipFile(model_path, "w") as archive:
                archive.writestr("3D/3dmodel.model", root_xml)
            loaded = load_3mf(model_path)
            self.assertEqual(len(loaded), 1)
            tri = loaded[0]
            # (0,0,0) -> (10,0,0) -> (0,30,0)
            # (1,0,0) -> (10,1,0) -> (-1,30,0)
            # (0,2,0) -> (8,0,0)  -> (0,28,0)
            self.assertEqual(tri.v1, (0.0, 30.0, 0.0))
            self.assertEqual(tri.v2, (-1.0, 30.0, 0.0))
            self.assertEqual(tri.v3, (0.0, 28.0, 0.0))

    def test_3mf_unit_conversion_and_malformed_archives(self) -> None:
        tris = _make_box_triangles(2.0, 1.0, 1.0)
        with tempfile.TemporaryDirectory() as tmp:
            inch_path = Path(tmp) / "inches.3mf"
            _write_minimal_3mf(inch_path, tris, unit="inch")
            report = analyze_model(inch_path)
            self.assertEqual(report.size_xyz_mm, (50.8, 25.4, 25.4))

            bad_zip = Path(tmp) / "bad.3mf"
            bad_zip.write_text("not a zip archive", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not a ZIP/3MF archive"):
                load_3mf(bad_zip)

            missing_model = Path(tmp) / "missing.3mf"
            with zipfile.ZipFile(missing_model, "w") as archive:
                archive.writestr("readme.txt", "no model here")
            with self.assertRaisesRegex(ValueError, "does not contain a 3dmodel.model part"):
                load_3mf(missing_model)

            bad_index = Path(tmp) / "bad_index.3mf"
            with zipfile.ZipFile(bad_index, "w") as archive:
                archive.writestr(
                    "3D/3dmodel.model",
                    '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                    '<resources><object id="1"><mesh><vertices>'
                    '<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>'
                    '</vertices><triangles><triangle v1="0" v2="1" v3="99"/></triangles></mesh></object></resources>'
                    '<build><item objectid="1"/></build></model>',
                )
            with self.assertRaisesRegex(ValueError, "outside its vertex list"):
                load_3mf(bad_index)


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


class CalibrationRecommendationTests(unittest.TestCase):
    def _write_log(self, log: Path, entries: list[dict]) -> None:
        log.write_text(
            "".join(json.dumps(entry) + "\n" for entry in entries),
            encoding="utf-8",
        )

    def test_positive_and_negative_deltas_map_to_compensation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "cal.jsonl"
            # Holes print undersized (delta -0.18) -> enlarge holes (+0.18).
            append_measurement(log, feature="hole_m3", expected_mm=3.0, actual_mm=2.82, filament="pla")
            append_measurement(log, feature="hole_m5", expected_mm=5.0, actual_mm=4.82, filament="pla")
            # Outer walls print oversized (delta +0.10) -> shrink contour (-0.10).
            append_measurement(log, feature="outer_x", expected_mm=40.0, actual_mm=40.10, filament="pla")

            result = recommend_compensation(log)

            self.assertEqual(result["samples"], {"holes": 2, "outer_walls": 1, "skipped": 0})
            self.assertAlmostEqual(result["average_delta_mm"]["holes"], -0.18, places=4)
            self.assertAlmostEqual(result["average_delta_mm"]["outer_walls"], 0.1, places=4)
            self.assertEqual(
                result["recommended_overrides"],
                {"xy_hole_compensation": "0.09", "xy_contour_compensation": "-0.05"},
            )

    def test_empty_log_recommends_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "empty.jsonl"
            log.write_text("", encoding="utf-8")

            result = recommend_compensation(log)

            self.assertEqual(result["recommended_overrides"], {})
            self.assertEqual(result["samples"], {"holes": 0, "outer_walls": 0, "skipped": 0})
            self.assertTrue(any("no holes measurements" in note for note in result["notes"]))
            self.assertTrue(any("no outer_walls measurements" in note for note in result["notes"]))

    def test_missing_log_file_is_reported_not_fatal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "does_not_exist.jsonl"

            result = recommend_compensation(log)

            self.assertEqual(result["recommended_overrides"], {})
            self.assertTrue(any("log file not found" in note for note in result["notes"]))

    def test_filament_filter_and_min_samples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "cal.jsonl"
            append_measurement(log, feature="hole_m3", expected_mm=3.0, actual_mm=2.9, filament="pla")
            append_measurement(log, feature="hole_m3", expected_mm=3.0, actual_mm=2.7, filament="petg")
            append_measurement(log, feature="outer_x", expected_mm=40.0, actual_mm=40.2, filament="petg")

            petg = recommend_compensation(log, filament="petg")
            self.assertEqual(petg["samples"], {"holes": 1, "outer_walls": 1, "skipped": 0})
            self.assertEqual(
                petg["recommended_overrides"],
                {"xy_hole_compensation": "0.15", "xy_contour_compensation": "-0.1"},
            )

            strict = recommend_compensation(log, filament="petg", min_samples=2)
            self.assertEqual(strict["recommended_overrides"], {})
            self.assertTrue(any("need 2" in note for note in strict["notes"]))

            with self.assertRaises(ValueError):
                recommend_compensation(log, min_samples=0)

    def test_unrecognized_features_are_skipped_and_delta_can_be_derived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "cal.jsonl"
            self._write_log(
                log,
                [
                    {"feature": "hole_m3", "expected_mm": 3.0, "actual_mm": 2.8, "filament": "pla"},
                    {"feature": "z_height", "expected_mm": 10.0, "actual_mm": 10.05, "filament": "pla"},
                    {"feature": "outer_y", "delta_mm": 0.05, "filament": "pla"},
                ],
            )

            result = recommend_compensation(log)

            self.assertEqual(result["samples"]["skipped"], 1)
            self.assertEqual(
                result["recommended_overrides"],
                {"xy_hole_compensation": "0.1", "xy_contour_compensation": "-0.025"},
            )
            self.assertEqual(len(load_measurements(log)), 3)

    def test_malformed_log_line_raises_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "bad.jsonl"
            log.write_text('{"feature": "hole_m3"}\nnot json\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "line 2"):
                load_measurements(log)

            non_obj = Path(tmp) / "non_obj.jsonl"
            non_obj.write_text("[1, 2, 3]\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "line 1"):
                load_measurements(non_obj)

    def test_cli_recommend_compensation_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "cal.jsonl"
            append_measurement(log, feature="hole_m3", expected_mm=3.0, actual_mm=2.82, filament="pla")
            append_measurement(log, feature="outer_x", expected_mm=40.0, actual_mm=40.1, filament="pla")

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                rc = main(["recommend-compensation", "--log", str(log)])

            self.assertEqual(rc, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(
                payload["recommended_overrides"],
                {"xy_hole_compensation": "0.09", "xy_contour_compensation": "-0.05"},
            )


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


class Layer4CheckpointPluginTests(unittest.TestCase):
    @staticmethod
    def _fixture_text() -> str:
        return (FIXTURES_DIR / "sample_5_layers.gcode").read_text(encoding="utf-8")

    @staticmethod
    def _fake_orca_module() -> tuple[types.ModuleType, list[type], types.SimpleNamespace]:
        fake_orca = types.ModuleType("orca")
        registered: list[type] = []

        class ExecutionResult:
            def __init__(self, kind: str, message: str = "", status: str | None = None) -> None:
                self.kind = kind
                self.message = message
                self.status = status

            @staticmethod
            def success(message: str = "", data: str = "") -> "ExecutionResult":
                return ExecutionResult("success", message)

            @staticmethod
            def skipped(message: str = "") -> "ExecutionResult":
                return ExecutionResult("skipped", message)

            @staticmethod
            def failure(status: str, message: str, data: str = "") -> "ExecutionResult":
                return ExecutionResult("failure", message, status)

        class PluginResult:
            RecoverableError = "recoverable"

        class Step:
            psGCodePostProcess = "psGCodePostProcess"
            posSlice = "posSlice"

        class SlicingPipelineCapabilityBase:
            pass

        class Base:
            pass

        fake_orca.slicing = types.SimpleNamespace(
            Step=Step,
            SlicingPipelineCapabilityBase=SlicingPipelineCapabilityBase,
        )
        fake_orca.ExecutionResult = ExecutionResult
        fake_orca.PluginResult = PluginResult
        fake_orca.base = Base
        fake_orca.plugin = lambda cls: cls
        fake_orca.register_capability = lambda cls: registered.append(cls)
        return fake_orca, registered, types.SimpleNamespace(
            Step=Step,
            ExecutionResult=ExecutionResult,
        )

    def _load_plugin_with_fake_orca(self) -> tuple[types.ModuleType, list[type], types.SimpleNamespace]:
        fake_orca, registered, ns = self._fake_orca_module()
        spec = importlib.util.spec_from_file_location(
            "layer4_checkpoint_fake_orca_test", PLUGIN_PATH
        )
        self.assertIsNotNone(spec)
        assert spec is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"orca": fake_orca, spec.name: module}):
            spec.loader.exec_module(module)  # type: ignore[union-attr]
        return module, registered, ns

    def test_comment_mode_inserts_at_end_of_layer_4(self) -> None:
        text = self._fixture_text()
        result = layer4_checkpoint_gcode(text, comment="inspect corners")

        self.assertTrue(result.changed)
        lines = result.text.splitlines()
        marker_index = next(
            index for index, line in enumerate(lines) if line.startswith("; layer4-checkpoint:")
        )
        self.assertEqual(lines[marker_index], "; layer4-checkpoint: inspect corners")
        self.assertEqual(lines[marker_index - 1], "G1 X10 Y10 E0.5")
        self.assertEqual(lines[marker_index + 1], "; CHANGE_LAYER")
        self.assertEqual(lines[marker_index + 2], "; Z_HEIGHT: 1.0")
        self.assertEqual(result.text.count("; layer4-checkpoint:"), 1)
        self.assertEqual(len(lines), len(text.splitlines()) + 1)

    def test_pause_mode_inserts_comment_and_pause_gcode(self) -> None:
        result = layer4_checkpoint_gcode(
            self._fixture_text(),
            mode="pause",
            comment="pause for camera",
            pause_gcode="M400 U1\nG4 P500",
        )

        self.assertTrue(result.changed)
        lines = result.text.splitlines()
        marker_index = next(
            index for index, line in enumerate(lines) if line.startswith("; layer4-checkpoint:")
        )
        self.assertEqual(lines[marker_index], "; layer4-checkpoint: pause for camera")
        self.assertEqual(lines[marker_index + 1], "M400 U1")
        self.assertEqual(lines[marker_index + 2], "G4 P500")
        self.assertEqual(lines[marker_index + 3], "; CHANGE_LAYER")
        self.assertEqual(lines[marker_index + 4], "; Z_HEIGHT: 1.0")

    def test_custom_layer_and_crlf_line_endings_are_preserved(self) -> None:
        text = self._fixture_text().replace("\n", "\r\n")
        result = layer4_checkpoint_gcode(text, layer=2, comment="layer two check")

        self.assertTrue(result.changed)
        self.assertNotIn("\n", result.text.replace("\r\n", ""))
        lines = result.text.split("\r\n")
        marker_index = next(
            index for index, line in enumerate(lines) if line.startswith("; layer4-checkpoint:")
        )
        self.assertEqual(lines[marker_index - 1], "G1 X20 Y20 E0.5")
        self.assertEqual(lines[marker_index + 1], "; CHANGE_LAYER")
        self.assertEqual(lines[marker_index + 2], "; Z_HEIGHT: 0.6")

    def test_skips_when_already_present_or_start_marker_missing(self) -> None:
        first = layer4_checkpoint_gcode(self._fixture_text())
        second = layer4_checkpoint_gcode(first.text)
        self.assertFalse(second.changed)
        self.assertEqual(second.text, first.text)
        self.assertIn("already present", second.message)

        too_high = layer4_checkpoint_gcode(self._fixture_text(), layer=10)
        self.assertFalse(too_high.changed)
        self.assertEqual(too_high.text, self._fixture_text())
        self.assertIn("skipped", too_high.message)

    def test_invalid_config_values_raise_clear_errors(self) -> None:
        with self.assertRaisesRegex(ValueError, "mode"):
            layer4_checkpoint_gcode(self._fixture_text(), mode="bogus")
        with self.assertRaisesRegex(ValueError, "layer"):
            layer4_checkpoint_gcode(self._fixture_text(), layer=0)
        with self.assertRaisesRegex(ValueError, "pause_gcode"):
            layer4_checkpoint_gcode(self._fixture_text(), mode="pause", pause_gcode="  ")

    def test_plugin_registers_and_edits_gcode_through_ps_gcode_post_process(self) -> None:
        module, registered, ns = self._load_plugin_with_fake_orca()
        plugin = module.Layer4CheckpointPlugin()
        plugin.register_capabilities()
        self.assertEqual(registered, [module.Layer4CheckpointCapability])

        capability = module.Layer4CheckpointCapability()
        with tempfile.TemporaryDirectory() as tmp:
            gcode_path = Path(tmp) / "plate_1.gcode"
            gcode_path.write_text(self._fixture_text(), encoding="utf-8")

            early_ctx = types.SimpleNamespace(
                step=ns.Step.posSlice, gcode_path=str(gcode_path)
            )
            early = capability.execute(early_ctx)
            self.assertEqual(early.kind, "success")
            self.assertEqual(gcode_path.read_text(encoding="utf-8"), self._fixture_text())

            capability.get_config = lambda: json.dumps(
                {
                    "enabled": True,
                    "mode": "pause",
                    "comment": "photo checkpoint",
                    "pause_gcode": "M400 U1",
                }
            )
            post_ctx = types.SimpleNamespace(
                step=ns.Step.psGCodePostProcess, gcode_path=str(gcode_path)
            )
            result = capability.execute(post_ctx)
            self.assertEqual(result.kind, "success")
            self.assertIn("pause", result.message)
            updated = gcode_path.read_text(encoding="utf-8")
            lines = updated.splitlines()
            marker_index = next(
                index for index, line in enumerate(lines) if line.startswith("; layer4-checkpoint:")
            )
            self.assertEqual(lines[marker_index], "; layer4-checkpoint: photo checkpoint")
            self.assertEqual(lines[marker_index + 1], "M400 U1")
            self.assertEqual(lines[marker_index + 2], "; CHANGE_LAYER")

            capability.get_config = lambda: json.dumps({"enabled": False})
            disabled = capability.execute(post_ctx)
            self.assertEqual(disabled.kind, "skipped")
            self.assertEqual(gcode_path.read_text(encoding="utf-8"), updated)


if __name__ == "__main__":
    unittest.main()
