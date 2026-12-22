"""v1.1 Task 6 (spec PLN-2..4): one retry for any invalid plan. RecordedLLM; no database, no warehouse."""
from __future__ import annotations

import inspect
import re

import pytest

from phase_b.flow import b4_plan, b7_validate, turn
from phase_b.llm.base import LLMError
from phase_b.llm.fake_adapter import RecordedLLM
from tests.fixtures import helpers as h
from tests.test_step4a_b4_plan import _calls, _dummy_ctx, _plan, _script

M, M2, DIM = "events_a.measure_a", "events_a.measure_b", "segments_a.tier"
IR = {"view": "view_a", "measures": [M]}


def _sq(route="data", plans=1, **kw) -> dict:
    return {"sub_question_id": "sq_1", "question_span": "span_1", "route": route, "query_plans": [IR] * plans, **kw}


def _out(sq: dict) -> dict:
    return {"sub_questions": [sq]}


GOOD = _out(_sq())


def _named(sides, baseline=None, route="data", plans=2, names=("a", "b", "c")) -> dict:
    return _out(_sq(route, plans, plan_names=list(names[:plans]),
                    combine_request={"sides": sides, "baseline": baseline}))


def _indexed(sides, shared=()) -> dict:
    return _out(_sq(plans=2, combine={"side_indices": sides, "baseline_side_index": sides[0],
                                      "shared_dimensions": list(shared)}))


BAD = {
    "invalid_output": {"sub_questions": []},
    "combine_not_on_data": _named(["a", "b"], route="why"),
    "plan_names_invalid": _named(["a", "b"], names=("a",)),
    "unknown_plan_name": _named(["a", "z"]),
    "plan_name_used_twice": _named(["a", "a"]),
    "side_count_invalid": _named(["a"]),
    "baseline_not_a_side": _named(["a", "b"], baseline="c", plans=3),
    "side_index_out_of_range": _indexed([0, 5]),
    "side_indices_not_unique": _indexed([0, 0]),
    "shared_dimensions_mismatch": _indexed([0, 1], shared=["placeholder"]),
    "distinct_values_wrong_route": _out(_sq(distinct_values={"view": "view_a", "dimension": DIM})),
    "distinct_values_not_a_dimension": _out(_sq("distinct_values", 0,
                                                distinct_values={"view": "view_a", "dimension": M})),
    "explain_members_wrong_route": _out(_sq(explain_members=[M])),
    "explain_members_missing": _out(_sq("explain", 0)),
    "clarify_options_wrong_route": _out(_sq(clarify_options=[{"label": "o", "ir_patch": {}}])),
    "clarify_patch_invalid": _out(_sq("clarify", 0, clarify_question="q", clarify_options=[
        {"label": "o", "ir_patch": {"view": "view_a", "measures": []}}])),
    "not_covered_reason_wrong_route": _out(_sq(not_covered_reason="detail_list_v1_1")),
    "filter_on_measure": _out(_sq(plans=0, query_plans=[
        {**IR, "filters": [{"member": M2, "op": "gt", "values": [1]}]}])),
}


class SequenceLLM:
    """Answer i from scripts[i] (the last one repeats); keeps every user prompt and budget."""

    def __init__(self, *scripts):
        self.scripts, self.prompts, self.budgets = list(scripts), [], []

    async def run(self, **kw):
        script = self.scripts[min(len(self.prompts), len(self.scripts) - 1)]
        self.prompts.append(kw["user_prompt"])
        self.budgets.append(kw["budget"])
        if isinstance(script, LLMError):
            raise script
        return await RecordedLLM(script).run(**kw)


def _seq(*outputs) -> SequenceLLM:
    return SequenceLLM(*[_script([], o) for o in outputs])


def test_every_contract_code_of_the_validator_has_a_sentence_and_a_case_here():
    codes = set(re.findall(r'_error\("(\w+)"\)', inspect.getsource(b7_validate)))
    assert codes and codes <= set(b7_validate.CONTRACT_HELP)
    assert set(BAD) == set(b7_validate.CONTRACT_HELP)


def test_every_code_is_retried_once_with_its_fixed_sentence_and_no_member():
    for code, sentence in b7_validate.CONTRACT_HELP.items():
        llm = _seq(BAD[code], GOOD)
        result = _plan(llm)
        assert result.status == "ok" and len(llm.prompts) == 2 and result.llm.llm_calls == 2, code
        added = llm.prompts[1].removeprefix(llm.prompts[0])
        assert code in added and sentence in added, code
        assert not any(x in added for x in (M, M2, DIM, "view_a", "placeholder")), code
        assert llm.budgets[0] is llm.budgets[1], code


