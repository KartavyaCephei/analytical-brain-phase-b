"""Step 18, new chart kinds, server part (spec block EF 6.4, CHT-1 to CHT-9). No database, no LLM.

Each kind has one right case; every other case differs from the right case in exactly one thing.
A category over time is built as the engine gives it: shape time_series, one dimension, rows with the time bucket.
Synthetic names only (spec 0.1)."""
from __future__ import annotations

import dataclasses
from decimal import Decimal
from typing import get_args

import pytest
from pydantic import ValidationError

from phase_b.config import LIMITS
from phase_b.contracts.ir import Having, IRv1, Rank, Share
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import VisualSpec
from phase_b.engine.hidden import Fewer, Masked
from tests.fixtures import world4b_validate as w4b
from tests.fixtures import world4d_visuals as w

T = "bucket"
MONTHS = ["2026-01-01", "2026-02-01"]


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def _ids(name):
    x = w.W[name]
    return x.measures[0], x.measures[1], x.dims[0], x.dims[1]


def _ir(sr, **kw):
    ir = sr.run.ir.model_copy(update=kw)
    return dataclasses.replace(sr, run=sr.run.model_copy(update={"ir": ir}))


def _build(sr, additive, **kw):
    return w.build([sr], additive=additive, **kw)


def _alts(chart):
    return [a.kind for a in chart.alternatives]


def _offered(card):
    """Chosen kind and alternatives of every chart."""
    return [(c.kind, _alts(c)) for c in card.charts]


def _set(rows, at, key, value):
    return [{**r, key: value} if i == at else r for i, r in enumerate(rows)]


# ---------------------------------------------------------------- one split: treemap
def _one(name, rows=None, **kw):
    m, _, d, _ = _ids(name)
    rows = rows if rows is not None else [{d: f"v{i}", m: float(i + 1)} for i in range(4)]
    return w.shaped(name, "r0", "category_breakdown", rows=rows, **kw)


def test_treemap_right(name):
    m, _, d, _ = _ids(name)
    card = _build(_one(name), {m})
    assert _offered(card) == [("bar_h", ["treemap"])]
    chart = card.charts[0]
    alt = chart.alternatives[0]
    assert (alt.run_ids, alt.measure, alt.dimension, alt.series, alt.alternatives) == (["r0"], m, d, [], [])
    assert alt.title == chart.title and alt.subtitle == chart.subtitle


@pytest.mark.parametrize("case", ["not_additive", "negative", "negative_decimal", "cut", "limit_reached",
                                  "top_n", "group_filter", "fewer", "masked", "compare_side"])
def test_treemap_not_offered(name, case):
    m, _, d, _ = _ids(name)
    sr, additive = _one(name), {m}
    if case == "not_additive":
        additive = set()
    elif case in ("negative", "negative_decimal", "fewer", "masked"):
        key, value = {"negative": (m, -5.0), "negative_decimal": (m, Decimal("-5")), "fewer": (m, Fewer("fewer than 5")),
                      "masked": (d, Masked("x***"))}[case]
        sr = _one(name, rows=_set(sr.rows, 1, key, value))
    elif case == "cut":
        sr = _one(name, truncated=True)
    elif case == "limit_reached":
        sr = _ir(sr, limit=4)
    elif case == "top_n":
        sr = _ir(sr, rank=Rank(by=m, n=4))
    elif case == "group_filter":
        sr = _ir(sr, having=[Having(measure=m, op="gt", values=[0])])
    elif case == "compare_side":
        sr = dataclasses.replace(sr, run=sr.run.model_copy(update={"purpose": "cross_view_side"}))
    card = _build(sr, additive)
    assert [_alts(c) for c in card.charts] == [[]]


def test_more_rows_than_the_value_limit_is_cut(name):
    m = _ids(name)[0]
    assert _offered(_build(_one(name), {m}, limits=dataclasses.replace(LIMITS, gateway_row_limit=3))) == [("bar_h", [])]
    assert _offered(_build(_one(name), {m}, limits=dataclasses.replace(LIMITS, gateway_row_limit=4))) == [
        ("bar_h", ["treemap"])]


def test_without_a_model_everything_stays_as_before(name):
    card = _build(_one(name), None)
    assert _offered(card) == [("bar_h", [])] and card.charts[0].note is None


def test_compare_has_no_new_kind(name):
    m = _ids(name)[0]
    card = _build(_one(name, compare=w.cmp_prev()), {m})
    assert [_alts(c) for c in card.charts] == [[]]


