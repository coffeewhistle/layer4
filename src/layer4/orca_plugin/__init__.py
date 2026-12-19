"""Thin OrcaSlicer integration helpers, kept isolated from core analysis.

Tier 1 contributors never need OrcaSlicer installed to import or test this
module. The process-profile format and CLI invocation were verified against
OrcaSlicer 2.5.3; see docs/orca-cli-strict-verification.md for the exact
invocation and observed results.
"""

from __future__ import annotations

import json
from pathlib import Path

# Verified against OrcaSlicer 2.5.3: this bundled preset is compatible with
# the Bambu Lab P1S 0.4 nozzle machine preset and accepts layer4 overrides.
DEFAULT_BASE_PROCESS_PRESET = "0.20mm Standard @BBL X1C"
DEFAULT_PROFILE_VERSION = "2.8.0.16"


def build_process_override_profile(
    overrides: dict[str, str],
    *,
    preset_name: str,
    base_preset: str = DEFAULT_BASE_PROCESS_PRESET,
    profile_version: str = DEFAULT_PROFILE_VERSION,
) -> dict[str, object]:
    """Return a partial OrcaSlicer user process preset that inherits base_preset.

    OrcaSlicer 2.5.3 resolves a `--load-settings` file's preset type from its
    parent directory name (`process`, `machine`, or `filament`). The file also
    needs `name`, `from`, `inherits`, and `version` metadata. An override-only
    profile inherits everything else from the named base preset.
    """
    name = preset_name.strip()
    base = base_preset.strip()
    if not name:
        raise ValueError("preset_name must not be empty")
    if not base:
        raise ValueError("base_preset must not be empty")

    profile: dict[str, object] = {
        "name": name,
        "from": "User",
        "inherits": base,
        "version": profile_version,
        "print_settings_id": name,
    }
    profile.update({str(key): str(value) for key, value in overrides.items()})
    return profile


def write_process_override_profile(
    path: str | Path,
    overrides: dict[str, str],
    *,
    preset_name: str,
    base_preset: str = DEFAULT_BASE_PROCESS_PRESET,
    profile_version: str = DEFAULT_PROFILE_VERSION,
) -> dict[str, object]:
    """Write a loadable OrcaSlicer process override preset JSON file."""
    profile = build_process_override_profile(
        overrides,
        preset_name=preset_name,
        base_preset=base_preset,
        profile_version=profile_version,
    )
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    return profile


def describe_integration() -> str:
    return (
        "layer4 OrcaSlicer integration exports loadable partial process presets "
        "for headless orca-slicer --load-settings and ships an opt-in Layer 4 "
        "Checkpoint slicing-pipeline plugin for psGCodePostProcess."
    )
