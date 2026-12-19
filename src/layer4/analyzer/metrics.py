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
    thin_wall_count: int
    thin_wall_min_width_mm: float | None
    thin_wall_threshold_mm: float
    floating_island_count: int
    floating_island_area_mm2: float
    floating_island_min_height_mm: float | None
    floating_island_height_threshold_mm: float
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


def _thin_wall_candidates(
    triangles: list[Triangle],
    *,
    max_normal_z: float,
    min_wall_area_mm2: float,
    min_feature_height_mm: float,
) -> list[tuple[float, float, float, float, float, float]]:
    """Return candidate side-wall faces for thin-wall detection.

    A candidate is a near-vertical triangle (|normal.z| below ``max_normal_z``)
    with enough area and height to be a real feature rather than mesh noise.
    Each entry is ``(min_x, max_x, min_y, max_y, min_z, max_z)``.
    """
    candidates: list[tuple[float, float, float, float, float, float]] = []
    for tri in triangles:
        normal, area = tri.cross_and_area()
        if area < min_wall_area_mm2 or abs(normal[2]) > max_normal_z:
            continue
        xs = (tri.v1[0], tri.v2[0], tri.v3[0])
        ys = (tri.v1[1], tri.v2[1], tri.v3[1])
        zs = (tri.v1[2], tri.v2[2], tri.v3[2])
        if max(zs) - min(zs) < min_feature_height_mm:
            continue
        candidates.append((min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)))
    return candidates


def _pair_distance(
    first: tuple[float, float, float, float, float, float],
    second: tuple[float, float, float, float, float, float],
) -> float | None:
    """Return the wall thickness when two side faces are parallel and facing."""
    f_min_x, f_max_x, f_min_y, f_max_y, f_min_z, f_max_z = first
    s_min_x, s_max_x, s_min_y, s_max_y, s_min_z, s_max_z = second

    # Faces must overlap vertically to be part of the same thin feature.
    overlap_z = min(f_max_z, s_max_z) - max(f_min_z, s_min_z)
    if overlap_z <= 0.0:
        return None

    # Both candidates must be flat in the pairing axis: a wall lying in a
    # YZ plane has near-zero X extent, so a pair offset along X really is two
    # opposite faces of a thin slab (not two triangles on the same wall).
    if f_max_x - f_min_x <= 1e-6 and s_max_x - s_min_x <= 1e-6:
        overlap_y = min(f_max_y, s_max_y) - max(f_min_y, s_min_y)
        if overlap_y > 0.0:
            gap_x = abs(f_min_x - s_min_x)
            if gap_x > 1e-6:
                return gap_x

    if f_max_y - f_min_y <= 1e-6 and s_max_y - s_min_y <= 1e-6:
        overlap_x = min(f_max_x, s_max_x) - max(f_min_x, s_min_x)
        if overlap_x > 0.0:
            gap_y = abs(f_min_y - s_min_y)
            if gap_y > 1e-6:
                return gap_y

    return None


def detect_thin_walls(
    triangles: list[Triangle],
    threshold_mm: float = 0.8,
    *,
    max_normal_z: float = 0.1,
    min_wall_area_mm2: float = 1.0,
    min_feature_height_mm: float = 1.0,
) -> tuple[int, float | None]:
    """Detect thin vertical features from paired, facing side-wall triangles.

    The detector pairs near-vertical faces whose vertical and lateral extents
    overlap and whose gap along X or Y is smaller than ``threshold_mm``. This
    measures slab/fin thickness without slicing, so it flags a 0.6 mm fin but
    not an ordinary 3 mm wall or a horizontal shelf.
    """
    if threshold_mm <= 0.0:
        raise ValueError("threshold_mm must be positive.")

    candidates = _thin_wall_candidates(
        triangles,
        max_normal_z=max_normal_z,
        min_wall_area_mm2=min_wall_area_mm2,
        min_feature_height_mm=min_feature_height_mm,
    )
    widths: list[float] = []
    for index, first in enumerate(candidates):
        for second in candidates[index + 1 :]:
            width = _pair_distance(first, second)
            if width is not None and width < threshold_mm:
                widths.append(width)
    if not widths:
        return 0, None
    return len(widths), round(min(widths), 3)


