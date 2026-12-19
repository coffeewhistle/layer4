"""Minimal 3MF mesh reader using only the Python standard library.

Supports the common subset produced by slicers such as OrcaSlicer:

- ``_rels/.rels`` pointing at the root ``3dmodel.model`` part (or the
  conventional ``3D/3dmodel.model`` location)
- mesh ``<object>`` resources with ``<vertices>`` / ``<triangles>``
- ``<build>`` items and nested ``<components>`` with 12-number transforms
- production-extension external model parts referenced with ``p:path``

Only ``zipfile`` and ``xml.etree.ElementTree`` are used, so Tier 1 analysis of
``.3mf`` files needs no third-party packages.
"""

from __future__ import annotations

import posixpath
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from layer4.analyzer.stl import Triangle

Vec3 = tuple[float, float, float]
# Row-major 3x3 rotation followed by translation: (m00, m01, m02, m10, ...,
# m22, tx, ty, tz), as used by 3MF ``transform`` attributes.
Transform = tuple[float, ...]
IDENTITY_TRANSFORM: Transform = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)

_UNIT_TO_MM = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}


def _local_name(name: str) -> str:
    return name.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _attribute(element: ElementTree.Element, name: str) -> str | None:
    for key, value in element.attrib.items():
        if _local_name(key) == name:
            return value
    return None


def _children(element: ElementTree.Element, name: str) -> list[ElementTree.Element]:
    return [child for child in element if _local_name(child.tag) == name]


def _child(element: ElementTree.Element, name: str) -> ElementTree.Element | None:
    for child in element:
        if _local_name(child.tag) == name:
            return child
    return None


def _parse_transform(raw: str | None, *, context: str) -> Transform:
    if raw is None or not raw.strip():
        return IDENTITY_TRANSFORM
    parts = raw.split()
    if len(parts) != 12:
        raise ValueError(f"3MF {context}: transform must contain 12 numbers, got {len(parts)}.")
    try:
        return tuple(float(part) for part in parts)
    except ValueError as error:
        raise ValueError(f"3MF {context}: transform contains a non-numeric value.") from error


def _apply_transform(transform: Transform, vertex: Vec3) -> Vec3:
    x, y, z = vertex
    return (
        transform[0] * x + transform[1] * y + transform[2] * z + transform[9],
        transform[3] * x + transform[4] * y + transform[5] * z + transform[10],
        transform[6] * x + transform[7] * y + transform[8] * z + transform[11],
    )


def _compose_transforms(outer: Transform, inner: Transform) -> Transform:
    """Return ``outer`` applied after ``inner``."""

    def rotate(row: int, col: int) -> float:
        return sum(outer[row * 3 + k] * inner[k * 3 + col] for k in range(3))

    rotation = tuple(rotate(row, col) for row in range(3) for col in range(3))
    translation = tuple(
        sum(outer[row * 3 + k] * inner[9 + k] for k in range(3)) + outer[9 + row]
        for row in range(3)
    )
    return rotation + translation


def _resolve_target(base_part: str, target: str) -> str:
    cleaned = target.strip().split("#", 1)[0]
    if cleaned.startswith("/"):
        return posixpath.normpath(cleaned.lstrip("/"))
    base_dir = posixpath.dirname(base_part)
    return posixpath.normpath(posixpath.join(base_dir, cleaned)) if base_dir else posixpath.normpath(cleaned)


