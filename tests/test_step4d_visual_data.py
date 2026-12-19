"""Spec 16 amendment 12 (owner, 19 Dec 2026): the values channel `data` on VisualSpec and TableSpec, filled by the
4d CardVisualsStep from the card's shaped rows (policy-filtered, capped by gateway_row_limit), plus the duplicate-
chart fix (filters in the dedupe key). Pure code, no database. Synthetic names only (spec 0.1)."""
from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter
from phase_b.contracts.response import AnswerCard
from tests.fixtures import world4d_visuals as w


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def _mod():
    from phase_b.flow import step_visuals
    return step_visuals


@pytest.fixture
def allow(monkeypatch):
    """The policy seam of step_visuals: every member visible unless listed in `hidden`."""
    hidden: set[str] = set()

    def allowed(ctx, members):
        return {m for m in members if m not in hidden}

    monkeypatch.setattr(_mod(), "visible_members", allowed)
    return hidden


CTX = SimpleNamespace(manifest="m", user=SimpleNamespace(user_id="u"))


def _card() -> AnswerCard:
    return AnswerCard(sub_question_id="sq_4d", question_span="span", route="data", status="ok", narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id="r0")


def _build(runs, ctx=CTX, **kw):
    return _mod().DefaultCardVisualsStep(**kw).build(ctx, _card(), {r.run.run_id: r for r in runs})


# ---------------------------------------------------------------- contract
def test_contract_data_is_optional_and_strict():
    from phase_b.contracts.run import TableSpec, VisualData, VisualSpec
    v = VisualSpec(kind="kpi_card", run_ids=["r"], title="t", subtitle="s", measure="v.m", priority=1)
    t = TableSpec(run_id="r", title="t", columns=["c"], truncated=False, grand_total=None)
    assert v.data is None and t.data is None
    d = VisualData(columns=["v.d", "v.m"], rows=[["a", 1], ["b", 2.5], [None, None]], truncated=True)
    assert d.rows[0][1] == 1 and isinstance(d.rows[0][1], int) and d.rows[1][1] == 2.5
    with pytest.raises(ValidationError):
        VisualData(columns=["c"], rows=[], truncated=False, extra=1)
    assert VisualData(columns=["c"], rows=[]).truncated is False


# ---------------------------------------------------------------- values per visual
def test_breakdown_chart_carries_dimension_and_measure_values(name, allow):
    sr = w.shaped(name, "r0", "category_breakdown", n=3)
    d, m = sr.run.ir.dimensions[0], sr.run.ir.measures[0]
    chart = _build([sr]).charts[0]
    assert chart.data.columns == [d, m]
    assert chart.data.rows == [["v0", 1.0], ["v1", 2.0], ["v2", 3.0]] and chart.data.truncated is False


def test_time_series_chart_carries_bucket_and_measure(name, allow):
    sr = w.shaped(name, "r0", "time_series", n=2)
    m, t = sr.run.ir.measures[0], w.time_key_of(name)
    chart = _build([sr]).charts[0]
    assert chart.data.columns == [t, m] and chart.data.rows == [["2026-01-01", 1.0], ["2026-02-01", 2.0]]


def test_scalar_kpi_carries_its_value(name, allow):
    sr = w.shaped(name, "r0", "scalar")
    kpi = _build([sr]).kpi_cards[0]
    assert kpi.data.columns == [sr.run.ir.measures[0]] and kpi.data.rows == [[10.0]]


def test_derived_kpi_carries_the_derived_value(name, allow):
    sr = w.shaped(name, "r0", "scalar", compare=w.cmp_prev(ops=["pct_diff"]), derived={"pct_diff": 0.25})
    m = sr.run.ir.measures[0]
    key = w.derived_key("pct_diff", m)
    cards = [k for k in _build([sr]).kpi_cards if k.series == [key]]
    assert cards and cards[0].data.columns == [key] and cards[0].data.rows == [[0.25]]


def test_table_carries_its_columns_and_values(name, allow):
    sr = w.shaped(name, "r0", "multi_dim_matrix", n=2)
    table = _build([sr]).tables[0]
    assert table.data.columns == table.columns
    assert table.data.rows == [[r.get(c) for c in table.columns] for r in sr.rows]


def test_raw_values_numbers_stay_numbers_dates_become_iso_text_null_stays_null(name, allow):
    sr = w.shaped(name, "r0", "category_breakdown", n=3)
    d, m = sr.run.ir.dimensions[0], sr.run.ir.measures[0]
    sr = dataclasses.replace(sr, rows=[{d: "v0", m: Decimal("12.50")}, {d: date(2026, 1, 2), m: 7},
                                       {d: None, m: None}])
    rows = _build([sr]).charts[0].data.rows
    assert rows == [["v0", 12.5], ["2026-01-02", 7], [None, None]]
    assert isinstance(rows[0][1], float) and isinstance(rows[1][1], int)


def test_rows_are_capped_by_the_gateway_row_limit_and_marked_truncated(name, allow):
    sr = w.shaped(name, "r0", "multi_dim_matrix", n=5)
    limits = dataclasses.replace(LIMITS, gateway_row_limit=2)
    table = _build([sr], limits=limits).tables[0]
    assert len(table.data.rows) == 2 and table.data.truncated is True and table.truncated is True


def test_an_already_truncated_run_is_marked_truncated(name, allow):
    sr = w.shaped(name, "r0", "category_breakdown", n=3, truncated=True)
    assert _build([sr]).charts[0].data.truncated is True


def test_a_column_the_user_may_not_see_is_dropped(name, allow):
    sr = w.shaped(name, "r0", "multi_dim_matrix", n=2)
    hidden_dim = sr.run.ir.dimensions[1]
    allow.add(hidden_dim)
    table = _build([sr]).tables[0]
    assert hidden_dim not in table.data.columns
    assert all(len(r) == len(table.data.columns) for r in table.data.rows)
    assert not any(f"b{i}" in r for i in range(2) for r in table.data.rows)


def test_no_context_means_no_values(name, allow):
    sr = w.shaped(name, "r0", "category_breakdown", n=3)
    assert _build([sr], ctx=None).charts[0].data is None


# ---------------------------------------------------------------- duplicate charts (filters in the dedupe key)
def _with_filter(sr, value):
    d = sr.run.ir.dimensions[0]
    ir = sr.run.ir.model_copy(update={"filters": [Filter(member=d, op="eq", values=[value])]})
    return dataclasses.replace(sr, run=sr.run.model_copy(update={"ir": ir}))


def test_same_slice_with_different_filters_keeps_both_charts(name):
    a = _with_filter(w.shaped(name, "r0", "category_breakdown"), "x1")
    b = _with_filter(w.shaped(name, "r1", "category_breakdown"), "x2")
    v = w.visuals()
    assert v.dedupe_key(a) != v.dedupe_key(b)
    assert sorted(w.chart_run_ids(w.build([a, b]))) == ["r0", "r1"]


def test_same_slice_with_the_same_filters_is_still_one_chart(name):
    a = _with_filter(w.shaped(name, "r0", "category_breakdown"), "x1")
    b = _with_filter(w.shaped(name, "r1", "category_breakdown"), "x1")
    assert len(w.chart_run_ids(w.build([a, b]))) == 1


def test_dedupe_key_and_has_visual_are_public(name):
    v = w.visuals()
    sr = w.shaped(name, "r0", "category_breakdown")
    assert v.has_visual(sr) is True and v.has_visual(w.shaped(name, "r1", "empty")) is False
    assert v.dedupe_key(sr) == v.dedupe_key(dataclasses.replace(sr))
