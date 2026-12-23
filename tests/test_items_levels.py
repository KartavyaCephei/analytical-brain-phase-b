"""Task 7, part 1: "one level down" — failing tests (company bank).

These tests check the new plan that ``followup.apply_edits`` / ``followup.sub_question`` makes for a
``level_down`` edit. They need no database: they run against the bank items model loaded with
``load_company("bank", None, items=True)`` and a context built from it.

Every test but the part-3 sanity check fails right now because ``level_down`` is not built:
``followup._apply_one`` raises ``EditRefused("level")`` for it (flow/followup.py), and
``apply_edits`` does not yet accept the context argument. Once step 7 is built, each test asserts the
plan that section 3.6 of the spec expects.

The requirement ID of each case is in its test docstring (LEV-20 … LEV-28).
"""
from __future__ import annotations

from datetime import date

import pytest

from phase_b.contracts.ir import Filter, Having, IRv1, Rank, TimeRange
from phase_b.contracts.plan import FollowUp, FollowUpEdit
from phase_b.flow import followup
from phase_b.flow.followup import EditRefused, Message
from tests.fixtures import helpers as h
from tests.fixtures import world4b_validate as w
from tests.fixtures.companies import load_company

AREA = "arrears"
MEASURE = "bank_locations.overdue_amount_total"
REGION = "bank_locations.region"
STATE = "bank_locations.state"
CITY = "bank_locations.city"

PERIOD = TimeRange(kind="absolute", start=date(2025, 3, 1), end=date(2025, 4, 1))


def context(change=None, role="treasury"):
    doc = load_company("bank", None, items=True).model
    if change:
        change(doc)
    return w.ctx_of(doc, role)


def bank_plan(dimensions=(), filters=(), order_by=(), limit=None, time=None, **kw):
    """A bank plan: overdue amount by the given dimensions of the arrears area."""
    return IRv1(
        view=AREA,
        measures=[MEASURE],
        dimensions=list(dimensions),
        filters=list(filters),
        order_by=list(order_by),
        limit=limit,
        time=time,
        **kw,
    )


def level_down() -> FollowUpEdit:
    return FollowUpEdit(op="level_down")


def replace_filter_region_eq_seeland() -> FollowUpEdit:
    return FollowUpEdit(
        op="replace_filter",
        filter=Filter(member=REGION, op="eq", values=["Seeland"]),
    )


def set_grouping(dims) -> FollowUpEdit:
    return FollowUpEdit(op="set_grouping", dimensions=list(dims))


def make_card(label: str, plan: IRv1) -> dict:
    return {
        "sub_question_id": label,
        "route": "data",
        "status": "ok",
        "label": label,
        "base": plan.model_dump(mode="json"),
        "irs": [plan.model_dump(mode="json")],
        "runs": [],
    }


def turns_for(*cards) -> list[dict]:
    """One turn whose `cards` list holds all cards of the earlier turn (as sub_question reads it)."""
    return [{"cards": list(cards)}]


def follow_up(edits: list[FollowUpEdit]) -> FollowUp:
    return FollowUp(edits=edits, card=None)


# ------------------------------------------------------------------ helpers used by more than one test

@pytest.fixture
def ctx():
    return context()


def block_state(doc):
    h.tenant(doc)["roles"].append(
        {"name": "x", "access_scope": "all_rows", "column_blocks": ["bank_locations.state"]}
    )


def block_city(doc):
    h.tenant(doc)["roles"].append(
        {"name": "xc", "access_scope": "all_rows", "column_blocks": ["bank_locations.city"]}
    )


# ------------------------------------------------------------------ LEV-23: next level

