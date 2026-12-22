"""v1: B4 lookup units (owner decision, Q8) and pack measure definitions in the user prompt.
Synthetic names only; RecordedLLM and a spy, no network."""
from __future__ import annotations

import json

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.pack import ContextPack, PackMember
from phase_b.contracts.plan import PlanOutput
from phase_b.flow import b4_plan
from phase_b.llm.fake_adapter import RecordedLLM
from tests.test_step4a_b4_plan import (_SpyLLM, _calls, _dummy_ctx, _dummy_tools, _plan, _script,
                                       _sq)


def _ir(view: str, measure: str = "measure_a") -> dict:
    return {"view": view, "measures": [measure]}


def _data_sq(i: int, views: list[str]) -> dict:
    n = len(views)
    return _sq(i, route="data", not_covered_reason=None, query_plans=[_ir(v) for v in views],
               purposes=["comparison"] * n)


def _out(*sqs: dict) -> dict:
    return {"sub_questions": list(sqs)}


CROSS = _out(_data_sq(1, ["view_a", "view_b"]))      # 1 sub-question, 2 plans, 2 views = 2 units
SAME = _out(_data_sq(1, ["view_a", "view_a"]))       # 1 sub-question, 2 plans, 1 view  = 1 unit


def test_units_count_distinct_views_per_sub_question():
    plan = PlanOutput.model_validate
    assert b4_plan.lookup_units(plan(CROSS)) == 2
    assert b4_plan.lookup_units(plan(SAME)) == 1
    assert b4_plan.lookup_units(plan(_out(_sq(1)))) == 1                       # no plans: 1
    assert b4_plan.lookup_units(plan(_out(_data_sq(1, ["view_a", "view_b"]), _sq(2)))) == 3


def test_cross_view_one_sub_question_allows_four_calls():
    r = _plan(RecordedLLM(_script(_calls(4), CROSS)))
    assert r.status == "ok" and len(r.llm.tool_calls) == 4


def test_cross_view_one_sub_question_refuses_five_calls():
    r = _plan(RecordedLLM(_script(_calls(5), CROSS)))
    assert r.status == "error" and r.error_code == "tool_budget_exceeded"
    assert "limit 4" in r.detail and r.plan is None


def test_same_view_compare_is_one_unit_and_refuses_four_calls():
    assert _plan(RecordedLLM(_script(_calls(3), SAME))).status == "ok"
    r = _plan(RecordedLLM(_script(_calls(4), SAME)))
    assert r.status == "error" and r.error_code == "tool_budget_exceeded"
    assert "limit 3" in r.detail


def test_cap_at_max_still_holds():
    three_views = _out(_data_sq(1, ["view_a", "view_b", "view_c"]))            # 3 units: allow 5
    assert _plan(RecordedLLM(_script(_calls(5), three_views))).status == "ok"
    four_units = _out(_data_sq(1, ["view_a", "view_b", "view_c"]), _data_sq(2, ["view_a"]))
    assert b4_plan.lookup_limit(4) == LIMITS.lookup_max
    r = _plan(RecordedLLM(_script(_calls(6), four_units)))                     # refused in the call
    assert r.status == "error" and r.error_code == "tool_budget_exceeded"


def test_system_prompt_states_the_per_view_rule():
    text = b4_plan._system_prompt(_dummy_ctx()).lower()
    assert "distinct view" in text
    assert str(LIMITS.lookup_base) in text and str(LIMITS.lookup_max) in text


def test_user_prompt_has_measure_definitions_and_no_expression_text():
    pack = ContextPack(members=[
        PackMember(member_id="events_a.measure_a", kind="measure", view="view_a"),
        PackMember(member_id="events_a.region_code", kind="dimension", view="view_a")])
    spy = _SpyLLM(_out(_sq(1)))
    import asyncio
    asyncio.run(b4_plan.plan("q", pack, _dummy_ctx(), spy, _dummy_tools()))
    up = spy.kwargs["user_prompt"]
    assert '"definitions"' in up and "events_a.measure_a" in up
    body = json.loads(up.split("<context_data>")[1].split("</context_data>")[0])
    defs = body["definitions"]
    assert set(defs) == {"events_a.measure_a"}                       # measures only, no dimension
    assert set(defs["events_a.measure_a"]) == {"name", "description", "unit", "additivity", "dimensions"}
    assert "expression" not in up and "sql" not in up.lower()


def test_definitions_are_left_out_before_members_when_the_context_is_full():       # ASK-6: a limit in tokens
    import dataclasses
    from phase_b.config import LIMITS as L
    members = [PackMember(member_id="events_a.measure_a", kind="measure", view="view_a")]
    ctx = _dummy_ctx()
    full = b4_plan._user_prompt("q", ContextPack(members=members), ctx)
    size = len(full.split("<context_data>")[1].split("</context_data>")[0])
    small = dataclasses.replace(L, context_max_tokens=(size - 1) // L.chars_per_token)      # a little too small for all
    orig = b4_plan.LIMITS
    b4_plan.LIMITS = small
    try:
        up = b4_plan._user_prompt("q", ContextPack(members=members), ctx)
    finally:
        b4_plan.LIMITS = orig
    assert "events_a.measure_a" in up                                # still in the pack members
    body = json.loads(up.split("<context_data>")[1].split("</context_data>")[0])
    assert body.get("definitions", {}) == {}
