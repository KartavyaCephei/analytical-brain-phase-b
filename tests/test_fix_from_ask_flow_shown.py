"""Failing tests for corrections of "ask-flow" that show on the card (C2, C3, C8). Pure code; synthetic names."""
from __future__ import annotations

import dataclasses
import re
from datetime import date
from types import SimpleNamespace

import pytest

from phase_b.contracts.ir import Compare, Filter, Share, TimeRange
from phase_b.contracts.response import AnswerCard
from phase_b.engine.hidden import Fewer
from phase_b.flow.b6_resolve import ResolvedCompare, ResolvedRange
from phase_b.flow.naming import ColumnInfo, filters_text
from tests.fixtures import world4d_shape as ws
from tests.fixtures import world4d_visuals as w
from tests.test_step4d_b10_shape import _cat_rows, _cmp_rows, shape

SHAPES = ["scalar", "category_breakdown", "ranking", "time_series"]


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def _asked(name, kind, measures, compare=None):
    """A shaped run of `kind` that asks for `measures`; with a compare, rows also hold the baselines."""
    sr = w.shaped(name, "r0", kind, n=3, compare=compare)
    rows = []
    for i, row in enumerate(sr.rows):
        new = {k: v for k, v in row.items() if k not in sr.run.ir.measures}
        for j, m in enumerate(measures):
            new[m] = float(10 * (j + 1) + i)
            if compare:
                new[w.baseline_col(m)] = float(5 * (j + 1) + i)
        rows.append(new)
    ir = sr.run.ir.model_copy(update={"measures": list(measures)})
    return dataclasses.replace(sr, run=sr.run.model_copy(update={"ir": ir}), rows=rows,
                               measure_labels={m: f"Label of {m}" for m in measures})


def _visible(card) -> set[str]:
    """Every column a user can find on the card: the measure or series of a card or chart, a table column."""
    out = set()
    for spec in [*card.kpi_cards, *card.charts]:
        out |= set(spec.series or [spec.measure])
    for table in [*card.tables, *card.overflow_tables]:
        out |= set(table.columns)
    return out


@pytest.mark.parametrize("kind", SHAPES)
def test_c2_two_measures_without_comparison_are_both_visible(name, kind):
    """C2: the user asks for two measures and the card silently shows only the first one."""
    measures = w.W[name].measures[:2]
    assert _visible(w.build([_asked(name, kind, measures[:1])])) >= set(measures[:1])           # control: one
    assert _visible(w.build([_asked(name, kind, measures, w.cmp_prev())])) >= set(measures)     # control: compare
    seen = _visible(w.build([_asked(name, kind, measures)]))
    assert set(measures) <= seen, f"asked {measures}, on the card: {sorted(seen)}"


def _card_of(monkeypatch, sr) -> AnswerCard:
    from phase_b.flow import step_visuals
    monkeypatch.setattr(step_visuals, "visible_members", lambda ctx, members: set(members))
    card = AnswerCard(sub_question_id="sq_4d", question_span="span", route="data", status="ok", narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id="r0")
    ctx = SimpleNamespace(manifest="m", user=SimpleNamespace(user_id="u"))
    return step_visuals.DefaultCardVisualsStep().build(ctx, card, {sr.run.run_id: sr})


def _datas(card) -> list:
    return [v.data for v in [*card.kpi_cards, *card.charts, *card.tables, *card.overflow_tables] if v.data]


