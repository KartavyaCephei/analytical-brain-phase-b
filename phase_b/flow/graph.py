"""Step 4c: the LangGraph fan-out graph (spec 7.3, 7.4).

START -> one Send per planned sub-question -> node "card" (awaits card_fn(sq, index)) -> node "answer"
(keyed fan-in) -> END.

Invariants:
- No pause/resume primitive anywhere: a clarify card is a normal card with status "clarify" (spec 7.3 rule 1).
- Fan-in is keyed by sub_question_id and sorted by planned index. A key written twice with a different value
  is refused; the same value again is a no-op (a retry gives no duplicates). No list-append reducer.
- Isolation: an exception in one card becomes an "error" card for that sub_question_id only (spec 7.4).
- Cards run concurrently on one event loop, up to LIMITS.max_sub_questions. Warehouse statements are bounded
  by the Gateway semaphore, not here.
- No tracing leaves the process: LangSmith tracing is switched off around the graph run, whatever the
  environment says (LANGSMITH_TRACING / LANGCHAIN_TRACING_V2), because card state holds data and SQL. The trace
  of a turn is the TraceSink (B15), inside the process.
"""
from __future__ import annotations

import logging
from typing import Annotated, Awaitable, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from langsmith.run_helpers import tracing_context

from phase_b.config import LIMITS
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun

log = logging.getLogger(__name__)

CardFn = Callable[[PlannedSubQuestion, int], Awaitable[tuple[AnswerCard, list[QueryRun]]]]


def keyed_merge(left: dict | None, right: dict | None) -> dict:
    """Reducer: merge dicts by key. Same key + same value = no-op; same key + different value = ValueError."""
    merged = dict(left or {})
    for key, value in (right or {}).items():
        if key in merged and merged[key] != value:
            raise ValueError(f"fan-in conflict: key {key!r} written twice with different values")
        merged[key] = value
    return merged


class GraphState(TypedDict, total=False):
    sub_questions: list[PlannedSubQuestion]
    cards: Annotated[dict[str, tuple[int, AnswerCard]], keyed_merge]
    runs: Annotated[dict[str, list[QueryRun]], keyed_merge]
    ordered: list[tuple[AnswerCard, list[QueryRun]]]


class CardTask(TypedDict):
    sq: PlannedSubQuestion
    index: int


def _error_card(sq: PlannedSubQuestion) -> AnswerCard:
    return AnswerCard(sub_question_id=sq.sub_question_id, question_span=sq.question_span, route=sq.route,
                      status="error", narrative=None, narrative_notice=None, how_made=None,
                      verdict_target_id=sq.sub_question_id)


def _fan_out(state: GraphState) -> list[Send]:
    return [Send("card", CardTask(sq=sq, index=i)) for i, sq in enumerate(state["sub_questions"])]


def build_graph(card_fn: CardFn):
    """Compile the fan-out / keyed fan-in graph around card_fn."""

    async def card(task: CardTask) -> dict:
        sq, index = task["sq"], task["index"]
        sid = sq.sub_question_id
        try:
            answer, runs = await card_fn(sq, index)
        except Exception as exc:  # isolation (spec 7.4): one card's failure never aborts a sibling
            # Type only: exception text may carry SQL or connection details.
            log.warning("card %s failed: %s", sid, type(exc).__name__)
            answer, runs = _error_card(sq), []
        else:
            if not isinstance(answer, AnswerCard) or answer.sub_question_id != sid:
                log.warning("card %s returned a card for another sub_question_id", sid)
                answer, runs = _error_card(sq), []
        return {"cards": {sid: (index, answer)}, "runs": {sid: list(runs)}}

    def answer(state: GraphState) -> dict:
        planned = [sq.sub_question_id for sq in state["sub_questions"]]
        cards, runs = state.get("cards", {}), state.get("runs", {})
        if set(cards) != set(planned) or set(runs) != set(planned):
            raise RuntimeError("fan-in incomplete: card results do not match the planned sub-questions")
        order = sorted(planned, key=lambda sid: cards[sid][0])
        return {"ordered": [(cards[sid][1], runs[sid]) for sid in order]}

    builder = StateGraph(GraphState)
    builder.add_node("card", card)
    builder.add_node("answer", answer)
    builder.add_conditional_edges(START, _fan_out, ["card"])
    builder.add_edge("card", "answer")
    builder.add_edge("answer", END)
    return builder.compile()


async def run_cards(card_fn: CardFn, sub_questions: list[PlannedSubQuestion]
                    ) -> list[tuple[AnswerCard, list[QueryRun]]]:
    """Run all cards concurrently; return one (card, runs) per sub-question in planned order."""
    if not 1 <= len(sub_questions) <= LIMITS.max_sub_questions:
        raise ValueError("sub_questions must have 1..max_sub_questions items")
    ids = [sq.sub_question_id for sq in sub_questions]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate sub_question_id in the plan")
    compiled = build_graph(card_fn)
    with tracing_context(enabled=False):         # S7: never send a run tree, whatever the environment says
        final = await compiled.ainvoke({"sub_questions": list(sub_questions)},
                                       config={"max_concurrency": LIMITS.max_sub_questions})
    return final["ordered"]
