"""v1.1: a joined answer with one total per side shows the total of EVERY side, also when the sides have the same
measure (two periods, two segments).

Pure: the real dispatch (run_crossview), shape, visuals, prompt, facts and number check over a fake engine; no database.
The last test needs the real engine. Synthetic names only; expected numbers are written by hand."""
from __future__ import annotations

import asyncio
import copy
import json
from datetime import date
from types import SimpleNamespace

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.contracts.plan import CrossFactCombine, PlannedSubQuestion
from phase_b.engine.base import EngineResult
from phase_b.flow import turn
from phase_b.flow.b12_narrate import _run_payload
from phase_b.flow.b13_check import check_card
from phase_b.flow.b6_resolve import ResolvedRange
from phase_b.flow.facts import build_facts
from phase_b.flow.naming import describe_columns
from phase_b.flow.step_shape import B10ShapeStep
from phase_b.flow.step_visuals import DefaultCardVisualsStep
from phase_b.flow.steps import Narration
from phase_b.index import policy
from tests.fixtures import helpers as h
from tests.fixtures import world4d_shape as w
from tests.test_step4c_turn_e2e import Harness, _auth_env, _run_real_steps, cards, keys, sq, worlds  # noqa: F401
from tests.test_step4d_shape_step import gctx_of

M, N, CODE, SEG = "events_a.measure_a", "events_a.measure_b", "events_a.region_code", "segments_a.seg_name"
NOW_, BEFORE = (date(2025, 1, 1), date(2025, 4, 1)), (date(2024, 1, 1), date(2024, 4, 1))
NOW_TEXT, BEFORE_TEXT = "2025-01-01 to 2025-03-31", "2024-01-01 to 2024-03-31"


class Engine:
    """One ungrouped total per call. `values`: {(measure, start, first filter value): number}."""
    dialect = "postgres"

    def __init__(self, manifest, values, units=None):
        self.manifest, self.values, self.units, self.calls = manifest, values, units, []

    def _manifest(self, ctx, user):
        return self.manifest

    async def run(self, ir, user, ctx, *, today=None, **kw):
        self.calls.append(ir)
        seg = ir.filters[0].values[0] if ir.filters else None
        row = tuple(self.values.get((m, ir.time.start, seg)) for m in ir.measures)
        if row == (None,) * len(row) and len(self.calls) > 2:
            return EngineResult([], [], "empty")
        return EngineResult([row], list(ir.measures), "ok", sql="SELECT 1", guard_units=self.units or {})


def side(period, *measures, seg=None, **kw):
    filters = [Filter(member=CODE, op="eq", values=[seg])] if seg else []
    return IRv1(view="view_a", measures=list(measures) or [M], filters=filters,
                time=TimeRange(kind="absolute", start=period[0], end=period[1]), **kw)


def answer(irs, values, *, ops=(), mutate=(), units=None, indices=None, baseline=None, source="ir"):
    """The card, the shaped cross run, the model and the engine, through turn._run_plans."""
    ctx = w.ctx("alpha", None, *mutate)
    engine = Engine(ctx.manifest, values, units)
    seen = {}

    async def narrate(c, card, runs, shaped):
        seen.update(shaped)
        return Narration(text="x")

    async def span(*a, **kw):
        assert a[0] not in ("run_error", "visuals_error"), kw

    def no_store():
        raise AssertionError("no database")

    deps = SimpleNamespace(engine=engine, shape=B10ShapeStep(engine, no_store), card_visuals=DefaultCardVisualsStep(),
                           narrate=SimpleNamespace(narrate=narrate),
                           number_check=SimpleNamespace(check=lambda *a: True))
    t = SimpleNamespace(deps=deps, ctx=ctx, gctx=gctx_of(ctx), side_labels={}, shaped={}, narrations=[], span=span)
    indices = indices or list(range(len(irs)))
    combine = CrossFactCombine(side_indices=indices, ops=list(ops),
                               baseline_side_index=indices[1] if baseline is None else baseline)
    plan = PlannedSubQuestion(sub_question_id="sq_1", question_span="q", route="data", query_plans=irs,
                              purposes=["cross_view_side"] * len(irs), combine=combine)
    card, runs = asyncio.run(turn._run_plans(t, plan, irs, [
        w.resolved_of(i, time=ResolvedRange(i.time.start, i.time.end, source)) for i in irs]))
    return SimpleNamespace(card=card, runs=runs, sr=seen.get(f"sq_1_r{indices[0]}"), engine=engine,
                           info=policy.get_model(ctx.manifest))


TWO = {(M, NOW_[0], None): 120.0, (M, BEFORE[0], None): 80.0}


def kpis(out):
    return [(k.title, k.subtitle, k.data.rows[0][0]) for k in out.card.kpi_cards]


def payload_row(out):
    row, = _run_payload(out.sr, LIMITS)["rows"]
    return row


