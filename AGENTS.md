# AGENTS.md

Instructions for coding agents working inside the `layer4` repository.

## Project goals & boundaries

`layer4` stays **zero-dependency in core** (Python 3.11+ standard library only) so any Tier 1 contributor can clone, run tests, and submit a PR in seconds. Do not add required third-party dependencies to `src/layer4/`. Optional integrations (such as OrcaSlicer plugin runtime or vision API SDKs) must remain isolated and lazily imported.

### Architecture

- `src/layer4/analyzer/` — Deterministic mesh geometry parsing (STL ASCII & binary, minimal 3MF via stdlib `zipfile` + XML) and risk detectors. No LLM calls here.
- `src/layer4/rules.py` — Loads `data/rules/*.json` and evaluates risk flags + filament into OrcaSlicer process override dicts with plain-English explanations.
- `src/layer4/vision.py` — Standardized prompts and structured JSON response schemas for `layer4` and `final` photo inspections.
- `src/layer4/calibration.py` — Local human-in-the-loop calibration log helper (caliper measurements & visual inspection notes).
- `src/layer4/orca_plugin/` — Thin integration stub for OrcaSlicer's Python Plugin API (`SlicingPipelineCapabilityBase`) and CLI wrapper.
- `src/layer4/validator.py` — Validates `data/rules/*.json`, `data/defects.json`, `data/orca_keys.json`, and `data/roadmap.json`.
- `data/orca_keys.json` — Known-good OrcaSlicer parameter keys and source references.
- `data/rules/` — Declarative tuning rules (`core.json`, etc.).
- `data/defects.json` — Defect taxonomy mapping visible symptoms to root causes and OrcaSlicer parameter keys.
- `data/roadmap.json` — Open, scoped contribution tasks.

## Data integrity rules

1. Every rule in `data/rules/*.json` must include:
   - unique `id`
   - `when` condition object (matching analyzer risk flags and/or filament)
   - `overrides` dict where **every key exists in `data/orca_keys.json`**
   - `reason` (one clear plain-English sentence for beginners)
   - `source` (an `https://` URL a reader can open)
2. Every entry in `data/defects.json` must include `id`, `name`, `stage` (`layer4`, `final`, or `both`), `symptoms`, `likely_causes`, `suggested_keys` (all in `data/orca_keys.json`), and `source`.
3. Never invent OrcaSlicer keys, URLs, or benchmark measurements.
4. Keep test STLs tiny or generate them dynamically in `tests/`. Do not commit large binary assets.

## Required checks before opening a PR

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
PYTHONPATH=src python -m layer4 validate
```

Both commands must exit with code 0.

## Roadmap hygiene

- Pick **one** item from `data/roadmap.json` per PR.
- Meet every bullet in its `acceptance` list.
- Set its `"status"` to `"done"` in the same PR.
- Disclose which agent drafted the PR and confirm a human reviewed the diff.
