"""Hidden counts of people after the query (spec 5.3, PRV-16, PRV-18, PRV-24, PRV-25): the calculations, the ranking, the
shares, the charts, the facts, the data of the writer and the number check. No database, no LLM. The rows are what
engine/personal_rows.py leaves: a hidden count is `Fewer`, a value calculated from one is NOT_SHOWN."""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from phase_b.contracts.response import AnswerCard
from phase_b.contracts.ir import IRv1, Rank, Share, TimeRange
from phase_b.engine import calc, crossview, personal_rows
from phase_b.engine.hidden import NOT_SHOWN, Fewer, Masked, number, order_value
from phase_b.engine.ranking import rank_rows
from phase_b.flow import b10_shape, b12_narrate, step_narrate, step_visuals
from phase_b.flow.facts import build_facts
from phase_b.index import policy
from phase_b.rca import tools as rca
from phase_b.s1.personal import Counts
from tests.fixtures import helpers as h
from tests.fixtures import world4d_shape as w
from tests.test_items_personal_contracts import N

FEWER = Fewer(f"fewer than {N}")
M, REGION = "events_a.measure_a", "events_a.region_code"
SHOWN = [("Northgate", 40), ("Eastgate", 9)]
ROWS = [{REGION: a, M: Decimal(b)} for a, b in SHOWN] + [{REGION: "Westgate", M: FEWER}]


def _protected(doc, *_):
    h.dim_ext(doc, "segments_a", "seg_name").update(pii="mask", person_key="seg_id")


def _ctx():
    return w.ctx("alpha", None, _protected)


def _shape(rows, *, grand_total=None, **kw):
    ctx = _ctx()
    ir = w.make_ir("alpha", **{"measures": [M], "dimensions": [REGION], "time": TimeRange(kind="all_time"), **kw})
    source = w.FakeEngineSource(rows, grand_total=grand_total)
    return ctx, b10_shape.Shaper(ctx, source).shape(w.run_for(ir, rows), w.resolved_of(ir))


# ================================================================ calculations
@pytest.mark.parametrize("op", ["diff", "abs_diff", "pct_diff", "ratio", "sum"])
@pytest.mark.parametrize("a, b", [(FEWER, 10.0), (10.0, FEWER), (FEWER, 0.0), (FEWER, None), (NOT_SHOWN, 2.0)])
def test_nothing_is_calculated_from_a_hidden_number(op, a, b):
    """PRV-16."""
    d = calc.apply_op(op, a, b)
    assert d.value is None and d.label == "not shown"


@pytest.mark.parametrize("cell, value, order", [
    (FEWER, None, 0.5), (NOT_SHOWN, None, None), (0, 0, 0), (None, None, None), ("Eastgate", "Eastgate", "Eastgate")])
def test_a_hidden_number_has_an_order_but_no_value(cell, value, order):
    assert number(cell) == value and order_value(cell) == order


@pytest.mark.parametrize("direction, first", [("desc", [1, 3]), ("asc", [2, 0])])
def test_a_hidden_count_ranks_between_zero_and_every_shown_count(direction, first):
    """PRV-24."""
    rows = [(FEWER,), (Decimal(9),), (0,), (Decimal(6),), (None,)]
    kept, _ = rank_rows(rows, 0, Rank(by=M, n=2, direction=direction), [])
    assert kept == first


def test_two_hidden_counts_share_a_place():
    """PRV-24: the place gives no order of the two."""
    _, places = rank_rows([(FEWER,), (Decimal(9),), (Fewer(str(FEWER)),)], 0, Rank(by=M, n=3), [])
    assert places == {1: 1, 0: 2, 2: 2}


def test_a_share_of_a_hidden_count_and_its_remainder_are_hidden():
    """PRV-16: also when the hidden count is only in the remainder. No share is left: the total and the other groups
    would give the hidden count by a subtraction."""
    rows = [("a", 40.0), ("b", 9.0), ("c", FEWER)]
    out = calc.share_top_n(rows, 50.0, None, remainder_row=False, remainder_label="rest")
    assert [(r.value, r.share) for r in out] == [(40.0, "not shown"), (9.0, "not shown"), (FEWER, "not shown")]
    rest = calc.share_top_n(rows, 100.0, 1, remainder_row=True, remainder_label="rest")[-1]
    assert (rest.value, rest.share) == ("not shown", "not shown")
    assert calc.share_top_n(rows[2:], FEWER, None, remainder_row=False, remainder_label="")[0].share == "not shown"


# ================================================================ B10 and the visuals
def test_the_shape_says_that_small_groups_are_not_shown():
    """PRV-18."""
    _, sr = _shape(ROWS)
    assert sr.run.derived_labels["note:small_groups"] == str(N)
    _, sr = _shape(ROWS[:2])
    assert "note:small_groups" not in sr.run.derived_labels