def passes(out, text):
    return check_card(text, [out.sr], locale=out.info.tenant.locale).ok


def test_the_same_measure_over_two_periods_shows_both_numbers():
    out = answer([side(NOW_), side(BEFORE)], TWO)
    assert out.card.status == "ok" and len(out.engine.calls) == 2           # no extra statement
    assert out.sr.rows == [{f"a:{M}": 120.0, f"b:{M}": 80.0}]
    assert [(NOW_TEXT in t, BEFORE_TEXT in t, s, v) for t, s, v in kpis(out)] == [
        (True, False, NOW_TEXT, 120.0), (False, True, BEFORE_TEXT, 80.0)]


def test_the_writer_gets_each_number_with_its_period():
    row = payload_row(answer([side(NOW_), side(BEFORE)], TWO))
    assert len(row) == 2
    assert {v: (NOW_TEXT in k, BEFORE_TEXT in k) for k, v in row.items()} == {120.0: (True, False), 80.0: (False, True)}


def test_the_number_check_knows_both_numbers_and_both_years():
    out = answer([side(NOW_), side(BEFORE)], TWO, ops=["diff"])
    assert passes(out, "120 in 2025 against 80 in 2024.")
    assert not passes(out, "121 in 2025 against 80 in 2024.")


def test_the_ops_keep_their_cards_and_the_subtitle_says_the_direction():
    out = answer([side(NOW_), side(BEFORE)], TWO, ops=["diff", "pct_diff"])
    assert [v for *_, v in kpis(out)] == [120.0, 80.0, 40.0, 0.5]
    assert kpis(out)[2][1] == f"{NOW_TEXT} | compared with {BEFORE_TEXT}"


def test_the_baseline_may_be_the_first_side():
    out = answer([side(BEFORE), side(NOW_)], TWO, ops=["diff"], baseline=0)
    assert out.sr.rows == [{f"a:{M}": 80.0, f"b:{M}": 120.0}]
    assert [(s, v) for _, s, v in kpis(out)] == [
        (BEFORE_TEXT, 80.0), (NOW_TEXT, 120.0), (f"{NOW_TEXT} | compared with {BEFORE_TEXT}", 40.0)]
    assert [c.key for c in out.sr.columns if c.baseline] == [f"a:{M}"]
    diff, = [f for f in build_facts(out.info, [out.sr], limit=50) if f.kind == "diff"]
    now, _, before = diff.measure.partition(" / ")
    assert NOW_TEXT in now and BEFORE_TEXT in before


def test_without_an_op_no_side_is_called_the_baseline():
    out = answer([side(NOW_), side(BEFORE)], TWO)
    assert not [c for c in out.sr.columns if c.baseline] and "compared with" not in out.sr.subtitle


def test_a_measure_on_both_sides_and_one_more():
    values = {**TWO, (N, BEFORE[0], None): 7.0}
    out = answer([side(NOW_), side(BEFORE, M, N)], values)
    assert out.sr.rows == [{f"a:{M}": 120.0, f"b:{M}": 80.0, f"b:{N}": 7.0}]
    assert [(s, v) for _, s, v in kpis(out)] == [(NOW_TEXT, 120.0), (BEFORE_TEXT, 80.0), (BEFORE_TEXT, 7.0)]
    assert sorted(payload_row(out).values()) == [7.0, 80.0, 120.0]


def test_two_segments_in_one_period_stay_two_numbers():
    values = {(M, NOW_[0], "seg_1"): 5.0, (M, NOW_[0], "seg_2"): 9.0}
    out = answer([side(NOW_, seg="seg_1"), side(NOW_, seg="seg_2")], values, ops=["diff"])
    assert [v for *_, v in kpis(out)] == [5.0, 9.0, -4.0] and len({t for t, *_ in kpis(out)}) == 3
    assert sorted(payload_row(out).values()) == [5.0, 9.0]
    found = build_facts(out.info, [out.sr], limit=50)
    assert [f.value for f in found if f.kind == "value"] == [5, 9]
    assert out.sr.subtitle == NOW_TEXT


def test_a_shared_default_period_stays_marked_as_the_default():
    values = {(M, NOW_[0], "seg_1"): 5.0, (M, NOW_[0], "seg_2"): 9.0}
    out = answer([side(NOW_, seg="seg_1"), side(NOW_, seg="seg_2")], values, source="default_time_range")
    assert {s for _, s, _ in kpis(out)} == {out.sr.subtitle} == {f"{NOW_TEXT} (default time range)"}


def test_one_measure_in_two_views_and_periods_has_both_in_its_name():
    doc = w.ctx("alpha").manifest
    second = copy.deepcopy(h.views(doc)[0])
    second["name"] = "view_b"
    h.views(doc).append(second)
    irs = [side(NOW_), side(BEFORE).model_copy(update={"view": "view_b"})]
    names = [c.name for c in describe_columns(policy.ModelInfo(doc), w.make_run(irs[0]), [f"a:{M}", f"b:{M}"], irs)]
    assert names == [f"Measure a (View a) ({NOW_TEXT})", f"Measure a (View b) ({BEFORE_TEXT})"]


