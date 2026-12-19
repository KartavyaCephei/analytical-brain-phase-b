"""Stand-ins with the Step 4c signature, used until `phase_b.flow.turn.run_turn` is merged.
They return a valid TurnResponse built from phase_b/contracts/response.py. No LLM, no engine."""
from __future__ import annotations

import uuid

from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse


def _response(text: str) -> TurnResponse:
    turn_id = f"turn_{uuid.uuid4().hex[:12]}"
    card = AnswerCard(sub_question_id="sq_1", question_span="", route="acknowledge", status="ok",
                      narrative=text, narrative_notice=None, how_made=None,
                      verdict_target_id=f"{turn_id}:sq_1")
    return TurnResponse(
        turn_id=turn_id, trace_id=f"trace_{uuid.uuid4().hex[:12]}", turn_summary=None,
        answers=[card],
        metrics=TurnMetrics(llm_calls=0, tool_calls=0, tokens_in=0, tokens_out=0, cost_usd=0.0,
                            warehouse_statements=0, cache_hits=0, latency_ms=0, per_step_ms={}))


def fake_run_turn(token: str, question: str, session_id: str | None) -> TurnResponse:
    return _response("Fake answer: the real question flow (Step 4c) is not connected yet.")


def fake_continue_clarify(token: str, result) -> TurnResponse:
    return _response("Fake answer after a clarify choice (Step 4c is not connected yet).")