# ---------------------------------------------------------------- share: donut, treemap, bar
def _share(name, n=None, rows=None, share_kw=None):
    m, _, d, _ = _ids(name)
    n = LIMITS.max_share_slices if n is None else n
    rows = rows if rows is not None else [{d: f"v{i}", m: 10.0, "share": 1 / n} for i in range(n)]
    return w.shaped(name, "r0", "share_of_total", rows=rows, share=Share(measure=m, by=d, **(share_kw or {})))


def test_donut_right_at_the_maximum_slices(name):
    m, _, d, _ = _ids(name)
    card = _build(_share(name), {m})
    assert _offered(card) == [("donut", ["treemap", "bar_h"])]
    assert [(a.run_ids, a.dimension, a.alternatives) for a in card.charts[0].alternatives] == [(["r0"], d, [])] * 2


def test_one_slice_too_many_is_a_bar(name):
    m = _ids(name)[0]
    assert _offered(_build(_share(name, n=LIMITS.max_share_slices + 1), {m})) == [("bar_h", ["treemap"])]


@pytest.mark.parametrize("value", [-1.0, Decimal("-1")])
def test_a_negative_value_is_never_a_donut(name, value):
    m = _ids(name)[0]
    sr = _share(name)
    sr = _share(name, rows=_set(sr.rows, 0, m, value))
    assert _offered(_build(sr, {m})) == [("bar_h", [])]


def test_a_measure_that_cannot_be_added_is_never_a_donut(name):
    assert _offered(_build(_share(name), set())) == [("bar_h", [])]


def test_without_a_model_the_donut_stays(name):
    assert _offered(_build(_share(name), None)) == [("donut", [])]


def test_top_n_share_without_remainder_is_not_a_treemap(name):
    m = _ids(name)[0]
    with_rest = _ir(_share(name), rank=Rank(by=m, n=6))
    without = _ir(_share(name, share_kw={"remainder_row": False}), rank=Rank(by=m, n=6))
    assert _offered(_build(with_rest, {m})) == [("donut", ["treemap", "bar_h"])]
    assert _offered(_build(without, {m})) == [("donut", ["bar_h"])]


# ---------------------------------------------------------------- two measures: scatter
def _two(name, rows=None, measures=None, columns=False):
    m1, m2, d, _ = _ids(name)
    rows = rows if rows is not None else [{d: f"v{i}", m1: float(i + 1), m2: float(9 - i)} for i in range(3)]
    sr = _ir(w.shaped(name, "r0", "category_breakdown", rows=rows), measures=measures or [m1, m2])
    cols = []
    if columns:
        from phase_b.flow.naming import ColumnInfo
        cols = [ColumnInfo(d, d, "Split", None, "dimension", None, None),
                ColumnInfo(m1, m1, "First", w.W[name].unit, "measure", None, None),
                ColumnInfo(m2, m2, "Second", "unit_b", "measure", None, None)]
    return dataclasses.replace(sr, measure_labels={m1: "First", m2: "Second"}, columns=cols)


def test_scatter_right(name):
    m1, m2, d, _ = _ids(name)
    card = _build(_two(name, columns=True), set())
    assert _offered(card) == [("bar_h", ["scatter"]), ("bar_h", [])]
    alt = card.charts[0].alternatives[0]
    assert (alt.series, alt.measure, alt.dimension, alt.run_ids, alt.alternatives) == ([m1, m2], m1, d, ["r0"], [])
    assert alt.title == f"First ({w.W[name].unit}) / Second (unit_b)"


@pytest.mark.parametrize("case", ["two_rows", "one_measure", "three_measures", "one_value_missing", "fewer", "masked"])
def test_scatter_not_offered(name, case):
    m1, m2, d, _ = _ids(name)
    rows = _two(name).rows
    measures = None
    if case == "two_rows":
        rows = rows[:2]
    elif case == "one_measure":
        measures = [m1]
    elif case == "three_measures":
        measures = [m1, m2, w.W[name].measures[2]]
    elif case == "one_value_missing":
        rows = _set(rows, 1, m2, None)
    elif case == "fewer":
        rows = _set(rows, 1, m2, Fewer("fewer than 5"))
    else:
        rows = _set(rows, 1, d, Masked("x***"))
    card = _build(_two(name, rows=rows, measures=measures), set())
    assert [_alts(c) for c in card.charts] == [[]] * len(measures or [m1, m2])          # one chart for each measure


def test_scatter_counts_only_rows_with_both_numbers(name):
    m1, m2, d, _ = _ids(name)
    rows = _two(name).rows + [{d: "v3", m1: 4.0, m2: None}]
    assert _offered(_build(_two(name, rows=rows), set())) == [("bar_h", ["scatter"]), ("bar_h", [])]


