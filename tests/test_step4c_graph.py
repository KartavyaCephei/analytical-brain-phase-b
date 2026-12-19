"""Step 4c: LangGraph fan-out / keyed fan-in (spec 7.3, 7.4). Pure: fake card_fn, no database."""
from __future__ import annotations

import asyncio
import inspect
import re
import time

import pytest

from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.contracts.response import AnswerCard
from phase_b.flow import graph


def _sq(sid: str) -> PlannedSubQuestion:
    return PlannedSubQuestion(sub_question_id=sid, question_span=f"span {sid}", route="acknowledge",
                              query_plans=[])


def _card(sq: PlannedSubQuestion, status: str = "ok") -> AnswerCard:
    return AnswerCard(sub_question_id=sq.sub_question_id, question_span=sq.question_span, route=sq.route,
                      status=status, narrative=f"n {sq.sub_question_id}", narrative_notice=None,
                      how_made=None, verdict_target_id=sq.sub_question_id)


def _run(coro):
    return asyncio.run(coro)


def test_one_card_works():
    sq = _sq("q1")

    async def card_fn(s, i):
        return _card(s), []

    out = _run(graph.run_cards(card_fn, [sq]))
    assert len(out) == 1
    card, runs = out[0]
    assert card.sub_question_id == "q1" and card.status == "ok" and runs == []


def test_planned_order_kept_when_second_finishes_first():
    sqs = [_sq("a"), _sq("b"), _sq("c")]
    delays = {"a": 0.3, "b": 0.0, "c": 0.15}
    finished: list[str] = []

    async def card_fn(s, i):
        await asyncio.sleep(delays[s.sub_question_id])
        finished.append(s.sub_question_id)
        return _card(s), []

    out = _run(graph.run_cards(card_fn, sqs))
    assert finished[0] == "b"  # the second card really finished first
    assert [c.sub_question_id for c, _ in out] == ["a", "b", "c"]
    for c, _ in out:  # results never mix between cards
        assert c.narrative == f"n {c.sub_question_id}"


def test_index_passed_is_planned_index():
    sqs = [_sq("x"), _sq("y"), _sq("z")]
    seen: dict[str, int] = {}

    async def card_fn(s, i):
        seen[s.sub_question_id] = i
        return _card(s), []

    _run(graph.run_cards(card_fn, sqs))
    assert seen == {"x": 0, "y": 1, "z": 2}


def test_keyed_merge_idempotent_for_same_value():
    c = _card(_sq("a"))
    left = {"a": (0, c)}
    assert graph.keyed_merge(left, {"a": (0, c)}) == {"a": (0, c)}
    merged = graph.keyed_merge(left, {"b": (1, _card(_sq("b")))})
    assert set(merged) == {"a", "b"}
    assert left == {"a": (0, c)}  # input not mutated


def test_keyed_merge_refuses_conflicting_duplicate():
    a = _sq("a")
    with pytest.raises(ValueError):
        graph.keyed_merge({"a": (0, _card(a))}, {"a": (0, _card(a, status="empty"))})


def test_raising_card_gives_error_card_and_siblings_ok():
    sqs = [_sq("a"), _sq("b"), _sq("c")]

    async def card_fn(s, i):
        if s.sub_question_id == "b":
            raise RuntimeError("boom")
        await asyncio.sleep(0.05)
        return _card(s), []

    out = _run(graph.run_cards(card_fn, sqs))
    assert [c.sub_question_id for c, _ in out] == ["a", "b", "c"]
    err, err_runs = out[1]
    assert err.status == "error" and err_runs == []
    assert err.route == "acknowledge" and err.verdict_target_id == "b"
    assert err.how_made is None and err.narrative is None
    assert err.question_span == "span b"
    assert out[0][0].status == "ok" and out[2][0].status == "ok"


def test_three_cards_run_concurrently():
    sqs = [_sq("a"), _sq("b"), _sq("c")]
    windows: dict[str, tuple[float, float]] = {}

    async def card_fn(s, i):
        start = time.perf_counter()
        await asyncio.sleep(0.2)
        windows[s.sub_question_id] = (start, time.perf_counter())
        return _card(s), []

    _run(graph.run_cards(card_fn, sqs))
    latest_start = max(w[0] for w in windows.values())
    earliest_end = min(w[1] for w in windows.values())
    assert latest_start < earliest_end  # all three windows overlap


def test_duplicate_sub_question_ids_refused():
    async def card_fn(s, i):
        return _card(s), []

    with pytest.raises(ValueError):
        _run(graph.run_cards(card_fn, [_sq("a"), _sq("a")]))


def test_no_interrupt_and_no_operator_add_in_source():
    src = inspect.getsource(graph)
    code = "\n".join(line.split("#", 1)[0] for line in src.splitlines())
    assert not re.search(r"\binterrupt\b", code)
    assert "operator.add" not in code
    assert "Send" in code  # fan-out uses Send


def test_build_graph_returns_compiled_graph():
    async def card_fn(s, i):
        return _card(s), []

    g = graph.build_graph(card_fn)
    assert hasattr(g, "ainvoke")


def test_s7_no_trace_is_sent_when_the_tracing_env_vars_are_on(monkeypatch):
    """S7: with LANGSMITH_TRACING / LANGCHAIN_TRACING_V2 = true in the environment, running the graph creates no
    LangSmith tracer, no run tree and no client call: question data never leaves the process through tracing."""
    from langchain_core.tracers import langchain as lc_tracer
    from langsmith import client as ls_client
    from langsmith import run_trees

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "placeholder-not-a-key")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")      # nothing listens: no real send possible
    seen: list[str] = []
    real_init = lc_tracer.LangChainTracer.__init__

    def tracer_init(self, *a, **kw):
        seen.append("LangChainTracer")
        real_init(self, *a, **kw)

    monkeypatch.setattr(lc_tracer.LangChainTracer, "__init__", tracer_init)
    for name in ("create_run", "update_run", "batch_ingest_runs", "multipart_ingest"):
        if hasattr(ls_client.Client, name):
            monkeypatch.setattr(ls_client.Client, name,
                                lambda self, *a, _n=name, **kw: seen.append(f"Client.{_n}"))
    real_rt_init = run_trees.RunTree.__init__

    def rt_init(self, *a, **kw):
        seen.append("RunTree")
        real_rt_init(self, *a, **kw)

    monkeypatch.setattr(run_trees.RunTree, "__init__", rt_init)

    async def card_fn(s, i):
        return _card(s), []

    out = _run(graph.run_cards(card_fn, [_sq("a"), _sq("b")]))
    assert [c.sub_question_id for c, _ in out] == ["a", "b"]
    assert seen == []
