"""Thin OrcaSlicer plugin stub.

Kept isolated from core so Tier 1 contributors never need OrcaSlicer installed.
See https://github.com/SoftFever/OrcaSlicer/wiki for Plugin API details.
"""

from __future__ import annotations


def describe_integration() -> str:
    return (
        "layer4 OrcaSlicer integration supports headless process override JSON "
        "export today and targets SlicingPipelineCapabilityBase for live plugin hooks."
    )