@pytest.mark.parametrize("total", [Decimal(50), FEWER])
def test_a_share_run_with_a_hidden_count(total):
    """PRV-16: 50 - 40 - 9 is the hidden count, so the card holds no total and no share."""
    _, sr = _shape(ROWS, grand_total={M: total}, share=Share(measure=M, by=REGION, remainder_row=False))
    assert sr.run.status == "ok"
    assert [r["share"] for r in sr.rows] == ["not shown"] * 3
    assert sr.run.rows_meta.grand_total == {M: None}
    sr.run.model_validate_json(sr.run.model_dump_json())


def test_a_chart_has_no_point_and_a_table_has_the_text():
    """PRV-16."""
    ctx, sr = _shape(ROWS)
    values = step_visuals._Values(ctx, {"run_1": sr}, 100)
    spec = SimpleNamespace(run_ids=["run_1"], dimension=REGION, series=[], measure=M)
    assert values.chart(spec).rows == [["Northgate", 40], ["Eastgate", 9], ["Westgate", None]]
    assert values._table([sr], [REGION, M]).rows[-1] == ["Westgate", f"fewer than {N}"]


@pytest.mark.parametrize("cell", [FEWER, NOT_SHOWN])
def test_a_breakdown_has_a_table_with_the_text(cell):
    """PRV-27: the chart has no point, so the text needs a cell."""
    ctx, sr = _shape([*ROWS[:2], {REGION: "Westgate", M: cell}])
    card = AnswerCard.model_construct(kpi_cards=[], charts=[], tables=[], overflow_tables=[])
    built = step_visuals.DefaultCardVisualsStep().build(ctx, card, {"run_1": sr})
    (table,) = built.tables
    assert ["Westgate", str(cell)] in table.data.rows and len(built.charts) == 1
    assert step_visuals.DefaultCardVisualsStep().build(ctx, card, {"run_1": _shape(ROWS[:2])[1]}).tables == []


# ================================================================ facts, writer, number check
def _facts(rows, **kw):
    ctx, sr = _shape(rows, **kw)
    return build_facts(policy.get_model(ctx.manifest), [sr], limit=100)


def test_no_fact_needs_a_hidden_count():
    """PRV-16: a total, a share or a smallest value would give it away or be wrong."""
    kinds = {f.kind for f in _facts(ROWS)}
    assert not kinds & {"total", "share", "smallest"}
    assert {"value", "largest", "rank"} <= kinds
    assert {"total", "share", "smallest"} <= {f.kind for f in _facts(ROWS[:2], grand_total={M: Decimal(49)})}, "the control"
    unknown = [*ROWS[:2], {REGION: "Westgate", M: NOT_SHOWN}]       # a hidden ratio can be the largest
    assert not {f.kind for f in _facts(unknown)} & {"total", "share", "smallest", "largest", "rank"}


def test_no_fact_over_time_jumps_over_a_hidden_count():
    """PRV-16: "first to last" would be about other months."""
    months = [{"bucket": f"2025-0{m}-01", M: v} for m, v in ((1, FEWER), (2, Decimal(7)), (3, Decimal(9)))]
    kw = dict(dimensions=[], time_grain="month", time=w.abs_time())
    assert not {f.kind for f in _facts(months, **kw)} & {"diff", "biggest_rise", "biggest_fall", "smallest", "total"}


def test_no_fact_over_time_mixes_people_with_one_masked_text():
    """PRV-6: January is one person and February is another."""
    rows = lambda text: [{REGION: text("•••"), "bucket": f"2025-0{m}-01", M: Decimal(v)}             # noqa: E731
                         for m, v in ((1, 5), (2, 7))]
    kw = dict(time_grain="month", time=w.abs_time(), order_by=[(M, "desc")], limit=10)
    moves = {"diff", "biggest_rise"}
    assert not {f.kind for f in _facts(rows(Masked), **kw)} & moves
    assert {f.kind for f in _facts(rows(str), **kw)} & moves, "the control"


def test_the_writer_gets_the_text_and_its_rule():
    """PRV-18."""
    ctx, sr = _shape(ROWS)
    seen = {}

    async def run(**kw):
        seen.update(kw)
        return SimpleNamespace(output=b12_narrate.NarrateOutput(narrative="Westgate had few.", headline=""),
                               input_tokens=0, output_tokens=0, cost_usd=0.0, llm_calls=1)

    card = SimpleNamespace(kind="data", runs=[sr], visuals=[], question="q", part="q", number_style="free",
                           facts=build_facts(policy.get_model(ctx.manifest), [sr], limit=50))
    check = lambda *a: SimpleNamespace(ok=True)                         # noqa: E731
    asyncio.run(b12_narrate.narrate_card(card, ctx, SimpleNamespace(run=run), check))
    assert f"fewer than {N}" in seen["user_prompt"] and "Westgate" in seen["user_prompt"]
    assert "hidden_values" in seen["system_prompt"]
    asyncio.run(b12_narrate.narrate_card(
        SimpleNamespace(**{**vars(card), "runs": [_shape(ROWS[:2])[1]]}), ctx, SimpleNamespace(run=run), check))
    assert "hidden_values" not in seen["system_prompt"] + seen["user_prompt"]


