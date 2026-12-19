from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def append_measurement(
    log_path: str | Path,
    *,
    feature: str,
    expected_mm: float,
    actual_mm: float,
    filament: str,
    printer: str = "bambu-p1s",
    notes: str = "",
) -> dict:
    """Append a human-in-the-loop caliper measurement to a local JSONL log."""
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "printer": printer,
        "filament": filament.lower(),
        "feature": feature,
        "expected_mm": expected_mm,
        "actual_mm": actual_mm,
        "delta_mm": round(actual_mm - expected_mm, 4),
        "notes": notes,
    }
    target = Path(log_path)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
    return entry


def load_measurements(log_path: str | Path) -> list[dict]:
    """Read a JSONL calibration log into a list of entry dicts.

    Blank lines are skipped. A missing log file returns an empty list.
    """
    target = Path(log_path)
    if not target.exists():
        return []
    entries: list[dict] = []
    for lineno, line in enumerate(target.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise ValueError(f"{target}: invalid JSON on line {lineno}: {error.msg}") from error
    return entries


def _feature_kind(feature: str) -> str | None:
    """Classify a measurement feature as 'holes', 'outer_walls', or None (skipped)."""
    normalized = feature.strip().lower()
    if normalized.startswith("hole"):
        return "holes"
    if normalized.startswith("outer"):
        return "outer_walls"
    return None


def _entry_delta_mm(entry: dict) -> float | None:
    if "delta_mm" in entry:
        return float(entry["delta_mm"])
    if "expected_mm" in entry and "actual_mm" in entry:
        return round(float(entry["actual_mm"]) - float(entry["expected_mm"]), 4)
    return None


def recommend_compensation(
    log_path: str | Path,
    *,
    filament: str | None = None,
    min_samples: int = 1,
) -> dict:
    """Compute recommended OrcaSlicer XY compensation from caliper measurements.

    Sign convention: delta = actual - expected, so a negative hole delta means the
    printed hole is undersized. OrcaSlicer's positive ``xy_hole_compensation``
    enlarges holes and positive ``xy_contour_compensation`` enlarges the outer
    contour, therefore the recommended compensation is ``expected - actual``
    (i.e. the negated average delta) for both feature classes.
    """
    if min_samples < 1:
        raise ValueError("min_samples must be at least 1")

    target = Path(log_path)
    entries = load_measurements(target)
    if filament is not None:
        wanted = filament.strip().lower()
        entries = [
            entry for entry in entries
            if str(entry.get("filament", "")).strip().lower() == wanted
        ]

    deltas: dict[str, list[float]] = {"holes": [], "outer_walls": []}
    skipped = 0
    for entry in entries:
        kind = _feature_kind(str(entry.get("feature", "")))
        delta = _entry_delta_mm(entry)
        if kind is None or delta is None:
            skipped += 1
            continue
        deltas[kind].append(delta)

    averages: dict[str, float | None] = {}
    recommended: dict[str, str] = {}
    notes: list[str] = []
    key_for = {"holes": "xy_hole_compensation", "outer_walls": "xy_contour_compensation"}

    if not target.exists():
        notes.append(f"log file not found: {target}")
    if filament is not None and not entries:
        notes.append(f"no measurements found for filament '{filament.strip().lower()}'")

    for kind, key in key_for.items():
        samples = deltas[kind]
        if not samples:
            averages[kind] = None
            notes.append(f"no {kind} measurements in log; skipping {key}")
            continue
        average = round(sum(samples) / len(samples), 4)
        averages[kind] = average
        if len(samples) < min_samples:
            notes.append(
                f"only {len(samples)} {kind} measurement(s), need {min_samples}; skipping {key}"
            )
            continue
        compensation = round(-average, 4)
        recommended[key] = str(compensation)
        direction = "enlarge" if compensation > 0 else "shrink" if compensation < 0 else "no change"
        notes.append(
            f"{kind} averaged {average:+.4f} mm over {len(samples)} sample(s); "
            f"recommended {key} {compensation:+.4f} to {direction} printed features"
        )

    if skipped:
        notes.append(f"skipped {skipped} entr(ies) with unrecognized feature or missing values")

    return {
        "log": str(target),
        "filament": filament.strip().lower() if filament else None,
        "samples": {kind: len(values) for kind, values in deltas.items()} | {"skipped": skipped},
        "average_delta_mm": averages,
        "recommended_overrides": recommended,
        "notes": notes,
    }