_LEV23 = [
    pytest.param((REGION,), [], [level_down()], [REGION, STATE], [], id="by-region"),
    pytest.param((STATE,), [], [level_down()], [STATE, CITY], [], id="by-state"),
    pytest.param(
        (REGION,), [], [replace_filter_region_eq_seeland(), level_down()],
        [STATE], [Filter(member=REGION, op="eq", values=["Seeland"])],
        id="by-region-filter-seeland",
    ),
    pytest.param(
        (), [Filter(member=REGION, op="in", values=["Seeland", "Bergland"])],
        [level_down()], [REGION, STATE], [Filter(member=REGION, op="in", values=["Seeland", "Bergland"])],
        id="no-grouping-filter-region-in",
    ),
    pytest.param((REGION,), [], [level_down(), level_down()], [REGION, STATE, CITY], [], id="by-region-two-level-downs"),
]


@pytest.mark.parametrize("plan_dims,plan_filters,edits,expected_dims,expected_filters", _LEV23)
def test_lev23_level_down_adds_next_level(ctx, plan_dims, plan_filters, edits, expected_dims, expected_filters):
    """LEV-23 / LEV-28: one level down groups by the dimensions up to and including the current level,
    then the next level; filters stay; Springfield appears in two states (LEV-30)."""
    plan = bank_plan(dimensions=plan_dims, filters=plan_filters, time=PERIOD)
    result = followup.apply_edits(plan, edits, ctx)
    assert result.measures == [MEASURE], result
    assert result.dimensions == expected_dims, result
    assert result.filters == expected_filters, result
    assert result.time == PERIOD, result


# ------------------------------------------------------------------ LEV-20: current level, a level hidden

def test_lev20_state_hidden_region_city(ctx):
    """LEV-20: with state blocked, level_down groups by region and city (state is nowhere)."""
    result = followup.apply_edits(
        bank_plan(dimensions=(REGION,)), [level_down()], context(change=block_state, role="x")
    )
    assert result.dimensions == [REGION, CITY], result
    assert STATE not in result.dimensions, result


# ------------------------------------------------------------------ LEV-21: no current level

def test_lev21_no_current_level(ctx):
    """LEV-21: total only has no current level -> Q_FULL -> None.

    The plan by region with level_down should give a card (region -> state); today it returns None
    instead of the expected card, so the test fails today. The total-only case returns None both
    today and after the build (spec-correct).
    """
    region_card = followup.sub_question(
        "one level down", follow_up([level_down()]),
        turns_for(make_card("by region", bank_plan(dimensions=(REGION,)))), ctx,
    )
    assert region_card is not None, region_card          # fails today: None instead of the card
    total_card = followup.sub_question(
        "one level down", follow_up([level_down()]),
        turns_for(make_card("total", bank_plan(dimensions=()))), ctx,
    )
    assert total_card is None, total_card                  # spec: Q_FULL -> None


# ------------------------------------------------------------------ LEV-22: no next level

_LEV22 = [
    pytest.param((CITY,), None, "treasury", id="by-city"),
    pytest.param((STATE,), block_city, "xc", id="by-state-city-blocked"),
]


@pytest.mark.parametrize("plan_dims,change,role", _LEV22)
def test_lev22_no_next_level(ctx, plan_dims, change, role):
    """LEV-22: by city (last level), or by state with city blocked ->
    Message("There is no lower level."), no statement."""
    result = followup.sub_question(
        "one level down", follow_up([level_down()]),
        turns_for(make_card("by city/state", bank_plan(dimensions=plan_dims))),
        context(change=change, role=role),
    )
    assert result == Message("There is no lower level."), result


# ------------------------------------------------------------------ LEV-24: what stays, what is refused

_LEV24 = [
    pytest.param(
        (REGION,), [], [(MEASURE, "desc")], [level_down()],
        [REGION, STATE], [(MEASURE, "desc")], [], id="order-by-measure-stays",
    ),
    pytest.param(
        (REGION,), [], [(REGION, "asc")],
        [replace_filter_region_eq_seeland(), level_down()],
        [STATE], [], [Filter(member=REGION, op="eq", values=["Seeland"])],
        id="order-by-region-removed",
    ),
]