@pytest.mark.parametrize("text, ok", [
    (f"Northgate had 40 and Westgate had fewer than {N}.", True),
    (f"Westgate had Fewer than {N}.", True),
    ("Westgate had fewer than 50.", False),
    ("Westgate had 3.", False),
    (f"Eastgate had fewer than {N}.", False),
    (f"Westgate had {N}.", False),
], ids=["with_a_shown_one", "capital", "another_limit", "a_guess", "of_a_shown_group", "the_limit_as_value"])
def test_the_number_check_takes_only_the_exact_text(text, ok):
    """PRV-18."""
    ctx, sr = _shape(ROWS)
    assert step_narrate._check_result(text, [sr], ctx, "").ok is ok


# ================================================================ "why"
def _why(monkeypatch, *results):
    answers = list(results)
    monkeypatch.setattr(rca, "_sides", lambda rc, measures, dims: [w.make_ir("alpha", time=w.abs_time())] * 2)
    monkeypatch.setattr(rca, "_call", lambda rc, coro: (coro.close(), answers.pop(0))[1])
    monkeypatch.setattr(rca, "_allowed", lambda *a: True)
    monkeypatch.setattr(rca, "_dimension_allowed", lambda *a: True)
    ctx = _ctx()
    return SimpleNamespace(ctx=ctx, runs=[], stop=None, engine=None, gctx=None, today=w.TODAY, loop=None,
                           baseline=w.make_ir("alpha", time=w.abs_time()))


def test_the_why_tools_show_the_text_and_calculate_nothing(monkeypatch):
    """PRV-16 PRV-18: compare_periods, slice_by_dimension; the numbers of the run hold no text."""
    totals = crossview.CrossViewResult("ok", case=1, side_totals={0: {M: FEWER}, 1: {M: Decimal(8)}})
    all_totals = crossview.CrossViewResult("ok", case=1, side_totals={0: {M: Decimal(9)}, 1: {M: Decimal(8)}})
    split = crossview.CrossViewResult("ok", case=2, columns=[], rows=[
        ("Eastgate", Decimal(6), Decimal(8), 1, 1, -2.0), ("Westgate", FEWER, 0, 1, 0, NOT_SHOWN)])
    rc = _why(monkeypatch, totals, split, all_totals)
    one = rca.compare_periods(rc, {"measure": M})
    assert (one["a"], one["b"], one["diff"], one["pct_diff"]) == (FEWER, 8.0, "not shown", "not shown")
    two = rca.slice_by_dimension(rc, {"measure": M, "dimension": REGION, "top_n": 5})
    assert [(r["value"], r["a"], r["delta"]) for r in two["rows"]] == [
        ("Eastgate", 6.0, -2.0), ("Westgate", FEWER, "not shown")]
    assert (two["total_a"], two["total_b"]) == ("not shown", 8.0), "the rows and the total would give the hidden count"
    json.dumps([one, two])
    for run in rc.runs:
        assert all(v is None or isinstance(v, float) for v in run.derived_metrics.values())
    assert rc.runs[0].derived_labels == {"a": FEWER, "diff": "not shown", "pct_diff": "not shown",
                                         "note:small_groups": str(N)}


# ================================================================ the rows directly after the query
@pytest.mark.parametrize("order_by, time_grain, places", [
    ([("ds.average", "desc")], None, [0, 2, 1]), ([], None, [0, 2, 1]), ([("ds.other", "desc")], None, [0, 1, 2]),
    ([], "month", [0, 1, 2]),
], ids=["asked", "default_order", "by_another_number", "by_date"])
def test_the_place_of_a_hidden_average_says_nothing(order_by, time_grain, places):
    """PRV-16: between two shown averages its place would give a range for it, and with the total for the count."""
    ir = IRv1(view="v", measures=["ds.average", "ds.other"], dimensions=["ds.town"], order_by=order_by,
              time_grain=time_grain)
    people = SimpleNamespace(protected=lambda m: False, smallest_group=N, counts=lambda m: Counts(False, (1,))
                             if m == "ds.average" else None)
    plan = personal_rows.plan_of(people, ir)
    rows = [("a", 30, 1, 50), ("b", 20, 1, 2), ("c", 10, 1, 60)]
    columns, out = personal_rows.finish(plan, ["ds.town", "ds.average", "ds.other", plan.calculated[0][1][0]], rows)
    assert columns == ["ds.town", "ds.average", "ds.other"]
    assert [r[0] for r in out] == ["abc"[i] for i in places]
    assert dict((r[0], r[1]) for r in out) == {"a": 30, "b": "not shown", "c": 10}
