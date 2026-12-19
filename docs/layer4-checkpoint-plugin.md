# Layer 4 Checkpoint OrcaSlicer plugin

`src/layer4/orca_plugin/layer4_checkpoint.py` is an opt-in single-file
OrcaSlicer slicing-pipeline plugin. It hooks
`orca.slicing.Step.psGCodePostProcess` and edits the exported G-code file in
place at the end of layer 4: directly before the `; CHANGE_LAYER` marker that
starts layer 5.

## Configuration

The capability default config is:

```json
{
  "enabled": true,
  "mode": "comment",
  "layer": 4,
  "comment": "layer 4 complete - inspect corners and first layer before continuing",
  "pause_gcode": "M400 U1"
}
```

- `mode: "comment"` inserts only `; layer4-checkpoint: <comment>`.
- `mode: "pause"` inserts the same comment plus each line of `pause_gcode`.
  The default `M400 U1` is the `machine_pause_gcode` value in OrcaSlicer 2.5.3
  G-code output for the Bambu P1S profile.
- `layer` defaults to `4`.
- `enabled: false` skips the hook and leaves G-code unchanged.

The transform is idempotent: if a `; layer4-checkpoint` marker already exists,
or the G-code has no start marker for layer 5, the file is left unchanged.

## Notes

- The plugin imports `orca` only when available, so `layer4`'s Tier 1 unit
  tests and pure `layer4_checkpoint_gcode(...)` calls work without OrcaSlicer
  installed.
- The transform preserves CRLF/LF line endings and was checked against a
  synthetic five-layer fixture plus real OrcaSlicer 2.5.3 G-code for a 50-layer
  Bambu P1S slice. In that real file the inserted `; layer4-checkpoint: ...`
  and `M400 U1` lines landed immediately before the layer-5 `; CHANGE_LAYER`
  marker.