@pytest.mark.parametrize("plan_dims,plan_filters,plan_order,edits,expected_dims,expected_order,expected_filters", _LEV24)
def test_lev24_period_measures_stay_order(
    ctx, plan_dims, plan_filters, plan_order, edits, expected_dims, expected_order, expected_filters
):
    """LEV-24: period, time grain and measures stay; an order on a dimension that leaves the
    grouping is removed."""
    plan = bank_plan(
        dimensions=plan_dims, filters=plan_filters, order_by=plan_order, time=PERIOD,
    )
    result = followup.apply_edits(plan, edits, ctx)
    assert result.dimensions == expected_dims, result
    assert result.order_by == expected_order, result
    assert result.filters == expected_filters, result
    assert result.time == PERIOD, result
    assert result.measures == [MEASURE], result


# ------------------------------------------------------------------ LEV-25: refused

_LEV25 = [
    pytest.param(dict(rank=Rank(by=MEASURE, n=1)), id="rank"),
    pytest.param(dict(having=[Having(measure=MEASURE, op="gte", values=[100])]), id="having"),
    pytest.param(dict(order_by=[(MEASURE, "desc")], limit=1), id="order-with-limit"),
]


@pytest.mark.parametrize("plan_kw", _LEV25)
def test_lev25_refused(ctx, plan_kw):
    """LEV-25: a plan with a rank, a having, or an order with a limit is refused with
    EditRefused("rank_or_share"), as set_grouping does."""
    plan = bank_plan(dimensions=(REGION,), **plan_kw)
    with pytest.raises(EditRefused) as exc:
        followup.apply_edits(plan, [level_down()], ctx)
    assert exc.value.args[0] == "rank_or_share", exc.value.args[0]


# ------------------------------------------------------------------ LEV-26: two lists -> clarify

def test_lev26_two_lists_offer_choice(ctx):
    """LEV-26: a model with a second list (region, city); by region; level_down ->
    clarify card "Which level do you want to see?" with options "State" ([REGION, STATE]) and
    "City" ([REGION, CITY]). Option names are the model display names ("State", "City")."""

    def add_region_city_list(doc):
        doc["nonportable_extensions"][0]["data"]["levels"].append(
            {"name": "bank_geo_city", "kind": "geography", "members": [REGION, CITY]}
        )

    result = followup.sub_question(
        "one level down", follow_up([level_down()]),
        turns_for(make_card("by region", bank_plan(dimensions=(REGION,)))),
        context(change=add_region_city_list, role="treasury"),
    )
    assert result.route == "clarify", result
    assert result.clarify_question == "Which level do you want to see?", result
    opts = result.clarify_options
    assert [o.label for o in opts] == ["State", "City"], [o.label for o in opts]
    assert [o.ir_patch["dimensions"] for o in opts] == [[REGION, STATE], [REGION, CITY]], result


# ------------------------------------------------------------------ LEV-27: several earlier cards

def test_lev27_several_earlier_cards(ctx):
    """LEV-27: two cards of one turn, by region and by state ->
    clarify card Q_WHICH with two options of dimensions [REGION, STATE] and [STATE, CITY]."""
    result = followup.sub_question(
        "one level down", follow_up([level_down()]),
        turns_for(
            make_card("Overdue amount by region", bank_plan(dimensions=(REGION,))),
            make_card("Overdue amount by state", bank_plan(dimensions=(STATE,))),
        ),
        ctx,
    )
    assert result.route == "clarify", result
    assert result.clarify_question == followup.Q_WHICH, result
    opts = result.clarify_options
    assert [o.label for o in opts] == ["Overdue amount by region", "Overdue amount by state"], [o.label for o in opts]
    assert [o.ir_patch["dimensions"] for o in opts] == [[REGION, STATE], [STATE, CITY]], result


# ------------------------------------------------------------------ part 3: the turn form is right (passes today)

def test_set_grouping_form_is_right(ctx):
    """The turn form is right: a region card grouped by [STATE] via set_grouping yields a data card."""
    result = followup.sub_question(
        "regroup by state", follow_up([set_grouping([STATE])]),
        turns_for(make_card("by region", bank_plan(dimensions=(REGION,)))), ctx,
    )
    assert result is not None
    assert result.route == "data", result
    assert result.query_plans[0].dimensions == [STATE], result
