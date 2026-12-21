"""The seam between the live e2e tests and the thing they run against. Default: the two synthetic warehouses and
synthetic questions. For the final run the owner supplies, outside the repo (tenants/, git-ignored):
  PHASE_B_E2E_QUESTIONS_FILE  JSON {item: question}; items missing from it keep the synthetic default
  PHASE_B_E2E_TARGET          "module:function"; the function(pb_db, keys) returns {"main": world, "second": world|None}
                              with the attributes the 4c worlds have (name, tenant, role, eng); the v1.0-rc branch
                              supplies it. Without it the synthetic worlds are used.
  PHASE_B_E2E_OUT_DIR         where records and tables go (default logs/e2e)
  PHASE_B_E2E_ROLE            "admin" (default): the all-rows role of the world. Limited users are v1.1."""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_QUESTIONS = {
    "total": "What is the total of measure_a?",
    "breakdown": "Show measure_a by region_code.",
    "top_n": "Which 3 region_code values have the highest measure_a?",
    "period": "Compare measure_a in 2025 with 2024.",
    "cross_view": "Compare measure_d and measure_g by entity_key.",
    "ambiguous": "Show me the total.",
    "follow_up": "And by region_code?",
}


def questions() -> dict[str, str]:
    q = dict(DEFAULT_QUESTIONS)
    f = os.environ.get("PHASE_B_E2E_QUESTIONS_FILE")
    if f:
        q.update(json.loads(Path(f).read_text(encoding="utf-8")))
    return q


def out_dir() -> Path:
    d = os.environ.get("PHASE_B_E2E_OUT_DIR")
    return Path(d) if d else ROOT / "logs" / "e2e"


def external_worlds(pb_db, keys):
    """None when no external target is set (the caller then builds the synthetic worlds)."""
    spec = os.environ.get("PHASE_B_E2E_TARGET")
    if not spec:
        return None
    mod, _, fn = spec.partition(":")
    return getattr(importlib.import_module(mod), fn)(pb_db, keys)