def test_two_measures_give_no_treemap(name):
    m1, m2, _, _ = _ids(name)
    assert _offered(_build(_two(name), {m1, m2})) == [("bar_h", ["scatter"]), ("bar_h", [])]


# ---------------------------------------------------------------- a category over time: stacked_bar, heatmap
def _time_rows(name, buckets=MONTHS, cats=("a", "b")):
    m, _, d, _ = _ids(name)
    return [{T: t, d: c, m: float(i + 1)} for i, (c, t) in enumerate((c, t) for c in cats for t in buckets)]


def _time(name, rows=None, **kw):
    d = _ids(name)[2]
    return w.shaped(name, "r0", "time_series", dims=[d], grain="month",
                    rows=rows if rows is not None else _time_rows(name), **kw)


def test_the_engine_calls_a_category_over_time_a_time_series(name):
    from phase_b.flow.b10_shape import Shaper
    m, _, d, _ = _ids(name)
    assert Shaper._shape_kind(IRv1(view=w.W[name].view, measures=[m], dimensions=[d], time_grain="month")) \
        == "time_series"


def test_stacked_right(name):
    """A line has no place for the category, so the result is a table and stacked columns, as for any two splits."""
    m, _, d, _ = _ids(name)
    card = _build(_time(name, partial=["2026-02-01"]), {m})
    assert _offered(card) == [("stacked_bar", ["heatmap"])]
    assert [t.run_id for t in card.tables] == ["r0"] and card.overflow_tables == []
    chart = card.charts[0]
    for spec in (chart, *chart.alternatives):
        assert (spec.run_ids, spec.measure, spec.dimension, spec.series, spec.partial_buckets) == \
            (["r0"], m, d, [m], ["2026-02-01"])


@pytest.mark.parametrize("case,expected", [
    ("not_additive", [("heatmap", [])]), ("negative", [("heatmap", [])]), ("same_pair_twice", [("stacked_bar", [])]),
    ("cut", []), ("limit_reached", []), ("top_n", []), ("fewer", []), ("masked", [])])
def test_time_kinds_that_are_not_offered(name, case, expected):
    m, _, d, _ = _ids(name)
    rows, additive, kw = _time_rows(name), {m}, {}
    if case == "not_additive":
        additive = set()
    elif case == "negative":
        rows = _set(rows, 1, m, -5.0)
    elif case == "fewer":
        rows = _set(rows, 1, m, Fewer("fewer than 5"))
    elif case == "masked":
        rows = _set(rows, 1, d, Masked("x***"))
    elif case == "cut":
        kw = {"truncated": True}
    elif case == "same_pair_twice":
        rows = rows + [rows[0]]
    sr = _time(name, rows=rows, **kw)
    if case == "limit_reached":
        sr = _ir(sr, limit=4)
    elif case == "top_n":
        sr = _ir(sr, rank=Rank(by=m, n=2, partition_by=[]))
    card = _build(sr, additive)
    assert _offered(card) == expected
    assert [t.run_id for t in card.tables] == ["r0"]


def test_one_category_over_time_stays_a_line(name):
    m = _ids(name)[0]
    card = _build(_time(name, rows=_time_rows(name, cats=("a",))), {m})
    assert _offered(card) == [("line", [])] and card.tables == []


def test_time_series_without_a_category_has_no_new_kind(name):
    m = _ids(name)[0]
    assert _offered(_build(w.shaped(name, "r0", "time_series", n=3), {m})) == [("line", [])]


def test_time_series_without_a_model_stays(name):
    card = _build(_time(name), None)
    assert _offered(card) == [("line", [])] and card.tables == []


# ---------------------------------------------------------------- the two-split table result
def _matrix(name, dims, rows, grain=None, **kw):
    return w.shaped(name, "r0", "multi_dim_matrix", dims=list(dims), grain=grain, rows=rows, **kw)


def _cats(name, a=2, b=2):
    m, _, d1, d2 = _ids(name)
    return [{d1: f"a{i}", d2: f"b{j}", m: float(i + j + 1)} for i in range(a) for j in range(b)]


def test_heatmap_of_two_categories_is_the_chosen_chart(name):
    m, _, d1, d2 = _ids(name)
    card = _build(_matrix(name, [d1, d2], _cats(name)), {m})
    assert _offered(card) == [("heatmap", [])]
    assert (card.charts[0].dimension, card.charts[0].series, card.charts[0].run_ids) == (d2, [m], ["r0"])
    assert [t.run_id for t in card.tables] == ["r0"] and card.overflow_tables == []


