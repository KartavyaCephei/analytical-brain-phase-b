"""LEV-29, decision of the owner (24 Dec 2026): a list that is shown completely also shows a total. The total is the
total query of the engine, never a sum of the rows. One test (or more) per rule. Company "shop"; the rows of the rule
tests are written by hand, the LEV-29 tests run on the real engine. Synthetic data only."""
from __future__ import annotations

import asyncio
import concurrent.futures
import copy
from decimal import Decimal
from types import SimpleNamespace

import pytest

from phase_b import config
from phase_b.contracts.ir import BenchmarkUse, Compare, Having, IRv1, Rank, Share
from phase_b.engine.hidden import Fewer
from phase_b.engine.unit_guard import GuardRefusal
from phase_b.flow import b10_shape, step_shape, turn
from phase_b.flow.b13_check import check_card
from phase_b.flow.facts import build_facts
from phase_b.flow.step_visuals import _Values
from phase_b.flow.visuals import build_card_visuals
from phase_b.index import policy
from tests import test_items_levels_rows as levels
from tests.fixtures import world4d_shape as w
from tests.fixtures.world4b_validate import ctx_of
from tests.test_items_levels_rows import (CUSTOMER, CUSTOMERS, LEVEL_DOWN, MARCH, REGION, SALES, Conversation, published,
                                          shop_doc, shop_plan)

pytest_plugins = ("tests.test_step4c_turn_e2e",)

ROWS = [{REGION: "North", CUSTOMERS: 4}, {REGION: "South", CUSTOMERS: 2}]
TOTAL = {CUSTOMERS: 5}                  # one customer ordered in both regions: the rows add up to 6
AVERAGE = "shop_orders2.order_value_avg"


def average_doc() -> dict:
    """The shop model of LEV-29 with one more measure: the average order value."""
    doc = shop_doc()
    (table,) = [d for d in doc["datasets"] if d["name"] == "shop_orders2"]
    (metric,) = [copy.deepcopy(m) for m in table["metrics"] if m["name"] == "order_value_total"]
    metric.update(name="order_value_avg", display_name="Average order value", description="Average value of an order",
                  expression={"sql": "AVG(order_value)"})
    metric["nonportable_extensions"][0]["data"] = {"additivity": "non_additive", "unit": "AUD",
                                                   "date": "shop_orders2.order_date"}
    table["metrics"].append(metric)
    (view,) = [v for v in doc["nonportable_extensions"][0]["data"]["views"] if v["name"] == "shopping"]
    view["measures"].append(AVERAGE)
    return doc


@pytest.fixture(scope="module")
def shop(pb_db):
    with published("shop", average_doc(), pb_db) as world:
        yield world


SPLIT = [{REGION: "North", CUSTOMER: "A1", CUSTOMERS: 1}, {REGION: "South", CUSTOMER: "A1", CUSTOMERS: 1}]


def ir_of(**kw) -> IRv1:
    return IRv1(view="shopping", **{"measures": [CUSTOMERS], "dimensions": [REGION], "time": MARCH, **kw})


def shaped(rows, *, total=None, ir=None, prior=0, truncated=False, source=None):
    ctx = ctx_of(shop_doc(), "store_owner")
    ir = ir or ir_of()
    source = source or w.FakeEngineSource(rows, grand_total=TOTAL if total is None else total, prior=prior)
    source.bind(ctx)
    run = w.run_for(ir, rows, truncated=truncated)
    return ctx, b10_shape.Shaper(ctx, source).shape(run, w.resolved_of(ir)), source


def assert_no_total(sr, source) -> None:
    assert sr.run.status == "ok" and sr.rows, sr.run
    assert sr.run.rows_meta.grand_total is None, sr.run.rows_meta
    assert "grand_total" not in source.calls, source.calls


# ================================================================ rule 1
@pytest.mark.parametrize("rows, ir", [
    (ROWS, ir_of()),
    (ROWS, ir_of(rank=Rank(by=CUSTOMERS, n=5))),
    (SPLIT, ir_of(dimensions=[REGION, CUSTOMER])),
], ids=["breakdown", "ranking", "two_splits"])
def test_rule1_a_complete_list_has_the_total_of_the_total_query(rows, ir):
    _, sr, source = shaped(rows, ir=ir)
    assert sr.run.rows_meta.grand_total == TOTAL and not sr.run.rows_meta.truncated
    assert source.calls.count("grand_total") == 1
    assert [a.purpose for a in sr.aux_runs] == ["grand_total"]


