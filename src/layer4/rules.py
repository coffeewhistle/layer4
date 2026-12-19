from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from layer4.paths import data_dir


@dataclass(frozen=True)
class MatchedRule:
    id: str
    overrides: dict[str, str]
    reason: str
    source: str


def load_rules(rules_path: Path | None = None) -> list[dict]:
    folder = rules_path or (data_dir() / "rules")
    rules: list[dict] = []
    for path in sorted(folder.glob("*.json")):
        rules.extend(json.loads(path.read_text(encoding="utf-8")))
    return rules


def evaluate_rules(flags: list[str], filament: str, rules: list[dict] | None = None) -> tuple[dict[str, str], list[MatchedRule]]:
    """Evaluate declarative tuning rules for the given flags and filament."""
    flag_set = set(flags)
    fil = filament.strip().lower()
    all_rules = rules if rules is not None else load_rules()

    merged_overrides: dict[str, str] = {}
    matched: list[MatchedRule] = []

    for rule in all_rules:
        when = rule.get("when", {})
        req_flags = set(when.get("flags", []))
        if req_flags and not req_flags.issubset(flag_set):
            continue

        req_filaments = [f.lower() for f in when.get("filaments", [])]
        if req_filaments and fil not in req_filaments:
            continue

        overrides = {str(k): str(v) for k, v in rule.get("overrides", {}).items()}
        merged_overrides.update(overrides)
        matched.append(
            MatchedRule(
                id=rule["id"],
                overrides=overrides,
                reason=rule["reason"],
                source=rule["source"],
            )
        )

    return merged_overrides, matched