def test_heatmap_needs_no_additive_measure(name):
    _, _, d1, d2 = _ids(name)
    assert _offered(_build(_matrix(name, [d1, d2], _cats(name)), set())) == [("heatmap", [])]


def test_two_splits_without_a_model_are_only_a_table(name):
    _, _, d1, d2 = _ids(name)
    card = _build(_matrix(name, [d1, d2], _cats(name)), None)
    assert card.charts == [] and [t.run_id for t in card.tables] == ["r0"]


@pytest.mark.parametrize("a,b,kinds", [(31, 12, ["heatmap"]), (32, 12, []), (31, 13, [])])
def test_heatmap_size(name, a, b, kinds):
    m, _, d1, d2 = _ids(name)
    assert [c.kind for c in _build(_matrix(name, [d1, d2], _cats(name, a, b)), {m}).charts] == kinds


@pytest.mark.parametrize("case", ["cut", "same_pair_twice", "one_row", "three_splits"])
def test_heatmap_not_offered(name, case):
    m, _, d1, d2 = _ids(name)
    rows, dims, kw = _cats(name), [d1, d2], {}
    if case == "cut":
        kw = {"truncated": True}
    elif case == "same_pair_twice":
        rows = rows + [rows[0]]
    elif case == "one_row":
        rows = rows[:1]
    else:
        d3 = w.W[name].dims[2]
        dims, rows = [d1, d2, d3], [{**r, d3: "c"} for r in rows]
    card = _build(_matrix(name, dims, rows, **kw), {m})
    assert card.charts == [] and [t.run_id for t in card.tables] == ["r0"]


def test_matrix_over_time_prefers_stacked(name):
    m, _, d, _ = _ids(name)
    sr = _matrix(name, [T, d], _time_rows(name))
    assert _offered(_build(sr, {m})) == [("stacked_bar", ["heatmap"])]
    assert _offered(_build(sr, set())) == [("heatmap", [])]


# ---------------------------------------------------------------- notes and the contract
def test_every_chart_kind_has_a_note(name):
    m1, m2, d1, _ = _ids(name)
    cards = [_build(_share(name), {m1}), _build(_two(name), set()), _build(_time(name), {m1}),
             _build(w.shaped(name, "r0", "category_breakdown", compare=w.cmp_prev()), {m1}),
             _build(w.shaped(name, "r0", "time_series", n=3), {m1})]
    specs = [s for card in cards for c in card.charts for s in (c, *c.alternatives)]
    assert {s.kind for s in specs} >= {"donut", "treemap", "bar_h", "scatter", "line", "stacked_bar", "heatmap"}
    notes = {}
    for s in specs:
        assert s.note and s.note.endswith(".")
        notes.setdefault(s.kind, set()).add(s.note)
    assert all(len(v) == 1 for v in notes.values()) and len({*map(frozenset, notes.values())}) == len(notes)


def test_no_kind_outside_the_contract():
    kinds = get_args(VisualSpec.model_fields["kind"].annotation)
    for kind in ("funnel", "waterfall", "stacked_time"):
        assert kind not in kinds
        with pytest.raises(ValidationError):
            VisualSpec(kind=kind, run_ids=["r"], title="t", subtitle="s", measure="v.m", priority=1)


# ---------------------------------------------------------------- the real path: step_visuals with a model
def _card():
    return AnswerCard(sub_question_id="sq_4d", question_span="span", route="data", status="ok", narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id="r0")


def _step(ctx, sr):
    from phase_b.flow.step_visuals import DefaultCardVisualsStep
    return DefaultCardVisualsStep().build(ctx, _card(), {sr.run.run_id: sr})


def _real(name, *mutations, measure=None, shape="category_breakdown", dims=None, measures=None, unit=None, **kw):
    x = w4b.W[name]
    doc = w4b.doc_of(name)
    for mutate in mutations:
        mutate(doc)
    ctx = w4b.ctx_of(doc, x.all_rows_role)
    measure = measure or x.measure
    dims = dims or [x.dim]
    measures = measures or [measure]
    if "rows" not in kw:
        kw["rows"] = [{**{d: f"v{i}" for d in dims}, **{m: float(i + 1) for m in measures}} for i in range(3)]
    sr = w.shaped(name, "r0", shape, measure=measure, dims=dims, view=x.view, **kw)
    sr = _ir(sr, measures=measures)
    return ctx, dataclasses.replace(sr, unit=unit) if unit is not False else sr


