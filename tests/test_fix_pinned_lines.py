"""Failing tests: a pinned line by category is found again when the number of categories changes (SAV-14).
Pure code; synthetic names."""
from __future__ import annotations

import pytest

from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import VisualSpec
from phase_b.flow.saved_views import _find, identity
from tests.fixtures import world4d_visuals as w
from tests.test_fix_from_ask_flow_shown import _card_of, _trend

DIM, MEASURE = "view.group", "view.total"


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def _chart(categories=2, *, kind="line", measure=MEASURE, dimension=DIM, run="r0", series=None):
    series = [f"{measure}__{i}" for i in range(categories)] if series is None else series
    return VisualSpec(kind=kind, run_ids=[run], title="t", subtitle="s", measure=measure, dimension=dimension,
                      series=series, priority=1)


def _card(*charts) -> AnswerCard:
    return AnswerCard(sub_question_id="sq_1", question_span="span", route="data", status="ok", narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id="r0", charts=list(charts))


def _saved(chart: VisualSpec, chart_kind=None) -> dict:
    return identity("charts", chart.model_dump(), chart_kind)


@pytest.mark.parametrize("now", [4, 2], ids=["one_more", "one_less"])
def test_a_line_by_category_is_found_with_another_number_of_categories(now):
    new = _chart(now)
    assert _find(_card(new), "charts", _saved(_chart(3))) is new


@pytest.mark.parametrize("change", [{"measure": "view.other"}, {"dimension": "view.else"}, {"run": "r1"}],
                         ids=["measure", "dimension", "plan"])
def test_another_measure_dimension_or_plan_is_not_found(change):
    want = _saved(_chart(2))
    assert _find(_card(_chart(2)), "charts", want) is not None                                  # control
    assert _find(_card(_chart(3, **change)), "charts", want) is None


def test_a_line_without_a_dimension_keeps_its_series():
    old = _chart(dimension=None, series=[MEASURE])
    new = _chart(dimension=None, series=[MEASURE, f"{MEASURE}__baseline"])
    assert _find(_card(old), "charts", _saved(old)) is old                                      # control
    assert _find(_card(new), "charts", _saved(old)) is None


def test_another_kind_with_a_dimension_keeps_its_series():
    want = _saved(_chart(2))
    assert _find(_card(_chart(3, kind="bar_grouped")), "charts", want) is None


def test_the_chosen_kind_of_a_line_by_category_is_kept():
    other = _chart(3, kind="stacked_bar", series=[MEASURE])
    new = _chart(3).model_copy(update={"alternatives": [other]})
    assert _find(_card(new), "charts", _saved(_chart(2), "stacked_bar")) == other


def test_too_many_categories_never_show_another_chart():
    others = [_chart(kind="bar_h", series=[MEASURE]), _chart(3, measure="view.other")]
    assert _find(_card(*others), "charts", _saved(_chart(2))) is None
    assert _find(_card(), "charts", _saved(_chart(2))) is None


@pytest.mark.parametrize("now", [4, 2], ids=["one_more", "one_less"])
def test_the_card_of_a_run_finds_the_pinned_trend(name, now, monkeypatch):
    before, = _card_of(monkeypatch, _trend(name, 3, 3)).charts
    card = _card_of(monkeypatch, _trend(name, 3, now))
    found = _find(card, "charts", identity("charts", before.model_dump(), None))
    assert found is not None and found.kind == "line" and found.dimension == w.W[name].dims[0]
    assert len(found.series) == now


def test_the_card_of_a_run_with_too_many_categories_has_no_chart_for_the_pin(name, monkeypatch):
    before, = _card_of(monkeypatch, _trend(name, 3, 2)).charts
    card = _card_of(monkeypatch, _trend(name, 3, 13))
    assert card.tables and _find(card, "charts", identity("charts", before.model_dump(), None)) is None
