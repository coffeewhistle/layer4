from __future__ import annotations

import json
from pathlib import Path

from layer4.paths import data_dir


def validate_repo_data(base_dir: Path | None = None) -> list[str]:
    """Return a list of validation errors across data/*.json (empty means valid)."""
    root = base_dir or data_dir()
    errors: list[str] = []

    orca_keys_path = root / "orca_keys.json"
    if not orca_keys_path.exists():
        return [f"Missing {orca_keys_path}"]
    orca_keys = json.loads(orca_keys_path.read_text(encoding="utf-8"))
    for key, meta in orca_keys.items():
        if not isinstance(meta.get("source"), str) or not meta["source"].startswith("https://"):
            errors.append(f"orca_keys.json[{key}]: source must be an https:// URL")

    # Validate rules/*.json
    seen_rule_ids: set[str] = set()
    rules_dir = root / "rules"
    for rule_file in sorted(rules_dir.glob("*.json")):
        rules = json.loads(rule_file.read_text(encoding="utf-8"))
        for rule in rules:
            rid = rule.get("id", "<missing>")
            if rid in seen_rule_ids:
                errors.append(f"{rule_file.name}: duplicate rule id '{rid}'")
            seen_rule_ids.add(rid)
            if not rule.get("reason"):
                errors.append(f"{rule_file.name}[{rid}]: missing 'reason'")
            if not isinstance(rule.get("source"), str) or not rule["source"].startswith("https://"):
                errors.append(f"{rule_file.name}[{rid}]: source must be an https:// URL")
            overrides = rule.get("overrides", {})
            if not overrides:
                errors.append(f"{rule_file.name}[{rid}]: overrides must be non-empty")
            for k in overrides:
                if k not in orca_keys:
                    errors.append(f"{rule_file.name}[{rid}]: unknown OrcaSlicer key '{k}'")

    # Validate defects.json
    defects_path = root / "defects.json"
    defects = json.loads(defects_path.read_text(encoding="utf-8"))
    seen_defect_ids: set[str] = set()
    for defect in defects:
        did = defect.get("id", "<missing>")
        if did in seen_defect_ids:
            errors.append(f"defects.json: duplicate defect id '{did}'")
        seen_defect_ids.add(did)
        if defect.get("stage") not in {"layer4", "final", "both"}:
            errors.append(f"defects.json[{did}]: invalid stage '{defect.get('stage')}'")
        if not isinstance(defect.get("source"), str) or not defect["source"].startswith("https://"):
            errors.append(f"defects.json[{did}]: source must be an https:// URL")
        for k in defect.get("suggested_keys", []):
            if k not in orca_keys:
                errors.append(f"defects.json[{did}]: unknown OrcaSlicer key '{k}'")

    # Validate roadmap.json
    roadmap_path = root / "roadmap.json"
    roadmap = json.loads(roadmap_path.read_text(encoding="utf-8"))
    seen_item_ids: set[str] = set()
    for item in roadmap:
        iid = item.get("id", "<missing>")
        if iid in seen_item_ids:
            errors.append(f"roadmap.json: duplicate item id '{iid}'")
        seen_item_ids.add(iid)
        if item.get("tier") not in {1, 2, 3}:
            errors.append(f"roadmap.json[{iid}]: tier must be 1, 2, or 3")
        if item.get("status") not in {"open", "in_progress", "done"}:
            errors.append(f"roadmap.json[{iid}]: invalid status '{item.get('status')}'")
        if not item.get("acceptance"):
            errors.append(f"roadmap.json[{iid}]: missing acceptance criteria")

    return errors