def test_real_model_additive_measure_gets_a_treemap(name):
    x = w4b.W[name]
    ctx, sr = _real(name)
    chart = _step(ctx, sr).charts[0]
    assert _alts(chart) == ["treemap"]
    alt = chart.alternatives[0]
    assert alt.data.columns == [x.dim, x.measure]
    assert alt.data.rows == [["v0", 1.0], ["v1", 2.0], ["v2", 3.0]] and alt.data.truncated is False


def test_real_model_ratio_gets_no_treemap(name):
    ctx, sr = _real(name, measure=w4b.W[name].non_additive)
    assert _offered(_step(ctx, sr)) == [("bar_h", [])]


def test_additivity_decides_and_not_the_name(name):
    ds, dim = w4b.W[name].measure.split(".")[0], w4b.W[name].dim
    for member, additive, expected in ((f"{ds}.average_orders", True, ["treemap"]), (f"{ds}.order_total", False, [])):
        rows = [{dim: f"v{i}", member: float(i + 1)} for i in range(3)]
        sr = w.shaped(name, "r0", "category_breakdown", measure=member, dims=[dim], rows=rows)
        assert [_alts(c) for c in _build(sr, {member} if additive else set()).charts] == [expected]


def test_real_model_two_measures_give_a_scatter(name):
    x = w4b.W[name]
    ctx, sr = _real(name, measures=[x.measure, x.measure_2])
    chart = _step(ctx, sr).charts[0]
    assert _alts(chart) == ["scatter"]
    assert chart.alternatives[0].data.columns == [x.dim, x.measure, x.measure_2]
    assert chart.alternatives[0].data.rows == [["v0", 1.0, 1.0], ["v1", 2.0, 2.0], ["v2", 3.0, 3.0]]


@pytest.mark.parametrize("unit,kinds", [("unit_a", ["treemap"]), (None, [])])
def test_mixed_currency_is_never_added(name, unit, kinds):
    x = w4b.W[name]
    ctx, sr = _real(name, lambda doc: w4b.v_currency_column(doc, x.measure, "code_column"), unit=unit)
    assert [_alts(c) for c in _step(ctx, sr).charts] == [kinds]


def test_category_over_time_carries_both_splits_in_time_order(name):
    x = w4b.W[name]
    rows = [{T: t, x.dim: c, x.measure: v} for c, t, v in (("a", MONTHS[0], 1.0), ("a", MONTHS[1], 2.0),
                                                           ("b", MONTHS[0], 3.0))]
    ctx, sr = _real(name, shape="time_series", grain="month", rows=rows)
    chart = _step(ctx, sr).charts[0]
    assert (chart.kind, _alts(chart)) == ("stacked_bar", ["heatmap"])
    for alt in (chart, *chart.alternatives):          # the missing cell has no row: it is empty, not 0
        assert alt.data.columns == [T, x.dim, x.measure]
        assert alt.data.rows == [[MONTHS[0], "a", 1.0], [MONTHS[0], "b", 3.0], [MONTHS[1], "a", 2.0]]


def test_heatmap_of_two_categories_has_its_values(name):
    x = w4b.W[name]
    rows = [{x.dim: "a", x.other_dim: "p", x.measure: 1.0}, {x.dim: "b", x.other_dim: "q", x.measure: 2.0}]
    ctx, sr = _real(name, shape="multi_dim_matrix", dims=[x.dim, x.other_dim], rows=rows)
    chart = _step(ctx, sr).charts[0]
    assert chart.kind == "heatmap" and chart.data.columns == [x.dim, x.other_dim, x.measure]
    assert chart.data.rows == [["a", "p", 1.0], ["b", "q", 2.0]]


@pytest.mark.parametrize("shape", ["category_breakdown", "multi_dim_matrix"])
def test_no_new_kind_without_one_of_its_columns(name, shape, monkeypatch):
    """A column that the user may not see: no new chart is made of what is left."""
    from phase_b.flow import step_visuals
    x = w4b.W[name]
    if shape == "category_breakdown":
        ctx, sr = _real(name, measures=[x.measure, x.measure_2])
        gone = x.measure_2
    else:
        rows = [{x.dim: "a", x.other_dim: "p", x.measure: 1.0}, {x.dim: "b", x.other_dim: "q", x.measure: 2.0}]
        ctx, sr = _real(name, shape=shape, dims=[x.dim, x.other_dim], rows=rows)
        gone = x.other_dim
    monkeypatch.setattr(step_visuals, "visible_members", lambda c, members: {m for m in members if m != gone})
    out = _step(ctx, sr)
    assert [k for c in out.charts for k in (c.kind, *_alts(c))] == (["bar_h"] if shape == "category_breakdown" else [])
