"""Per-question run record: one JSON line per turn (spec 13). Local logs only; never rows or SQL."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from phase_b.contracts.response import TurnResponse


def write_run_record(path, *, question_id: str, question: str, llm_adapter: str, llm_model: str,
                     response: TurnResponse, tenant_id: str) -> None:
    rec = {
        "question_id": question_id, "question": question, "turn_id": response.turn_id,
        "tenant_id": tenant_id, "llm_adapter": llm_adapter, "llm_model": llm_model,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "metrics": response.metrics.model_dump(mode="json"),
        "cards": [{"sub_question_id": a.sub_question_id, "route": a.route, "status": a.status,
                   "partial": a.partial, "not_covered_reason": a.not_covered_reason,
                   "narrative_notice": a.narrative_notice, "verdict_target_id": a.verdict_target_id}
                  for a in response.answers],
        "overflow_clauses": list(response.overflow_clauses),
    }
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