def test_c3_trend_by_category_keeps_the_category_in_the_data(name, monkeypatch):
    """C3: in a trend by category the user sees one line with each date twice and cannot tell which is which."""
    t, d, m = w.time_key_of(name), w.W[name].dims[0], w.W[name].measures[0]
    days = ["2026-01-01", "2026-02-01"]

    plain = _card_of(monkeypatch, w.shaped(name, "r0", "time_series", n=2))             # control: no dimension
    assert [r[0] for r in plain.charts[0].data.rows] == days

    rows = [{t: day, d: cat, m: float(10 * i + j)} for i, day in enumerate(days) for j, cat in enumerate(["x", "y"])]
    card = _card_of(monkeypatch, w.shaped(name, "r0", "time_series", dims=[d], rows=rows))
    datas = _datas(card)
    assert datas                                                                       # control: values are sent
    seen = [(x.columns, x.rows) for x in datas]
    assert any(d in x.columns and {r[x.columns.index(d)] for r in x.rows} == {"x", "y"} for x in datas), \
        f"charts={[(c.kind, c.dimension, c.series) for c in card.charts]} tables={len(card.tables)} data={seen}"


def _compared(name, kind, mode):
    now, before = (date(2025, 4, 1), date(2025, 5, 1)), (date(2025, 3, 1), date(2025, 4, 1))
    ir = ws.make_ir(name, time=TimeRange(kind="relative", unit="month", n=1, anchor="completed"),
                    compare=Compare(kind=kind, compare_mode=mode, ops=["diff"]))
    resolved = ws.resolved_of(ir, time=ResolvedRange(*now, "ir"),
                              compare=ResolvedCompare(kind=kind, mode=mode, current=now, previous=before))
    out, *_ = shape(name, ir, _cmp_rows(name, 2.0, 1.0), resolved=resolved)
    assert "2025-04-01 to 2025-04-30" in out.subtitle and "2025-03-01 to 2025-03-31" in out.subtitle
    return out.subtitle


@pytest.mark.parametrize("mode", ["full_prior_period", "same_elapsed_days"])
def test_c8_compare_subtitle_has_no_internal_code_word(name, mode):
    """C8: the user reads an internal word such as "(full_prior_period)" under a comparison."""
    code_word = re.compile(r"[A-Za-z]+(?:_[A-Za-z]+)+")
    assert not code_word.search(_compared(name, "arbitrary_periods", mode))              # control: two named periods
    subtitle = _compared(name, "previous_period", mode)
    assert not code_word.search(subtitle), subtitle


@pytest.mark.parametrize("kind,count", [("scalar", 6), ("category_breakdown", 5)])
def test_c2_measures_cut_by_a_limit_are_in_a_table(name, kind, count):
    """C2: more measures than cards or charts: the cut ones are in a table, none is left out in silence."""
    measures = w.W[name].measures[:count]
    card = w.build([_asked(name, kind, measures)])
    assert len(card.kpi_cards) <= 4 and len(card.charts) <= 3
    assert card.tables or card.overflow_tables
    assert set(measures) <= _visible(card)


@pytest.mark.parametrize("kind", ["scalar", "category_breakdown", "time_series"])
def test_c2_each_measure_has_its_own_name_and_unit(name, kind):
    """C2: the title of each card and chart uses the name and unit of its own measure."""
    a, b = w.W[name].measures[:2]
    sr = dataclasses.replace(_asked(name, kind, [a, b]), unit="u1",
                             columns=[ColumnInfo(key=m, member_id=m, name=m, unit=u, kind="measure", side=None,
                                                 period=None) for m, u in ((a, "u1"), (b, "u2"))])
    card = w.build([sr])
    shown = card.kpi_cards or card.charts
    assert [(s.measure, s.title) for s in shown] == [(a, f"Label of {a} (u1)"), (b, f"Label of {b} (u2)")]


def _trend(name, periods, cats, measures=1, value=lambda i, j, k: float(100 * k + 10 * i + j)):
    """A trend of `periods` days by `cats` categories of the first dimension."""
    t, d, ms = w.time_key_of(name), w.W[name].dims[0], w.W[name].measures[:measures]
    rows = [{t: date.fromordinal(date(2026, 1, 1).toordinal() + i).isoformat(), d: f"c{j}",
             **{m: value(i, j, k) for k, m in enumerate(ms)}} for i in range(periods) for j in range(cats)]
    sr = w.shaped(name, "r0", "time_series", dims=[d], grain="day", rows=rows)
    ir = sr.run.ir.model_copy(update={"measures": list(ms)})
    return dataclasses.replace(sr, run=sr.run.model_copy(update={"ir": ir}))


