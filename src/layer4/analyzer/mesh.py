"""Format-dispatching mesh loader for analyzer inputs (.stl and .3mf)."""

from __future__ import annotations

from pathlib import Path

from layer4.analyzer.stl import Triangle, load_stl
from layer4.analyzer.threemf import load_3mf

__all__ = ["Triangle", "load_3mf", "load_model", "load_stl"]


def load_model(path: str | Path) -> list[Triangle]:
    """Load triangles from an STL (``.stl``) or 3MF (``.3mf``) file."""
    model_path = Path(path)
    suffix = model_path.suffix.lower()
    if suffix == ".stl":
        return load_stl(model_path)
    if suffix == ".3mf":
        return load_3mf(model_path)
    raise ValueError(
        f"Unsupported model format '{suffix or '<none>'}' for '{model_path}'. "
        "Use a .stl or .3mf file."
    )
