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