@pytest.mark.parametrize("rows, ir", [
    ([{CUSTOMERS: 5}], ir_of(dimensions=[])),
    ([{"bucket": "2025-03-01", REGION: "North", CUSTOMERS: 4}, {"bucket": "2025-03-01", REGION: "South", CUSTOMERS: 2}],
     ir_of(time_grain="month")),
    ([{**r, f"{CUSTOMERS}__baseline": 1} for r in ROWS], ir_of(compare=Compare(kind="previous_period"))),
    (ROWS, ir_of(having=[Having(measure=CUSTOMERS, op="gt", values=[1])])),
    (ROWS, ir_of(benchmark=BenchmarkUse(asked="target"))),
    ([{REGION: "North", f"a:{CUSTOMERS}": 4, f"b:{SALES}": 100}, {REGION: "South", f"a:{CUSTOMERS}": 2,
      f"b:{SALES}": 50}], ir_of()),
], ids=["single_number", "trend", "comparison", "having", "target_table", "joined_sides"])
def test_rule1_no_total_for_the_other_answers(rows, ir):
    _, sr, source = shaped(rows, ir=ir)
    assert_no_total(sr, source)


# ================================================================ rule 2
@pytest.mark.parametrize("rows, ir", [(ROWS[:1], ir_of()), (ROWS, ir_of(rank=Rank(by=CUSTOMERS, n=1)))],
                         ids=["one_row", "top_one"])
def test_rule2_one_row_has_no_total(rows, ir):
    _, sr, source = shaped(rows, ir=ir)
    assert len(sr.rows) == 1
    assert_no_total(sr, source)


# ================================================================ rule 3
def test_rule3_a_hidden_count_in_the_list_gives_no_total():
    rows = [*ROWS, {REGION: "West", CUSTOMERS: Fewer("fewer than 3")}]
    _, sr, source = shaped(rows)
    assert_no_total(sr, source)


def test_rule3_a_hidden_count_that_the_top_n_leaves_out_gives_no_total():
    rows = [*ROWS, {REGION: "West", CUSTOMERS: Fewer("fewer than 3")}]
    _, sr, source = shaped(rows, ir=ir_of(rank=Rank(by=CUSTOMERS, n=2)))
    assert [r[REGION] for r in sr.rows] == ["North", "South"]
    assert_no_total(sr, source)


def test_rule3_a_complete_share_list_with_a_hidden_count_has_no_total_of_any_measure():
    rows = [{REGION: "North", CUSTOMERS: 4, SALES: 100}, {REGION: "West", CUSTOMERS: Fewer("fewer than 3"), SALES: 50}]
    ir = ir_of(measures=[SALES, CUSTOMERS], share=Share(measure=SALES, by=REGION, remainder_row=False))
    _, sr, _ = shaped(rows, ir=ir, total={SALES: 150, CUSTOMERS: 5})
    assert not any(v is not None for v in (sr.run.rows_meta.grand_total or {}).values()), sr.run.rows_meta


def test_rule3_a_cut_list_stays_as_it_is():
    rows = [*ROWS, {REGION: "West", CUSTOMERS: Fewer("fewer than 3")}]
    _, sr, source = shaped(rows, truncated=True)
    assert sr.run.rows_meta.grand_total == TOTAL and source.calls.count("grand_total") == 1


# ================================================================ rules 4 and 5
class Failing(w.FakeEngineSource):
    def __init__(self, error: BaseException | None, rows):
        super().__init__(rows, grand_total={})
        self.error = error

    def grand_total(self, run, *, scope="filtered"):
        self.calls.append("grand_total")
        if self.error is not None:
            raise self.error
        self.total_error = "warehouse_query_failed"
        return {}


@pytest.mark.parametrize("ir", [ir_of(), ir_of(rank=Rank(by=SALES, n=5), measures=[SALES])], ids=["plain", "ranked"])
def test_rule4_two_units_in_the_total_leave_every_row_and_no_total(ir):
    rows = [{REGION: "North", ir.measures[0]: 4}, {REGION: "South", ir.measures[0]: 2}]
    _, sr, _ = shaped(rows, ir=ir, source=Failing(GuardRefusal("mixed_currency"), rows))
    assert (sr.run.status, len(sr.rows), sr.run.rows_meta.grand_total) == ("ok", 2, None)


@pytest.mark.parametrize("error, code", [(None, "warehouse_query_failed"), (RuntimeError("x"), "internal_error")],
                         ids=["failed_statement", "raised"])
def test_rule5_a_failed_total_query_leaves_the_list_and_is_traceable(error, code):
    _, sr, _ = shaped(ROWS, source=Failing(error, ROWS))
    assert (sr.run.status, len(sr.rows), sr.run.rows_meta.grand_total) == ("ok", 2, None)
    assert [(a.purpose, a.status, a.error_code) for a in sr.aux_runs] == [("grand_total", "error", code)]


def test_rule5_a_cancelled_turn_is_not_hidden():
    with pytest.raises(concurrent.futures.CancelledError):
        shaped(ROWS, source=Failing(concurrent.futures.CancelledError(), ROWS))


def test_rule5_the_limit_of_queries_leaves_the_list_without_a_total():
    cap = config.LIMITS.max_total_warehouse_statements_per_turn
    _, sr, source = shaped(ROWS, prior=cap)
    assert (sr.run.status, len(sr.rows), sr.run.rows_meta.grand_total) == ("ok", 2, None)
    assert source.statements == cap
    assert [(a.status, a.error_code) for a in sr.aux_runs] == [("error", "statement_cap_exceeded")]


