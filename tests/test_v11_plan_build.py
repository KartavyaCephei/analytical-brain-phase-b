"""v1.1 Task 7 (spec PLN-1, PLN-5): the LLM names the sides, code makes indices, shared dimensions and purposes.
The last two tests use the database (and Cube); the others are pure."""
from __future__ import annotations

import asyncio
import itertools
import json
from types import SimpleNamespace

import pytest

from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import CombineRequest, PlannedSubQuestion, PlanOutput
from phase_b.flow import b5_clarify as b5
from phase_b.flow import b7_validate, plan_build, turn
from phase_b.index import policy
from phase_b.llm.fake_adapter import RecordedLLM
from phase_b.llm.sdk_test_adapter import _cli_schema
from tests.test_step4a_b4_plan import _dummy_ctx, _plan, _script
from tests.test_step4b_b5_clarify import NOW, _ctx, _ir
from tests.test_step4c_turn_e2e import _auth_env, beta_world, bx, cards, keys, worlds  # noqa: F401

DIM = "segments_a.tier"
NAMES = ["a", "b", "c", "d"]


def _info():
    return policy.get_model(_dummy_ctx().manifest)


def _irs(n: int, **kw) -> list[IRv1]:
    measures = ["events_a.measure_a", "events_a.measure_b", "events_a.ratio_a", "event_items_a.measure_c"]
    return [IRv1(view="view_a", measures=[m], **kw) for m in measures[:n]]


def _named(n=2, req=None, **ir_kw) -> PlannedSubQuestion:
    return PlannedSubQuestion(sub_question_id="sq_1", question_span="span_1", route="data", query_plans=_irs(n, **ir_kw),
                              plan_names=NAMES[:n], combine_request=req or CombineRequest(sides=NAMES[:n]))


def test_the_schema_the_llm_gets_has_names_and_no_index_field():
    text = json.dumps(_cli_schema(PlanOutput.model_json_schema()))
    for hidden in ("side_indices", "baseline_side_index", "shared_dimensions", "purposes"):
        assert hidden not in text
    assert "plan_names" in text and "combine_request" in text


@pytest.mark.parametrize("n", [2, 3, 4])                   # all sides are in one view
def test_the_order_of_the_sides_has_no_meaning(n):
    made = [plan_build.build_combine(CombineRequest(sides=list(p), baseline="b", ops=["diff"]), NAMES[:n], _irs(n),
                                     _info()) for p in itertools.permutations(NAMES[:n])]
    assert all(c == made[0] for c in made)
    assert made[0].side_indices == list(range(n)) and made[0].baseline_side_index == 1


def test_shared_dimensions_and_indices_pass_the_validator():
    ctx, info = _dummy_ctx(), _info()
    for dims in ([], [DIM]):
        plan = plan_build.build(PlanOutput(sub_questions=[_named(dimensions=dims)]), info)
        sq = plan.sub_questions[0]
        assert b7_validate.contract_problems(plan, info) == []
        b7_validate._check_shared_dimensions(sq, b7_validate._check_cross_view(ctx, info, sq))
        assert sq.combine.shared_dimensions == dims and sq.purposes == ["cross_view_side"] * 2


@pytest.mark.parametrize("op", sorted(plan_build.BASELINE_OPS))
def test_an_op_that_needs_a_baseline_asks_and_never_guesses(op):
    result = _plan(RecordedLLM(_script([], {"sub_questions": [
        _named(req=CombineRequest(sides=["b", "a"], ops=[op])).model_dump(mode="json", exclude={"purposes", "combine"})
    ]})))
    sq = result.plan.sub_questions[0]
    assert sq.combine is None and plan_build.pending_baseline(sq)
    ask = plan_build.ask_baseline(sq)
    assert ask.route == "clarify" and [o.label for o in ask.clarify_options] == ["a", "b"]
    picked = plan_build.with_baseline(sq, "a", _info())
    assert picked.combine.baseline_side_index == 0 and picked.combine.ops == [op]


