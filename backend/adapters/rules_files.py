"""Load the dated YAML rule files from RULES_DIR (cached until the files change)."""

from __future__ import annotations

import threading
from pathlib import Path

import yaml

from backend.core.rules.engine import RulesError, RuleSet, parse_ruleset

DOC_TYPES = ("food_delivery", "gst_invoice")
_lock = threading.Lock()
_cache: dict[Path, tuple[float, RuleSet]] = {}


def load_ruleset(rules_dir: Path, doc_type: str) -> RuleSet:
    path = rules_dir / f"{doc_type}.yaml"
    if not path.is_file():
        raise RulesError(f"rules file missing: {path.name}")
    mtime = path.stat().st_mtime
    with _lock:
        hit = _cache.get(path)
        if hit and hit[0] == mtime:
            return hit[1]
        ruleset = parse_ruleset(yaml.safe_load(path.read_text(encoding="utf-8")))
        if ruleset.doc_type != doc_type:
            raise RulesError(f"{path.name} declares ruleset {ruleset.doc_type!r}")
        _cache[path] = (mtime, ruleset)
        return ruleset


def load_all(rules_dir: Path) -> dict[str, RuleSet]:
    return {d: load_ruleset(rules_dir, d) for d in DOC_TYPES}
