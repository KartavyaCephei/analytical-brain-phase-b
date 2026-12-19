"""Step 4d, CardVisualsStep adapter (phase_b/flow/step_visuals.py). Pure code, no database.
Synthetic names only (spec 0.1). Reuses the fake shaped runs of world4d_visuals."""
from __future__ import annotations

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.response import AnswerCard
from phase_b.flow.steps import CardVisualsStep
from tests.fixtures import world4d_visuals as w

CAP_CHARTS = LIMITS.max_charts_per_card


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def _card() -> AnswerCard:
    return AnswerCard(sub_question_id="sq_4d", question_span="span of card", route="data", status="ok",
                      narrative="kept text", narrative_notice="kept notice", how_made=None,
                      verdict_target_id="r0", follow_ups=["f1"], partial=True, side_status={0: "ok"})


def _step():
    from phase_b.flow.step_visuals import DefaultCardVisualsStep
    return DefaultCardVisualsStep()


def _build(card, runs):
    return _step().build(None, card, {r.run.run_id: r for r in runs})


def test_is_card_visuals_step():
    assert isinstance(_step(), CardVisualsStep)


def test_empty_mapping_returns_card_with_empty_visuals():
    card = _card()
    out = _step().build(None, card, {})
    assert (out.kpi_cards, out.charts, out.tables, out.overflow_tables) == ([], [], [], [])
    assert out == card


def test_empty_shaped_run_gives_no_visual(name):
    out = _build(_card(), [w.shaped(name, "r0", "empty")])
    assert (out.kpi_cards, out.charts, out.tables, out.overflow_tables) == ([], [], [], [])


def test_scalar_run_gives_kpi_card(name):
    out = _build(_card(), [w.shaped(name, "r0", "scalar")])
    assert len(out.kpi_cards) == 1 and out.kpi_cards[0].run_ids == ["r0"]
    assert out.charts == []


def test_breakdown_gives_chart(name):
    out = _build(_card(), [w.shaped(name, "r0", "category_breakdown")])
    assert len(out.charts) == 1 and out.charts[0].run_ids == ["r0"]


def test_table_shapes_give_tables(name):
    out = _build(_card(), [w.shaped(name, "r0", "multi_dim_matrix"), w.shaped(name, "r1", "value_list", di=(2,))])
    assert [t.run_id for t in out.tables] == ["r0", "r1"]
    assert out.charts == []


def test_overflow_beyond_cap(name):
    runs = [w.shaped(name, f"r{i}", "category_breakdown", di=(i,)) for i in range(CAP_CHARTS + 2)]
    out = _build(_card(), runs)
    assert len(out.charts) == CAP_CHARTS
    assert len(out.overflow_tables) == 2


def test_run_order_follows_mapping_order(name):
    runs = [w.shaped(name, f"r{i}", "multi_dim_matrix", di=(i, i + 1)) for i in range(3)]
    out = _build(_card(), list(reversed(runs)))
    assert [t.run_id for t in out.tables] == ["r2", "r1", "r0"]


def test_cross_view_combined_run_gets_derived_cards(name):
    run = w.shaped(name, "r0", "scalar", derived={"diff": 4.0, "pct_diff": 0.5}, purpose="cross_view_side")
    out = _build(_card(), [run])
    assert len(out.kpi_cards) == 3            # the value and one card per derived op
    assert {s for k in out.kpi_cards for s in k.series} >= {w.derived_key("diff", run.run.ir.measures[0])}


def test_input_card_unchanged_and_other_fields_kept(name):
    card = _card()
    before = card.model_copy(deep=True)
    out = _build(card, [w.shaped(name, "r0", "scalar")])
    assert card == before and card.kpi_cards == []
    assert out is not card and out.kpi_cards
    keep = {"sub_question_id", "question_span", "route", "status", "narrative", "narrative_notice",
            "how_made", "verdict_target_id", "follow_ups", "partial", "side_status"}
    assert out.model_dump(include=keep) == card.model_dump(include=keep)