def test_rule5_the_trace_says_that_a_total_failed(shop, keys, monkeypatch):
    spans = []

    class Sink(levels.ListTraceSink):
        def span(self, **fields):
            spans.append(fields)

    def fails(self, run, *, scope="filtered"):
        self.total_error = "warehouse_query_failed"
        return {}

    monkeypatch.setattr(levels, "ListTraceSink", Sink)
    monkeypatch.setattr(step_shape._GatewaySource, "grand_total", fails)
    talk = Conversation(shop, keys, "store_owner")
    talk.start("customers by region in March 2025", shop_plan(CUSTOMERS))
    assert talk.shaped[-1].run.rows_meta.grand_total is None
    assert [s.get("error_code") for s in spans if s["step"] == "total_failed"] == ["warehouse_query_failed"]


@pytest.mark.parametrize("error, prior", [(GuardRefusal("mixed_currency"), 0), (None, 0), (RuntimeError("x"), 0),
                                          (None, config.LIMITS.max_total_warehouse_statements_per_turn)],
                         ids=["two_units", "failed_statement", "raised", "query_limit"])
def test_rules4_and_5_the_rows_are_never_added_for_the_writer(error, prior):
    rows = [{REGION: "North", SALES: 1300}, {REGION: "South", SALES: 250}]
    source = Failing(error, rows)
    source.statements = prior
    if prior:                                   # the fake of the limit: the real counting of the base source
        source = w.FakeEngineSource(rows, grand_total={SALES: 1550}, prior=prior)
    ctx, sr, _ = shaped(rows, ir=ir_of(measures=[SALES]), source=source)
    facts = build_facts(policy.get_model(ctx.manifest), [sr], limit=100)
    assert facts and not [f for f in facts if f.kind in ("total", "share")], facts


# ================================================================ rule 6
def test_rule6_no_plan_of_a_card_is_shaped_before_every_plan_has_its_data():
    """The total query is made in shape: it cannot take the place of a data query of the same card."""
    async def run():
        dates = turn._CardDates(SimpleNamespace(fresh=None), [], 2)
        order = []

        def plan(name, wait):
            async def job(stamp):
                await asyncio.sleep(wait)
                order.append(f"data {name}")
                await stamp(None)
                order.append(f"shape {name}")
            return dates.plan(job)

        await asyncio.gather(plan("a", 0), plan("b", 0.05))
        return order

    assert asyncio.run(run())[:2] == ["data a", "data b"]


# ================================================================ rule 7 and the screens
def test_rule7_the_fact_of_the_total_is_the_total_of_the_query_in_the_text_of_the_measure():
    ctx, sr, _ = shaped(ROWS)
    facts = build_facts(policy.get_model(ctx.manifest), [sr], limit=100)
    assert [f.value for f in facts if f.kind == "total"] == [Decimal(5)], facts


def test_the_total_card_shows_the_total_and_not_the_first_row():
    ctx, sr, _ = shaped(ROWS)
    vis = build_card_visuals([sr], dispatch=SimpleNamespace(case=3))
    (card,) = [k for k in vis.kpi_cards if k.title.endswith("total")]
    assert _Values(ctx, {sr.run.run_id: sr}, 500).kpi(card).rows == [[5]]


def test_rule7_an_average_is_calculated_by_the_total_query_again(shop, keys):
    """North 1300 in 6 orders, South 250 in 2: the total is 1550 / 8 = 193.75, not the sum or the mean of 216.67 and
    125. The writer gets this number and the number check lets it pass."""
    talk = Conversation(shop, keys, "store_owner")
    card = talk.start("average order value by region in March 2025", shop_plan(AVERAGE))
    made = talk.shaped[-1]
    assert float(made.run.rows_meta.grand_total[AVERAGE]) == 193.75
    model = policy.get_model(shop.pub.manifest)
    assert [float(f.value) for f in build_facts(model, [made], limit=100) if f.kind == "total"] == [193.75]

    def passes(text):
        return check_card(text, [made], locale=model.tenant.locale, units={AVERAGE: "AUD"}, raw_id_dims=set(),
                          question_numbers=set()).ok

    assert passes("The average over all regions is 193.75.")
    assert not passes("The average over all regions is 341.67.")
    (total,) = [k for k in card.kpi_cards if k.title.endswith("total")]
    assert total.data.rows == [[193.75]]


def test_lev29_total_five_before_and_after_one_level_down_without_a_row_limit(shop, keys):
    talk = Conversation(shop, keys, "store_owner")
    first = talk.start("customers by region in March 2025", shop_plan(CUSTOMERS))
    assert [k.data.rows for k in first.kpi_cards if k.title.endswith("total")] == [[[5]]]     # one split: on the card
    card = talk.follow("one level down", LEVEL_DOWN)
    assert len(talk.shaped) == 2
    for made in talk.shaped:
        assert not made.run.rows_meta.truncated
        assert made.run.rows_meta.grand_total == TOTAL
        assert [a.purpose for a in made.aux_runs] == ["grand_total"]
    assert [t.grand_total for t in card.tables] == [TOTAL]                  # two splits: a table on the screen
