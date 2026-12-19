from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path

from layer4.analyzer.mesh import load_model
from layer4.analyzer.stl import Triangle


@dataclass(frozen=True)
class AnalysisReport:
    triangle_count: int
    size_xyz_mm: tuple[float, float, float]
    min_z_mm: float
    bed_contact_area_mm2: float
    overhang_area_mm2: float
    overhang_ratio: float
    stability_ratio: float
    sharp_base_corners: int
    flags: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


def _edge_angle_deg(p_prev: tuple[float, float], p_curr: tuple[float, float], p_next: tuple[float, float]) -> float:
    ax, ay = p_prev[0] - p_curr[0], p_prev[1] - p_curr[1]
    bx, by = p_next[0] - p_curr[0], p_next[1] - p_curr[1]
    mag_a = math.hypot(ax, ay)
    mag_b = math.hypot(bx, by)
    if mag_a == 0.0 or mag_b == 0.0:
        return 180.0
    cos_val = max(-1.0, min(1.0, (ax * bx + ay * by) / (mag_a * mag_b)))
    return math.degrees(math.acos(cos_val))


def _convex_hull_2d(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = sorted(set((round(x, 3), round(y, 3)) for x, y in points))
    if len(pts) <= 2:
        return pts

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)

    upper: list[tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)

    return lower[:-1] + upper[:-1]


def analyze_triangles(
    triangles: list[Triangle],
    overhang_angle_deg: float = 45.0,
    bed_tolerance_mm: float = 0.2,
    sharp_corner_max_deg: float = 100.0,
) -> AnalysisReport:
    """Compute deterministic print-risk metrics from mesh triangles.

    Assumes Z is up and the model's lowest Z sits on the build plate.
    """
    if not triangles:
        raise ValueError("Cannot analyze an empty mesh (0 triangles).")

    xs = [v[0] for t in triangles for v in (t.v1, t.v2, t.v3)]
    ys = [v[1] for t in triangles for v in (t.v1, t.v2, t.v3)]
    zs = [v[2] for t in triangles for v in (t.v1, t.v2, t.v3)]

    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    min_z, max_z = min(zs), max(zs)

    size_x = max_x - min_x
    size_y = max_y - min_y
    size_z = max_z - min_z

    # A downward-facing face with normal.z < -cos(overhang_angle_from_horizontal)
    # Using standard slicer convention: 45° overhang from vertical means nz < -sin(45°).
    overhang_nz_threshold = -math.sin(math.radians(90.0 - overhang_angle_deg))

    bed_contact_area = 0.0
    overhang_area = 0.0
    total_area = 0.0
    base_points: list[tuple[float, float]] = []

    for tri in triangles:
        normal, area = tri.cross_and_area()
        if area <= 0.0:
            continue
        total_area += area

        on_bed = all(abs(v[2] - min_z) <= bed_tolerance_mm for v in (tri.v1, tri.v2, tri.v3))
        if on_bed:
            bed_contact_area += area
            for v in (tri.v1, tri.v2, tri.v3):
                base_points.append((v[0], v[1]))
            continue

        # Any elevated downward-facing triangle steeper than threshold counts as overhang risk.
        if normal[2] < overhang_nz_threshold:
            overhang_area += area

    overhang_ratio = overhang_area / total_area if total_area > 0.0 else 0.0
    # Height divided by equivalent contact diameter
    contact_span = math.sqrt(max(bed_contact_area, 0.001))
    stability_ratio = size_z / contact_span if size_z > 0.0 else 0.0

    hull = _convex_hull_2d(base_points)
    sharp_corners = 0
    if len(hull) >= 3:
        for i in range(len(hull)):
            angle = _edge_angle_deg(hull[i - 1], hull[i], hull[(i + 1) % len(hull)])
            if angle <= sharp_corner_max_deg:
                sharp_corners += 1

    flags: list[str] = []
    if overhang_area >= 5.0 and overhang_ratio >= 0.02:
        flags.append("overhang_risk")
    if sharp_corners >= 3 and max(size_x, size_y) >= 30.0:
        flags.append("sharp_corner_warp_risk")
    if size_z >= 25.0 and stability_ratio >= 2.5:
        flags.append("low_bed_contact_stability")

    return AnalysisReport(
        triangle_count=len(triangles),
        size_xyz_mm=(round(size_x, 2), round(size_y, 2), round(size_z, 2)),
        min_z_mm=round(min_z, 3),
        bed_contact_area_mm2=round(bed_contact_area, 2),
        overhang_area_mm2=round(overhang_area, 2),
        overhang_ratio=round(overhang_ratio, 4),
        stability_ratio=round(stability_ratio, 2),
        sharp_base_corners=sharp_corners,
        flags=flags,
    )


def analyze_stl(path: str | Path) -> AnalysisReport:
    """Analyze an STL file. Kept for backwards compatibility."""
    return analyze_triangles(load_model(path))


def analyze_model(path: str | Path) -> AnalysisReport:
    """Analyze an STL or 3MF model file, dispatching on the file extension."""
    return analyze_triangles(load_model(path))