def test_the_facts_have_a_value_for_each_side():
    out = answer([side(NOW_), side(BEFORE)], TWO, ops=["diff"])
    found = build_facts(out.info, [out.sr], limit=50)
    assert [(f.value, f.period) for f in found if f.kind == "value"] == [(120, NOW_), (80, BEFORE)]


@pytest.mark.parametrize("missing", [0, 1])
def test_one_side_without_a_value_is_not_an_empty_answer(missing):
    values = dict(TWO)
    del values[(M, (NOW_, BEFORE)[missing][0], None)]
    out = answer([side(NOW_), side(BEFORE)], values, ops=["diff"])
    want = [120.0, 80.0]
    want[missing] = None
    assert out.card.status == "ok" and [v for *_, v in kpis(out)] == [*want, None]
    assert len(out.engine.calls) == 2


def test_both_sides_without_a_value_is_an_empty_answer():
    out = answer([side(NOW_), side(BEFORE)], {})
    assert out.card.status == "empty" and out.card.kpi_cards == []


def test_the_letters_follow_the_sides_of_the_combine():
    other = side((date(2023, 1, 1), date(2023, 4, 1)))
    out = answer([other, side(NOW_), side(BEFORE)], {**TWO, (M, date(2023, 1, 1), None): 1.0}, indices=[1, 2])
    assert out.sr.rows == [{f"a:{M}": 120.0, f"b:{M}": 80.0}]


def test_sides_that_are_grouped_differently_also_give_two_totals():
    """Case 3: the breakdowns do not align, so each side is one total."""
    out = answer([side(NOW_, dimensions=[SEG]), side(BEFORE, dimensions=[CODE])], TWO, ops=["diff"])
    assert out.card.charts == [] and [v for *_, v in kpis(out)] == [120.0, 80.0, 40.0]
    assert out.runs[0].ir.dimensions == [SEG]                               # HowMade still has the asked IR


def test_totals_of_a_side_by_month_are_not_read_as_a_time_series():
    out = answer([side(NOW_, time_grain="month"), side(BEFORE, N)],
                 {(M, NOW_[0], None): 120.0, (N, BEFORE[0], None): 7.0}, ops=["diff"])
    assert out.card.status == "ok" and out.sr.rows == [{M: 120.0, N: 7.0}]


def _currency(doc, name):
    h.ext_data(h.metric(doc, *M.split(".")))["currency_column"] = "region_code"


def test_a_row_currency_is_shown_on_both_sides():
    units = {(M, "currency"): frozenset({"EUR"})}
    out = answer([side(NOW_), side(BEFORE)], TWO, mutate=[_currency], units=units)
    assert all(t.endswith("(EUR)") for t, *_ in kpis(out)) and len(kpis(out)) == 2


def test_two_different_measures_stay_as_they_are():
    out = answer([side(NOW_), side(BEFORE, N)], {(M, NOW_[0], None): 120.0, (N, BEFORE[0], None): 7.0}, ops=["diff"])
    assert out.sr.rows == [{M: 120.0, N: 7.0}] and out.sr.subtitle == NOW_TEXT
    assert [v for *_, v in kpis(out)] == [120.0, 113.0]
    assert sorted(payload_row(out).values()) == [7.0, 120.0]


def test_the_values_never_leave_the_card_data():
    out = answer([side(NOW_), side(BEFORE)], TWO)
    assert "120" not in json.dumps([r.model_dump(mode="json") for r in out.runs])


# ================================================================ the real engine (the lead runs this one)
def test_two_periods_through_the_real_engine(worlds, monkeypatch, pb_db, keys):      # noqa: F811
    """F-alpha: the two cards equal the hand-written SUM of each period."""
    from tests.step3b_common import ref
    hx = Harness(worlds["alpha"], monkeypatch, pb_db, keys)
    periods = [(date(2024, 7, 1), date(2025, 1, 1)), (date(2024, 1, 1), date(2024, 7, 1))]
    irs = [hx.ir(time=TimeRange(kind="absolute", start=a, end=b)) for a, b in periods]
    card = cards(_run_real_steps(hx, sq(1, plans=irs, purposes=["cross_view_side"] * 2,
                                        combine=CrossFactCombine(side_indices=[0, 1], ops=["diff"]))))["sq_1"]
    r = hx.r
    want = [float(ref(hx.world.dsn, f"SELECT SUM({r.amt}) FROM {r.table} WHERE date_a >= %s AND date_a < %s", p)[0][0])
            for p in periods]
    assert card.status == "ok" and want[0] != want[1]
    got = [k.data.rows[0][0] for k in card.kpi_cards]
    assert got == pytest.approx([want[0], want[1], want[0] - want[1]])
