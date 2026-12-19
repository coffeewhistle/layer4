# OrcaSlicer CLI strict verification

Roadmap item: `orca-cli-strict-verification` (Tier 2).

Tested on 2026-12-19 with **OrcaSlicer 2.5.3** on Windows.

The exact CLI version is written to the debug log first line by OrcaSlicer:

```text
cli mode, Current OrcaSlicer Version 2.5.3
```

## What the exported file is

`layer4 analyze --export-overrides` writes a partial OrcaSlicer **user process
preset** that inherits from an installed base process preset. The default base
is `0.20mm Standard @BBL X1C`, which the 2.5.3 bundle lists as compatible with
the `Bambu Lab P1S 0.4 nozzle` machine preset. Use `--base-preset` to inherit
from a different installed process preset.

For the 60 x 40 x 10 mm test box (`sharp_corner_warp_risk`) with `--filament pla`,
the exported file was:

```json
{
  "name": "layer4-pla-overrides",
  "from": "User",
  "inherits": "0.20mm Standard @BBL X1C",
  "version": "2.8.0.16",
  "print_settings_id": "layer4-pla-overrides",
  "brim_type": "outer_only",
  "brim_width": "5",
  "brim_object_gap": "0.1",
  "initial_layer_speed": "30"
}
```

OrcaSlicer 2.5.3 needs the `name`, `from`, `inherits`, and `version` fields on
a user preset file. It also determines the preset kind from the path, so the
exported JSON must be placed in a directory named `process` under the active
user profile folder, for example `<datadir>/user/default/process/`.
`--load-settings` cannot load an arbitrary `overrides.json` from a temporary
directory.

## Exact invocation tested

A clean temporary OrcaSlicer data directory (`<datadir>`) was used, containing
the installed `system` preset bundle plus `user/default/` test presets that
inherit from bundled system presets:

- `user/default/machine/layer4-p1s.json`: inherits `Bambu Lab P1S 0.4 nozzle`
- `user/default/filament/layer4-pla.json`: inherits `Bambu PLA Basic @BBL P1S 0.4 nozzle`

1. Export the process override preset from `layer4`:

```bash
PYTHONPATH=src python -m layer4 analyze box_60x40x10.stl --filament pla \
  --export-overrides "<datadir>/user/default/process/layer4-pla-overrides.json"
```

2. Slice headlessly with strict warnings enabled:

```powershell
orca-slicer.exe --datadir "<datadir>" --outputdir "<out>" `
  --slice 1 --strict `
  --load-settings "<datadir>\user\default\machine\layer4-p1s.json;<datadir>\user\default\process\layer4-pla-overrides.json" `
  --load-filaments "<datadir>\user\default\filament\layer4-pla.json" `
  --debug 5 --logfile "<datadir>\orca.log" `
  box_60x40x10.stl
```

## Observed result

- OrcaSlicer exit code: `0`
- stdout / stderr: empty
- Output: `plate_1.gcode` (280,997 bytes in this run)
- No strict-mode warnings were reported.

Running the same `--load-settings` and `--load-filaments` values with
`--export-settings -` confirmed the override keys were applied on top of the
inherited base preset:

```text
brim_type: outer_only
brim_width: 5
brim_object_gap: 0.1
initial_layer_speed: ["30", "30"]
print_settings_id: layer4-pla-overrides
layer_height: 0.2
```

The test STL was generated in Python for the verification run and is not
committed to the repository.