def detect_floating_islands(
    triangles: list[Triangle],
    *,
    min_z_mm: float = 0.0,
    height_threshold_mm: float = 0.4,
    normal_z_epsilon: float = 0.05,
    min_triangle_area_mm2: float = 0.5,
    min_total_area_mm2: float = 1.0,
) -> tuple[int, float, float | None]:
    """Detect horizontal, downward-facing surfaces floating above the bed.

    A candidate triangle faces mostly straight down (``normal.z`` close to
    ``-1``) and every vertex sits at least ``height_threshold_mm`` above the
    mesh's lowest Z. ``min_z_mm`` is the mesh minimum, which the analyzer
    treats as the build plate. Returns ``(triangle_count, area_mm2,
    min_height_mm)``; area is summed only when the total clears
    ``min_total_area_mm2`` so tiny degenerate slivers do not count as islands.
    """
    if height_threshold_mm < 0.0:
        raise ValueError("height_threshold_mm must be non-negative.")

    count = 0
    total_area = 0.0
    min_height: float | None = None
    for tri in triangles:
        normal, area = tri.cross_and_area()
        if area < min_triangle_area_mm2:
            continue
        if normal[2] > -1.0 + normal_z_epsilon:
            continue
        triangle_min_z = min(tri.v1[2], tri.v2[2], tri.v3[2])
        height = triangle_min_z - min_z_mm
        if height <= 0.0 or height < height_threshold_mm:
            continue
        count += 1
        total_area += area
        min_height = height if min_height is None else min(min_height, height)

    if count == 0 or total_area < min_total_area_mm2:
        return 0, 0.0, None
    return count, round(total_area, 3), round(min_height or 0.0, 3)


def analyze_triangles(
    triangles: list[Triangle],
    overhang_angle_deg: float = 45.0,
    bed_tolerance_mm: float = 0.2,
    sharp_corner_max_deg: float = 100.0,
    thin_wall_threshold_mm: float = 0.8,
    floating_island_height_threshold_mm: float = 0.4,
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
    thin_wall_count, thin_wall_min_width = detect_thin_walls(
        triangles, threshold_mm=thin_wall_threshold_mm
    )
    if thin_wall_count > 0:
        flags.append("thin_wall_risk")
    floating_count, floating_area, floating_min_height = detect_floating_islands(
        triangles,
        min_z_mm=min_z,
        height_threshold_mm=floating_island_height_threshold_mm,
    )
    if floating_count > 0:
        flags.append("floating_island_risk")

    return AnalysisReport(
        triangle_count=len(triangles),
        size_xyz_mm=(round(size_x, 2), round(size_y, 2), round(size_z, 2)),
        min_z_mm=round(min_z, 3),
        bed_contact_area_mm2=round(bed_contact_area, 2),
        overhang_area_mm2=round(overhang_area, 2),
        overhang_ratio=round(overhang_ratio, 4),
        stability_ratio=round(stability_ratio, 2),
        sharp_base_corners=sharp_corners,
        thin_wall_count=thin_wall_count,
        thin_wall_min_width_mm=thin_wall_min_width,
        thin_wall_threshold_mm=round(thin_wall_threshold_mm, 3),
        floating_island_count=floating_count,
        floating_island_area_mm2=floating_area,
        floating_island_min_height_mm=floating_min_height,
        floating_island_height_threshold_mm=round(floating_island_height_threshold_mm, 3),
        flags=flags,
    )


def analyze_stl(path: str | Path, *, thin_wall_threshold_mm: float = 0.8, floating_island_height_threshold_mm: float = 0.4) -> AnalysisReport:
    """Analyze an STL file. Kept for backwards compatibility."""
    return analyze_triangles(
        load_model(path),
        thin_wall_threshold_mm=thin_wall_threshold_mm,
        floating_island_height_threshold_mm=floating_island_height_threshold_mm,
    )


def analyze_model(path: str | Path, *, thin_wall_threshold_mm: float = 0.8, floating_island_height_threshold_mm: float = 0.4) -> AnalysisReport:
    """Analyze an STL or 3MF model file, dispatching on the file extension."""
    return analyze_triangles(
        load_model(path),
        thin_wall_threshold_mm=thin_wall_threshold_mm,
        floating_island_height_threshold_mm=floating_island_height_threshold_mm,
    )