class _ThreeMFArchive:
    def __init__(self, path: Path) -> None:
        try:
            self._zip = zipfile.ZipFile(path)
        except zipfile.BadZipFile as error:
            raise ValueError(f"Cannot read 3MF file '{path}': not a ZIP/3MF archive.") from error
        self._names_by_lower = {name.lower(): name for name in self._zip.namelist()}
        self._parsed_parts: dict[str, tuple[ElementTree.Element, dict[str, ElementTree.Element], float]] = {}

    def close(self) -> None:
        self._zip.close()

    def _actual_name(self, name: str) -> str | None:
        return self._names_by_lower.get(name.lower())

    def _read_part(self, part_name: str) -> bytes:
        actual = self._actual_name(part_name)
        if actual is None:
            raise ValueError(f"3MF archive is missing part '{part_name}'.")
        return self._zip.read(actual)

    def root_model_part(self) -> str:
        rels_name = self._actual_name("_rels/.rels")
        if rels_name is not None:
            try:
                rels_root = ElementTree.fromstring(self._zip.read(rels_name))
            except ElementTree.ParseError:
                rels_root = None
            if rels_root is not None:
                for element in rels_root.iter():
                    if _local_name(element.tag) != "Relationship":
                        continue
                    rel_type = _attribute(element, "Type") or ""
                    target = _attribute(element, "Target")
                    if target and "3dmodel" in rel_type:
                        resolved = _resolve_target("", target)
                        if self._actual_name(resolved) is not None:
                            return resolved
        conventional = self._actual_name("3D/3dmodel.model")
        if conventional is not None:
            return conventional
        raise ValueError(
            "3MF archive does not contain a 3dmodel.model part "
            "(checked _rels/.rels and 3D/3dmodel.model)."
        )

    def parse_part(self, part_name: str) -> tuple[ElementTree.Element, dict[str, ElementTree.Element], float]:
        actual = self._actual_name(part_name)
        if actual is None:
            raise ValueError(f"3MF archive is missing part '{part_name}'.")
        if actual in self._parsed_parts:
            return self._parsed_parts[actual]

        try:
            root = ElementTree.fromstring(self._zip.read(actual))
        except ElementTree.ParseError as error:
            raise ValueError(f"3MF part '{actual}' is not valid XML: {error}") from error
        if _local_name(root.tag) != "model":
            raise ValueError(f"3MF part '{actual}' does not have a <model> root element.")

        unit = (_attribute(root, "unit") or "millimeter").strip().lower()
        scale = _UNIT_TO_MM.get(unit)
        if scale is None:
            raise ValueError(f"3MF part '{actual}' uses unsupported unit '{unit}'.")

        objects: dict[str, ElementTree.Element] = {}
        resources = _child(root, "resources")
        if resources is not None:
            for obj in _children(resources, "object"):
                object_id = _attribute(obj, "id")
                if object_id is not None:
                    objects[object_id] = obj
        parsed = (root, objects, scale)
        self._parsed_parts[actual] = parsed
        return parsed

    def resolve_object(
        self,
        part_name: str,
        object_id: str,
        transform: Transform,
        triangles: list[Triangle],
        stack: tuple[tuple[str, str], ...],
    ) -> None:
        actual_part = self._actual_name(part_name)
        if actual_part is None:
            raise ValueError(f"3MF archive is missing part '{part_name}'.")
        key = (actual_part, object_id)
        if key in stack:
            chain = " -> ".join(f"{part}#{oid}" for part, oid in (*stack, key))
            raise ValueError(f"3MF component reference cycle detected: {chain}.")
        _, objects, unit_scale = self.parse_part(actual_part)
        obj = objects.get(object_id)
        if obj is None:
            raise ValueError(f"3MF part '{actual_part}' has no object with id '{object_id}'.")

        mesh = _child(obj, "mesh")
        if mesh is not None:
            self._append_mesh_triangles(mesh, transform, unit_scale, triangles, actual_part)
            return

        components = _child(obj, "components")
        if components is None:
            return
        for component in _children(components, "component"):
            child_id = _attribute(component, "objectid")
            if child_id is None:
                raise ValueError(f"3MF part '{actual_part}' has a <component> without objectid.")
            child_path = _attribute(component, "path")
            child_part = _resolve_target(actual_part, child_path) if child_path else actual_part
            child_transform = _parse_transform(
                _attribute(component, "transform"),
                context=f"component in '{actual_part}'",
            )
            self.resolve_object(
                child_part,
                child_id,
                _compose_transforms(transform, child_transform),
                triangles,
                (*stack, key),
            )

    def _append_mesh_triangles(
        self,
        mesh: ElementTree.Element,
        transform: Transform,
        unit_scale: float,
        triangles: list[Triangle],
        part_name: str,
    ) -> None:
        vertices_element = _child(mesh, "vertices")
        triangles_element = _child(mesh, "triangles")
        if vertices_element is None or triangles_element is None:
            return

        vertices: list[Vec3] = []
        for vertex in _children(vertices_element, "vertex"):
            x_raw = _attribute(vertex, "x")
            y_raw = _attribute(vertex, "y")
            z_raw = _attribute(vertex, "z")
            if x_raw is None or y_raw is None or z_raw is None:
                raise ValueError(f"3MF part '{part_name}' has a <vertex> without x/y/z coordinates.")
            try:
                point: Vec3 = (
                    float(x_raw) * unit_scale,
                    float(y_raw) * unit_scale,
                    float(z_raw) * unit_scale,
                )
            except ValueError as error:
                raise ValueError(f"3MF part '{part_name}' has a non-numeric vertex coordinate.") from error
            vertices.append(_apply_transform(transform, point))

        for triangle in _children(triangles_element, "triangle"):
            v1_raw = _attribute(triangle, "v1")
            v2_raw = _attribute(triangle, "v2")
            v3_raw = _attribute(triangle, "v3")
            if v1_raw is None or v2_raw is None or v3_raw is None:
                raise ValueError(f"3MF part '{part_name}' has a <triangle> without v1/v2/v3 indices.")
            try:
                indices: tuple[int, int, int] = (int(v1_raw), int(v2_raw), int(v3_raw))
            except ValueError as error:
                raise ValueError(f"3MF part '{part_name}' has a non-integer triangle index.") from error
            if any(index < 0 or index >= len(vertices) for index in indices):
                raise ValueError(
                    f"3MF part '{part_name}' has a triangle index outside its vertex list "
                    f"({len(vertices)} vertices)."
                )
            triangles.append(Triangle(vertices[indices[0]], vertices[indices[1]], vertices[indices[2]]))


def load_3mf(path: str | Path) -> list[Triangle]:
    """Load triangles from a ``.3mf`` archive using only the standard library."""
    archive = _ThreeMFArchive(Path(path))
    try:
        root_part = archive.root_model_part()
        root, objects, _ = archive.parse_part(root_part)
        triangles: list[Triangle] = []

        build = _child(root, "build")
        items = _children(build, "item") if build is not None else []
        if items:
            for item in items:
                object_id = _attribute(item, "objectid")
                if object_id is None:
                    continue
                transform = _parse_transform(
                    _attribute(item, "transform"), context=f"build item in '{root_part}'"
                )
                archive.resolve_object(root_part, object_id, transform, triangles, ())
        else:
            # Fallback for minimal files without a <build>: resolve objects that
            # are not referenced by another object's <components> in the same part.
            referenced: set[str] = set()
            for obj in objects.values():
                components = _child(obj, "components")
                if components is None:
                    continue
                for component in _children(components, "component"):
                    if _attribute(component, "path") is None:
                        child_id = _attribute(component, "objectid")
                        if child_id is not None:
                            referenced.add(child_id)
            for object_id in objects:
                if object_id not in referenced:
                    archive.resolve_object(
                        root_part, object_id, IDENTITY_TRANSFORM, triangles, ()
                    )

        if not triangles:
            raise ValueError(f"3MF file '{path}' contains no mesh triangles.")
        return triangles
    finally:
        archive.close()