@pytest.mark.parametrize("code", ["invalid_output", "unknown_plan_name"])
def test_a_second_invalid_answer_is_an_error_without_a_third_call(code):
    llm = _seq(BAD[code])
    result = _plan(llm)
    assert (result.status, result.error_code, result.plan) == ("error", code, None)
    assert len(llm.prompts) == 2


@pytest.mark.parametrize("ir", [
    {"view": "view_a", "measures": ["events_a.no_such_member"]},       # unknown member
    {"view": "no_such_view", "measures": [M]},                         # unknown view
    {**IR, "dimensions": ["sites_a.site_name"]},                       # PII hide
    {**IR, "filters": [{"member": "events_a.no_such_member", "op": "eq", "values": ["x"]}]},
])
def test_a_plan_the_user_may_not_see_is_never_retried(ir):
    llm = _seq(_out(_sq(query_plans=[ir], explain_members=[M])), GOOD)     # also breaks a contract rule
    result = _plan(llm)
    assert result.status == "ok" and len(llm.prompts) == 1          # B7 refuses and audits it


@pytest.mark.parametrize("plan", [
    lambda m: {**_sq(explain_members=[M]), "query_plans": [{"view": "view_a", "measures": [m]}]},
    lambda m: _sq(plans=0, query_plans=[{**IR, "filters": [{"member": m, "op": "gt", "values": [1]}]}]),
    lambda m: _sq("distinct_values", 0, distinct_values={"view": "view_a", "dimension": m}),
])
def test_a_member_hidden_by_a_role_looks_like_an_unknown_one(plan):
    ctx = _dummy_ctx()
    h.tenant(ctx.manifest)["roles"].append({"name": "role_blocked", "access_scope": "all_rows",
                                            "column_blocks": [M2]})
    ctx.user.roles.append("role_blocked")
    seen = []
    for member in (M2, "events_a.no_such_member"):
        llm = _seq(_out(plan(member)), GOOD)
        result = _plan(llm, ctx=ctx)
        seen.append((result.status, result.error_code, len(llm.prompts)))
    assert seen == [("ok", None, 1)] * 2


def test_the_retry_says_how_many_tool_calls_are_left():
    llm = SequenceLLM(_script(_calls(2), BAD["unknown_plan_name"]), _script([], GOOD))
    assert _plan(llm).status == "ok" and "Tool calls left: 1." in llm.prompts[1]


def test_both_calls_are_counted_also_when_the_first_answer_does_not_parse():
    use = {"input_tokens": 10, "output_tokens": 3, "cost_usd": 0.5}
    result = _plan(SequenceLLM({**_script([], BAD["invalid_output"]), **use}, {**_script([], GOOD), **use}))
    metrics = turn._metrics(result, [], 0, [], {}, 0.0)
    assert (metrics.llm_calls, metrics.tokens_in, metrics.tokens_out, metrics.cost_usd) == (2, 20, 6, 1.0)


def test_a_failed_second_call_keeps_the_use_of_the_first():
    first = {**_script([], BAD["invalid_output"]), "input_tokens": 10, "cost_usd": 0.5}
    result = _plan(SequenceLLM(first, LLMError("timeout")))
    assert result.error_code == "timeout"
    assert (result.llm.llm_calls, result.llm.input_tokens, result.llm.cost_usd) == (2, 10, 0.5)


def test_the_lookups_of_both_calls_count_against_one_limit():
    two = _calls(2)
    result = _plan(SequenceLLM(_script(two, BAD["unknown_plan_name"]), _script(two, GOOD)))
    assert result.error_code == "tool_budget_exceeded" and len(result.llm.tool_calls) == 4
    three = _calls(3)                                   # 3 + 3 is over the shared budget, inside the second call
    use = {"input_tokens": 10, "cost_usd": 0.1}
    result = _plan(SequenceLLM({**_script(three, BAD["invalid_output"]), **use}, {**_script(three, GOOD), **use}))
    assert result.error_code == "tool_budget_exceeded"
    assert (result.llm.llm_calls, result.llm.input_tokens) == (2, 20)


def test_a_follow_up_plan_passes_with_one_call_and_the_lookups_of_one_unit():
    follow = {"sub_questions": [], "follow_up": {"edits": [{"op": "set_time_grain", "grain": "month"}]}}
    result = _plan(SequenceLLM(_script(_calls(3), follow)))
    assert result.status == "ok" and result.llm.llm_calls == 1 and result.plan.follow_up is not None
