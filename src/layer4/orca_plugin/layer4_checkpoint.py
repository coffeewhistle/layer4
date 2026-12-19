# /// script
# requires-python = ">=3.12"
#
# [tool.orcaslicer.plugin]
# name = "Layer 4 Checkpoint"
# description = "Inserts a configurable comment and/or pause at the end of layer 4 for an inspection checkpoint."
# author = "layer4 contributors"
# version = "0.1.0"
# type = "slicing-pipeline"
# ///
"""OrcaSlicer slicing-pipeline plugin: Layer 4 Checkpoint.

Works as a single-file OrcaSlicer plugin and is also importable by layer4's
unit tests without OrcaSlicer installed. The hook runs at
`orca.slicing.Step.psGCodePostProcess` and edits the exported G-code working
file in place, immediately before the `; CHANGE_LAYER` marker that starts
layer 5 (the end of layer 4).

Modes:
- "comment": insert a `; layer4-checkpoint: ...` comment.
- "pause": insert the comment plus `pause_gcode` (default `M400 U1`, which
  matches Bambu P1S `machine_pause_gcode` in OrcaSlicer 2.5.3 output).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

try:
    import orca
except ModuleNotFoundError as error:  # pragma: no cover - exercised with a fake module in tests
    if error.name != "orca":
        raise
    orca = None  # type: ignore[assignment]


MARKER_PREFIX = "; layer4-checkpoint"
CHANGE_LAYER_MARKER = "; CHANGE_LAYER"

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "mode": "comment",
    "layer": 4,
    "comment": "layer 4 complete - inspect corners and first layer before continuing",
    "pause_gcode": "M400 U1",
}


@dataclass(frozen=True)
class CheckpointResult:
    text: str
    changed: bool
    message: str


def layer4_checkpoint_gcode(
    text: str,
    *,
    layer: int = 4,
    mode: str = "comment",
    comment: str = DEFAULTS["comment"],
    pause_gcode: str = "M400 U1",
) -> CheckpointResult:
    """Return G-code with a checkpoint inserted at the end of `layer`.

    The insertion point is directly before the `; CHANGE_LAYER` marker that
    begins `layer + 1`. If that marker is absent, or a checkpoint marker is
    already present, the original text is returned unchanged.
    """
    if isinstance(layer, bool) or not isinstance(layer, int) or layer < 1:
        raise ValueError("layer must be a positive integer")

    action = str(mode).strip().lower()
    if action not in {"comment", "pause"}:
        raise ValueError("mode must be 'comment' or 'pause'")

    clean_comment = " ".join(str(comment).splitlines()).strip() or str(DEFAULTS["comment"])
    pause_lines = [line.strip() for line in str(pause_gcode).splitlines() if line.strip()]
    if action == "pause" and not pause_lines:
        raise ValueError("pause_gcode must contain at least one G-code line when mode is 'pause'")

    lines = text.splitlines(keepends=True)
    if any(line.lstrip().startswith(MARKER_PREFIX) for line in lines):
        return CheckpointResult(
            text=text,
            changed=False,
            message="Layer 4 Checkpoint already present; G-code unchanged.",
        )

    layer_starts = [
        index for index, line in enumerate(lines) if line.strip() == CHANGE_LAYER_MARKER
    ]
    if len(layer_starts) <= layer:
        return CheckpointResult(
            text=text,
            changed=False,
            message=(
                f"Layer 4 Checkpoint skipped: found {len(layer_starts)} layer marker(s); "
                f"no marker for the start of layer {layer + 1}."
            ),
        )

    insert_at = layer_starts[layer]
    newline = "\r\n" if lines[insert_at].endswith("\r\n") else "\n"
    inserted = [f"{MARKER_PREFIX}: {clean_comment}{newline}"]
    if action == "pause":
        inserted.extend(f"{pause_line}{newline}" for pause_line in pause_lines)

    updated = "".join(lines[:insert_at] + inserted + lines[insert_at:])
    return CheckpointResult(
        text=updated,
        changed=True,
        message=f"Layer 4 Checkpoint inserted ({action}) at end of layer {layer}.",
    )


def _normalise_config(raw: object) -> dict[str, Any]:
    if raw is None or raw == "":
        incoming: object = {}
    elif isinstance(raw, str):
        try:
            incoming = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ValueError(f"invalid plugin config JSON: {error}") from error
    else:
        incoming = raw
    if not isinstance(incoming, dict):
        raise ValueError("plugin config must be a JSON object")

    config = {**DEFAULTS, **incoming}
    enabled = config["enabled"]
    if isinstance(enabled, str):
        config["enabled"] = enabled.strip().lower() not in {"0", "false", "no", "off", ""}
    else:
        config["enabled"] = bool(enabled)
    try:
        layer = config["layer"]
        if isinstance(layer, bool):
            raise ValueError
        config["layer"] = int(layer)
    except (TypeError, ValueError) as error:
        raise ValueError("layer must be a positive integer") from error
    config["mode"] = str(config["mode"]).strip().lower()
    config["comment"] = str(config["comment"])
    config["pause_gcode"] = str(config["pause_gcode"])
    return config


if orca is not None:

    class Layer4CheckpointCapability(orca.slicing.SlicingPipelineCapabilityBase):
        def get_name(self):
            return "Layer 4 Checkpoint"

        def get_default_config(self):
            return dict(DEFAULTS)

        def execute(self, ctx):
            if ctx.step != orca.slicing.Step.psGCodePostProcess:
                return orca.ExecutionResult.success()
            try:
                config = _normalise_config(self.get_config())
            except Exception as error:
                return orca.ExecutionResult.failure(
                    orca.PluginResult.RecoverableError,
                    f"Layer 4 Checkpoint: {error}",
                )
            if not config["enabled"]:
                return orca.ExecutionResult.skipped(
                    "Layer 4 Checkpoint is disabled; G-code unchanged."
                )

            gcode_path = getattr(ctx, "gcode_path", "")
            if not gcode_path:
                return orca.ExecutionResult.skipped(
                    "Layer 4 Checkpoint: no gcode_path; G-code unchanged."
                )
            try:
                with open(gcode_path, "r", encoding="utf-8", errors="replace", newline="") as handle:
                    original = handle.read()
                result = layer4_checkpoint_gcode(
                    original,
                    layer=config["layer"],
                    mode=config["mode"],
                    comment=config["comment"],
                    pause_gcode=config["pause_gcode"],
                )
                if result.changed:
                    with open(gcode_path, "w", encoding="utf-8", newline="") as handle:
                        handle.write(result.text)
                return orca.ExecutionResult.success(result.message)
            except Exception as error:
                return orca.ExecutionResult.failure(
                    orca.PluginResult.RecoverableError,
                    f"Layer 4 Checkpoint: {error}",
                )

    @orca.plugin
    class Layer4CheckpointPlugin(orca.base):
        def register_capabilities(self):
            orca.register_capability(Layer4CheckpointCapability)
