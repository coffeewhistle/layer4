from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

Vec3 = tuple[float, float, float]


@dataclass(frozen=True)
class Triangle:
    v1: Vec3
    v2: Vec3
    v3: Vec3

    def cross_and_area(self) -> tuple[Vec3, float]:
        ax, ay, az = (
            self.v2[0] - self.v1[0],
            self.v2[1] - self.v1[1],
            self.v2[2] - self.v1[2],
        )
        bx, by, bz = (
            self.v3[0] - self.v1[0],
            self.v3[1] - self.v1[1],
            self.v3[2] - self.v1[2],
        )
        cx = ay * bz - az * by
        cy = az * bx - ax * bz
        cz = ax * by - ay * bx
        mag = (cx * cx + cy * cy + cz * cz) ** 0.5
        if mag == 0.0:
            return (0.0, 0.0, 0.0), 0.0
        return (cx / mag, cy / mag, cz / mag), 0.5 * mag


def load_stl(path: str | Path) -> list[Triangle]:
    """Load triangles from either a binary or ASCII STL file."""
    data = Path(path).read_bytes()
    if _looks_binary_stl(data):
        return _parse_binary_stl(data)
    return _parse_ascii_stl(data.decode("utf-8", errors="ignore"))


def _looks_binary_stl(data: bytes) -> bool:
    if len(data) < 84:
        return False
    tri_count = struct.unpack_from("<I", data, 80)[0]
    expected_len = 84 + tri_count * 50
    return expected_len == len(data)


def _parse_binary_stl(data: bytes) -> list[Triangle]:
    tri_count = struct.unpack_from("<I", data, 80)[0]
    triangles: list[Triangle] = []
    offset = 84
    for _ in range(tri_count):
        # skip normal (3 floats), read 3 vertices (9 floats), skip attribute uint16
        vals = struct.unpack_from("<12fH", data, offset)
        offset += 50
        v1 = (vals[3], vals[4], vals[5])
        v2 = (vals[6], vals[7], vals[8])
        v3 = (vals[9], vals[10], vals[11])
        triangles.append(Triangle(v1, v2, v3))
    return triangles


def _parse_ascii_stl(text: str) -> list[Triangle]:
    triangles: list[Triangle] = []
    verts: list[Vec3] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.lower().startswith("vertex "):
            parts = line.split()
            if len(parts) >= 4:
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
                if len(verts) == 3:
                    triangles.append(Triangle(verts[0], verts[1], verts[2]))
                    verts = []
    return triangles
