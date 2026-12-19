# Vision response validator

`layer4 validate-inspection` checks a vision model's Layer 4 or final
inspection JSON against the schema from `layer4 inspect-prompt --stage ...`
and maps validated defects to recommended OrcaSlicer overrides.

## Usage

```bash
# from a file
python -m layer4 validate-inspection inspection.json --stage layer4 --filament pla

# from stdin
python -m layer4 inspect-prompt --stage layer4   # build the prompt first
cat inspection.json | python -m layer4 validate-inspection - --stage final --filament petg
```

Exit code is `0` when the response is valid and `1` otherwise. The JSON
result on stdout always includes `ok`, `errors`, `warnings`, the normalized
valid `findings`, `defect_ids`, and `recommended_overrides`.

## Validation rules

- Payload must be a JSON object with `stage` (`layer4`/`final`), `verdict`
  (`pass`/`warn`/`fail`), `findings` (list), and `recommended_action`
  (`continue`/`pause_and_check`/`adjust_and_reprint`).
- `--stage`, when given, must match the payload stage.
- Each finding needs a `defect_id` that exists in `data/defects.json` and is
  allowed at that stage, a `severity` of `low`/`medium`/`high`, a numeric
  `confidence` between 0.0 and 1.0, and a non-empty `observation`.
- Only individually valid findings contribute overrides; duplicate defects
  and verdict/finding inconsistencies are reported as warnings.

## Defect-to-override mapping

| Defect | Source | Overrides |
|---|---|---|
| `corner_lifting` | `sharp_corner_warp_risk` rule (`data/rules/core.json`) | brim + slower first layer; filament-aware width |
| `drooping_overhangs` | `overhang_risk` rule | tree supports + overhang slowdown |
| `poor_first_layer_adhesion` | existing first-layer rule values | `brim_width=5`, `initial_layer_speed=30`, `initial_layer_infill_speed=45` |
| `stringing` | OrcaSlicer direct-drive default | `retraction_length=0.8` |
| `elephant_foot` | bundled process-template default | `elefant_foot_compensation=0.15` |
| `tight_holes` | starter increment | `xy_hole_compensation=0.1` (adjust after caliper checks) |
