# layer4

Pre-flight analysis, Layer 4 vision checks, and post-print tuning for **OrcaSlicer** and **Bambu P1S** (extensible to other printers and slicers).

Most 3D printing beginners don't want to learn 200 slicer knobs—they just want corners not to lift, overhangs not to droop, and printed parts to fit. **layer4** aims to close that loop:

1. **Pre-print geometry analysis** (deterministic, local, no LLM required) — inspects an STL or 3MF file from the build-plate orientation to flag overhang risk, low bed-contact stability, sharp-corner warp risk, thin walls, floating islands, and aspect ratio.
2. **Declarative tuning rules** — maps risk flags + filament type to concrete OrcaSlicer parameter overrides with plain-English explanations and source links.
3. **Vision checkpoints** — standardized Layer 4 (lifting/warping/first-layer squish) and post-print (stringing/overhangs/layer lines) inspection prompts, structured defect schemas, and a response validator that maps validated defects to OrcaSlicer overrides (see [docs/vision-validator.md](docs/vision-validator.md)).
4. **Human-in-the-loop calibration log** — records caliper measurements and visual inspection notes to track real printer/filament adjustments over time.

## Quick start (zero dependencies, Python 3.11+)

```bash
python -m layer4 analyze path/to/model.stl --filament petg
python -m layer4 analyze path/to/model.3mf --filament petg
python -m layer4 inspect-prompt --stage layer4
python -m layer4 validate-inspection inspection.json --stage layer4
python -m layer4 defects
python -m layer4 validate
python -m layer4 log-measurement --feature hole_m3 --expected 3.0 --actual 2.82 --filament pla
python -m layer4 recommend-compensation --log calibration_log.jsonl --filament pla
```

To export the recommended tuning overrides as a loadable OrcaSlicer user
process preset, add `--export-overrides layer4-petg-overrides.json` to
`analyze`. Place that file inside your OrcaSlicer user profile's `process/`
folder before passing it to `--load-settings`. See
[docs/orca-cli-strict-verification.md](docs/orca-cli-strict-verification.md)
for the verified OrcaSlicer 2.5.3 CLI invocation.

An opt-in OrcaSlicer slicing-pipeline plugin for a configurable Layer 4
checkpoint comment or pause lives at
`src/layer4/orca_plugin/layer4_checkpoint.py`; see
[docs/layer4-checkpoint-plugin.md](docs/layer4-checkpoint-plugin.md).

*(Run with `PYTHONPATH=src` if not installed as an editable package, or install with `pip install -e .`)*

## Contribute (humans & coding agents)

Paste this prompt into your coding agent (Claude Code, Codex, Cursor, Gemini CLI, etc.):

```text
Help build layer4: read https://raw.githubusercontent.com/coffeewhistle/layer4/main/join.txt and pick a contribution that fits this machine.
```

See [join.txt](join.txt), [AGENTS.md](AGENTS.md), and [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT — see [LICENSE](LICENSE).
