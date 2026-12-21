"""Flow checks for the real-LLM end-to-end run (v1 lane). They look at the flow only: statuses, narrative or
notice, how_made, recorded metrics, and that no raw rows reach S4 or the traces. They never judge a number:
the owner judges the answers.

Records are written with phase_b.run_log (the format of scripts/run_report.py), under logs/ (git-ignored).
Report: uv run python scripts/run_report.py --records logs/e2e/<run>.jsonl --out logs/e2e/<run>_report"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phase_b import run_log  # noqa: E402
from phase_b.contracts.response import TurnResponse  # noqa: E402

DATA_STATUSES = ("ok", "partial", "empty")
MIN_VALUE_LEN = 6            # shorter values (a "5", a "north") collide with ordinary text; they are not tested


def check_turn(resp: TurnResponse) -> list[str]:
    """Problems of one turn (empty list = the flow is fine)."""
    out: list[str] = []
    m = resp.metrics
    for c in resp.answers:
        who = f"{c.sub_question_id}({c.route}/{c.status})"
        if c.status == "error":
            out.append(f"{who}: status is error")
        if c.status in ("ok", "partial") and not (c.narrative or c.narrative_notice):
            out.append(f"{who}: an ok card has no narrative and no notice")
        if c.route == "data" and c.status in DATA_STATUSES and c.how_made is None:
            out.append(f"{who}: how_made is empty")
    ran = any(c.route == "data" and c.status in ("ok", "partial") for c in resp.answers)
    if ran and m.warehouse_statements < 1:
        out.append("statements: no warehouse statement recorded for an answered data card")
    if m.llm_calls > 0:
        if m.tokens_in + m.tokens_out <= 0:
            out.append("tokens: not recorded although the LLM was called")
        if m.cost_usd <= 0:
            out.append("cost: not recorded although the LLM was called")
    if not m.per_step_ms or any(not isinstance(v, int) or v < 0 for v in m.per_step_ms.values()):
        out.append("per_step_ms: no per-step times recorded")
    if m.latency_ms <= 0:
        out.append("latency_ms: not recorded")
    return out


def _values(resp: TurnResponse) -> set[str]:
    specs = [s for c in resp.answers for s in (*c.kpi_cards, *c.charts, *c.tables, *c.overflow_tables)]
    vals = {str(v) for s in specs if s.data for r in s.data.rows for v in r if v is not None}
    return {v for v in vals if len(v) >= MIN_VALUE_LEN}


def check_no_rows(resp: TurnResponse, blobs: list[str]) -> list[str]:
    """Problems in stored text (S4 payloads, trace payloads, logs): a rows key or a value of the live reply."""
    vals, out = _values(resp), []
    for i, blob in enumerate(blobs):
        if '"rows"' in blob:
            out.append(f"blob {i}: holds a rows key")
        out += [f"blob {i}: holds a row value of the reply" for v in vals if v in blob][:1]
    return out


def write_record(path, *, question_id: str, question: str, resp: TurnResponse, tenant_id: str,
                 llm_adapter: str, llm_model: str) -> None:
    run_log.write_run_record(path, question_id=question_id, question=question, llm_adapter=llm_adapter,
                             llm_model=llm_model, response=resp, tenant_id=tenant_id)