def test_c3_each_category_is_a_named_line(name, monkeypatch):
    """C3: one series for each category, under its name; a period without a value is empty, not 0."""
    sr = _trend(name, 3, 2)
    sr = dataclasses.replace(sr, rows=sr.rows[:-1])
    chart, = _card_of(monkeypatch, sr).charts
    data = chart.data
    assert chart.kind == "line" and data.columns[1:] == chart.series and len(chart.series) == 2
    assert [data.column_labels[s] for s in chart.series] == ["c0", "c1"]
    assert [r[1:] for r in data.rows] == [[0.0, 1.0], [10.0, 11.0], [20.0, None]]


def test_c3_measure_that_cannot_be_added_gives_lines_not_stacked(name):
    """C3: more periods than a heatmap holds and a measure that cannot be added: lines by category, never stacked."""
    card = w.build([_trend(name, 40, 2)], additive=set())
    assert [(c.kind, c.dimension, [a.kind for a in c.alternatives]) for c in card.charts] == \
        [("line", w.W[name].dims[0], [])]
    assert w.W[name].dims[0] in card.tables[0].columns


@pytest.mark.parametrize("additive", [None, set()])
def test_c3_too_many_categories_are_a_table(name, additive):
    """C3: more categories than step 18 shows: no chart, a table with the category column."""
    card = w.build([_trend(name, 40, 13)], additive=additive)
    assert card.charts == [] and w.W[name].dims[0] in card.tables[0].columns


def test_c3_hidden_value_gives_no_category_lines(name):
    """C3: a hidden number keeps the existing rule: the table only."""
    sr = _trend(name, 3, 2)
    d, m = w.W[name].dims[0], w.W[name].measures[0]
    sr = dataclasses.replace(sr, rows=[{**sr.rows[0], m: Fewer("fewer than 5")}, *sr.rows[1:]])
    card = w.build([sr])
    assert card.charts == [] and d in card.tables[0].columns


def test_c3_two_measures_by_category_are_two_charts_of_named_lines(name, monkeypatch):
    """C2 / C3: each measure gets its own chart, each with one series for each category."""
    a, b = w.W[name].measures[:2]
    charts = _card_of(monkeypatch, _trend(name, 2, 2, measures=2)).charts
    assert [c.measure for c in charts] == [a, b]
    assert [c.data.rows[0][1:] for c in charts] == [[0.0, 1.0], [100.0, 101.0]]
    assert [c.measure for c in w.build([_trend(name, 2, 2, measures=2)], additive={a, b}).charts] == [a, b]


@pytest.mark.parametrize("scope", ["filtered", "unfiltered"])
def test_c8_share_subtitle_is_a_sentence_for_the_user(name, scope):
    """C8: the value of "share_scope" is not put into the text as it is ("share of filtered total")."""
    d, m = ws.dim_of(name), ws.measure(name)
    ir = ws.make_ir(name, time=ws.abs_time(), dimensions=[d], share=Share(measure=m, by=d, share_scope=scope))
    out, *_ = shape(name, ir, _cat_rows(name), grand_total={m: 60.0}, unfiltered_total={m: 60.0})
    assert f"share of the {scope} total" in out.subtitle


@pytest.mark.parametrize("op", ["neq", "not_in", "gt", "gte", "lt", "lte", "is_null", "is_not_null"])
def test_c8_filter_text_of_a_side_has_no_operator_code(name, op):
    """C8: the subtitle of two named sides showed the operator code, for example "Gte"."""
    values = [] if op.startswith("is_") else [1]
    info = SimpleNamespace(field=lambda member: {}, views={})
    text = filters_text(info, [Filter(member="ds.col_x", op=op, values=values)])
    assert not re.search(r"\b(neq|gte|lte|gt|lt|null)\b|_", text.lower()), text