@pytest.mark.parametrize("ops", [[], ["sum"], ["abs_diff"]])
def test_no_baseline_and_no_op_that_needs_one_asks_nothing(ops):
    sq = plan_build.build(PlanOutput(sub_questions=[_named(req=CombineRequest(sides=["a", "b"], ops=ops))]),
                          _info()).sub_questions[0]
    assert sq.combine is not None and not plan_build.pending_baseline(sq)


def test_abs_diff_over_three_sides_asks_for_the_baseline():
    assert plan_build.needs_baseline(CombineRequest(sides=NAMES[:3], ops=["abs_diff"]))
    assert not plan_build.needs_baseline(CombineRequest(sides=NAMES[:2], ops=["abs_diff"]))


def test_the_card_asks_for_the_baseline_and_keeps_the_whole_comparison(monkeypatch):
    sq = plan_build.build(PlanOutput(sub_questions=[_named(req=CombineRequest(sides=["a", "b"], ops=["diff"]))]),
                          _info()).sub_questions[0]
    checked, written = [], []

    async def validate(t, card, base):
        checked.append(card)
        return SimpleNamespace(status="clarify")

    async def db(fn, *args):
        written.append(args)
        return "state_1"

    monkeypatch.setattr(turn, "_validate", validate)
    t = SimpleNamespace(ctx=None, turn_id="turn_1", now=NOW, db=db)
    card, runs = asyncio.run(turn._card_pipeline(t, sq))
    assert (card.status, card.clarify_state_id, runs) == ("clarify", "state_1", [])
    assert card.clarify_question == plan_build.Q_BASELINE
    assert len(checked[0].clarify_options) == 2 and written[0][-1] == sq


def test_a_saved_v10_plan_can_still_be_read():
    old = {"sub_questions": [{"sub_question_id": "sq_1", "question_span": "q", "route": "data",
                              "query_plans": [ir.model_dump(mode="json") for ir in _irs(2)],
                              "purposes": ["cross_view_side"] * 2,
                              "combine": {"side_indices": [0, 1], "baseline_side_index": 1, "ops": ["diff"]}}]}
    plan = PlanOutput.model_validate(old)
    assert plan_build.build(plan, _info()) == plan


def test_the_paused_comparison_is_stored_and_given_back_on_resume(fx, pb_db, app_conn):
    ctx = _ctx(fx, pb_db)
    sq = plan_build.build(PlanOutput(sub_questions=[_named(req=CombineRequest(sides=["a", "b"], ops=["diff"]))]),
                          _info()).sub_questions[0]          # as the turn stores it
    state_id = b5.write_state(app_conn, ctx, turn_id="turn_1", sub_question_id="sq_1", paused_ir=None,
                              options=[b5.ClarifyOption(label="b", ir_patch=_ir(fx).model_dump(mode="json"))],
                              now=NOW, paused_card=sq)
    res = b5.resume(app_conn, ctx, state_id, b5.ClarifyAnswer(option_index=0), now=NOW)
    assert (res.outcome, res.option_label, res.paused_card) == ("run_option", "b", sq)


def test_picking_the_baseline_runs_both_sides(bx):
    from phase_b.flow.b10_shape import derived_key
    from tests.test_step3c_crossview import ir_b, ir_c
    sq = {"sub_question_id": "sq_1", "question_span": "span_1", "route": "data",
          "query_plans": [ir_b().model_dump(mode="json"), ir_c().model_dump(mode="json")],
          "plan_names": ["first", "second"], "combine_request": {"sides": ["first", "second"], "ops": ["diff"]}}
    deps = bx.deps({"tool_calls": [], "output": {"sub_questions": [sq]}})
    paused = asyncio.run(turn.run_turn(bx.token(), "q", None, deps=deps))
    card = cards(paused)["sq_1"]
    assert card.status == "clarify" and bx.gw_calls == []
    resp = bx.resume(card.clarify_state_id, b5.ClarifyAnswer(option_label="first"))
    assert cards(resp)["sq_1"].status == "ok"
    derived = {k: v for run in bx.narrate.runs_of("sq_1") for k, v in run.derived_metrics.items()}
    total_b, total_c = (bx.rows_of("sq_1")[0][i] for i in (0, 1))
    assert derived[derived_key("diff", ir_b().measures[0])] == pytest.approx(float(total_c) - float(total_b))
