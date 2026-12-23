"""Onboarding items, block D, step 10: business rules that calculate (RUL-1 to RUL-39, SHR-4, SHR-5).

Data: tests/fixtures/rules_world (customers K1 to K6 of the spec, D.3, and one month for each other question). The
expected numbers are written by hand. `today` is 10 December 2025. No LLM. Cube only compiles.

The texts for the user are read from `EngineResult.notice` (a refusal) and `EngineResult.notes` (texts on the card).

What a T-SQL test proves (D.7): Cube compiles, the text passes SEC-3 and the gateway guard, and the part that we write
equals the hand-written text. No T-SQL number is calculated."""
from __future__ import annotations

import asyncio
import dataclasses
import re
from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace

import pytest

from phase_b import config
from phase_b.contracts.ir import BenchmarkUse, Compare, Filter, Having, IRv1, RuleUse, Share, TimeRange
from phase_b.contracts.pack import ContextPack
from phase_b.contracts.plan import FollowUp, FollowUpEdit
from phase_b.engine import capabilities as cap
from phase_b.engine import rls
from phase_b.engine.base import CompiledQuery
from phase_b.engine.crossview import _renumber, run_crossview
from phase_b.engine.cube import translate
from phase_b.engine.cube.bind import gateway_form
from phase_b.engine.cube.process import CubeProcess
from phase_b.engine.period_sides import split_compare
from phase_b.engine.sql_checks import SqlCheckRefusal, check_policy_sql
from phase_b.flow import b4_plan, followup, turn
from phase_b.flow import b7_validate as b7
from phase_b.flow.b6_resolve import ResolvedCompare
from phase_b.flow.b10_shape import Shaper
from phase_b.flow.step_shape import _GatewaySource
from phase_b.gateway.guard import add_row_limit
from phase_b.index import policy
from phase_b.s1 import item_checks
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import LoadItem, _rows, load
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures import companies
from tests.fixtures import helpers as h
from tests.fixtures import world4b_validate as w4b
from tests.fixtures import world4d_shape as w4d
from tests.step3b_common import ctx, engine_for, new_tenant, ref, user

RUN = asyncio.run
TODAY = date(2025, 12, 10)
FOLDER = h.FIXTURES_DIR / "rules_world"
O = "r_orders."
CUSTOMERS, ORDERS, VALUE = O + "customer_count", O + "order_count", O + "value_total"
CUSTOMER, REGION, STATUS, CHANNEL = O + "customer_ref", O + "region", O + "status_word", O + "channel"
CANCELLED = Filter(member=STATUS, op="eq", values=["Cancelled"])
GENERAL = "This question is not supported yet."


def period(start: tuple, end: tuple, column: str | None = None) -> TimeRange:
    """[start, end), as (month, day) of 2025, or (year, month, day)."""
    a, b = (date(*x) if len(x) == 3 else date(2025, *x) for x in (start, end))
    return TimeRange(kind="absolute", start=a, end=b, time_dim=column and O + column)


NOVEMBER, OCTOBER = period((11, 1), (12, 1)), period((10, 1), (11, 1))
SEPTEMBER, MARCH = period((9, 1), (10, 1)), period((3, 1), (4, 1))


def question(measure: str = CUSTOMERS, rule: str | None = "active customers", keep: str = "yes", **kw) -> IRv1:
    rules = [RuleUse(name=rule, keep=keep)] if rule else []
    return IRv1(**{"view": "orders", "measures": [measure], "time": NOVEMBER, "rules": rules, **kw})


# ================================================================ the world
def model() -> dict:
    return h.read_doc(FOLDER / "model.yaml")


def cephei(doc: dict) -> dict:
    return h.ext_data(doc)


@pytest.fixture(scope="module")
def dsn():
    companies.add_company("rules_world", FOLDER)
    try:
        with companies.warehouse("rules_world", config.ADMIN_DSN) as reader:
            yield reader
    finally:
        companies._outside.pop("rules_world")


@pytest.fixture(scope="module")
def world(dsn, pb_db):
    """ask(ir, role=..., doc=...): the result of one question in the engine; compile(ir, ...): its SQL."""
    with CubeProcess(dsn) as process:
        engine, runner = engine_for(process, dsn, pb_db)
        tenants: list[tuple[dict, str]] = []

        def tenant_of(doc: dict | None) -> str:
            doc = doc or model()
            found = next((t for d, t in tenants if d == doc), None)
            if found is None:
                found = new_tenant()
                engine.register(found, 1, doc)
                tenants.append((doc, found))
            return found

        def ask(ir, role="manager", doc=None):
            t = tenant_of(doc)
            return RUN(engine.run(ir, user(t, role), ctx(t), today=TODAY))

        def compile_(ir, role="manager", doc=None):
            t = tenant_of(doc)
            return engine.compile(ir, user(t, role), ctx(t), today=TODAY)

        try:
            yield SimpleNamespace(engine=engine, ask=ask, compile=compile_, tenant_of=tenant_of)
        finally:
            runner.close()


def rows(res, *columns: str) -> set[tuple]:
    """The rows in the order of `columns`. A hidden column in the result fails here (RUL-31)."""
    assert (res.status, res.error_code) in (("ok", None), ("empty", None)), (res.status, res.error_code)
    assert not res.rows or sorted(res.columns) == sorted(columns)
    at = [res.columns.index(c) for c in columns] if res.rows else []

    def plain(v):
        return v.date() if hasattr(v, "date") else v if isinstance(v, (str, date)) or v is None else float(v)
    out = [tuple(plain(r[i]) for i in at) for r in res.rows]
    assert len(set(out)) == len(out)
    return set(out)


def number(res) -> float | None:
    (value,), = rows(res, *res.columns[:1])
    return value


def refused(res, code: str, text: str) -> None:
    assert (res.status, res.error_code) == ("not_covered", code)
    assert res.notice == text and not res.rows


# ================================================================ the fixture tells the wrong builds apart
_NOV = "order_date >= '2025-11-01' AND order_date < '2025-12-01'"
_CANC = "status_word = 'Cancelled'"


def _sql(kept: str, rows_: str = _CANC, what: str = "COUNT(DISTINCT customer_ref)") -> str:
    return f"SELECT {what} FROM wh_r.r_orders WHERE {_NOV} AND {rows_} AND customer_ref IN ({kept})"


def _kept(where: str = _NOV, having: str = "COUNT(*) >= 3", group: str = "customer_ref") -> str:
    return f"SELECT customer_ref FROM wh_r.r_orders WHERE {where} GROUP BY {group} HAVING {having}"


@pytest.mark.parametrize("sql, expected", [
    (_sql(_kept()), 3),
    (_sql(_kept(f"{_NOV} AND {_CANC}")), 1), (_sql("SELECT customer_ref FROM wh_r.r_orders"), 5),
    (_sql(_kept(), "status_code = 'C'"), 2), (_sql(_kept("TRUE")), 4), (_sql(_kept(having="COUNT(*) > 3")), 0),
    (_sql(_kept(), what="COUNT(*)"), 6), (_sql(_kept(f"{_NOV} AND region = 'North'")) + " AND region = 'North'", 0),
    (_sql(_kept(f"{_NOV} AND region = 'South'")) + " AND region = 'South'", 1),
], ids=["right", "filter_before_the_rule", "no_rule", "one_stored_code", "rule_on_all_time", "more_than", "rows_counted",
        "rule_per_region_north", "rule_per_region_south"])
def test_each_wrong_build_gives_another_number(dsn, sql, expected):
    """D.3: the data itself (hand-written SQL, no product code)."""
    assert ref(dsn, sql) == [(expected,)]


def test_the_model_loads(dsn):
    """GEN-1."""
    assert load(model(), ReadOnlyRunner(dsn, budget=500)).items


# ================================================================ the numbers of D.3
@pytest.mark.parametrize("ir, expected", [
    (question(), 4),
    (question(filters=[CANCELLED]), 3),
    (question(ORDERS, filters=[CANCELLED]), 6),
    (question(keep="no"), 2),
    (question(rule="rare guests"), 2),
    (question(rule="rare guests", keep="no"), 4),
    (question(rule=" Active  CUSTOMERS"), 4),
], ids=["active", "with_cancelled_orders", "cancelled_orders", "not_active", "at_most", "not_at_most", "name_form"])
def test_the_total_in_november(world, ir, expected):
    """RUL-1 RUL-2 RUL-5 RUL-15 RUL-18 REL-1 SHR-6."""
    assert number(world.ask(ir)) == expected


@pytest.mark.parametrize("measure, north, south", [(CUSTOMERS, 2, 2), (ORDERS, 2, 4)])
def test_by_region_the_rule_is_on_the_whole_customer(world, measure, north, south):
    """RUL-2 RUL-19 REL-2: the regions of the customers add up to 4, the total is 3."""
    res = world.ask(question(measure, dimensions=[REGION], filters=[CANCELLED]))
    assert rows(res, REGION, measure) == {("North", north), ("South", south)}


def test_a_trend_evaluates_each_month_alone(world):
    """RUL-11: K3 has 3 orders in the two months together, and is active in none."""
    res = world.ask(question(time=period((10, 1), (12, 1)), time_grain="month"))
    assert rows(res, O + "order_date", CUSTOMERS) == {(date(2025, 11, 1), 4)}
    assert "Only complete periods are shown." not in res.notes


@pytest.mark.parametrize("time", [period((9, 17), (12, 1)), period((11, 1), (2026, 1, 1))],
                         ids=["cut_at_the_start", "open_december"])
def test_a_trend_leaves_out_periods_that_are_not_complete(world, time):
    """RUL-11 RUL-T4. Wrong build: December with K1. (September from the 17th has nobody with 3 orders.)"""
    res = world.ask(question(time=time, time_grain="month"))
    assert rows(res, O + "order_date", CUSTOMERS) == {(date(2025, 11, 1), 4)}
    assert "Only complete periods are shown." in res.notes


@pytest.mark.parametrize("filters, expected", [([], 1), ([CANCELLED], 0)], ids=["active", "with_cancelled_orders"])
def test_the_row_rights_enter_the_rule(world, filters, expected):
    """RUL-4 RUL-37: the user sees North only: K4."""
    res = world.ask(question(filters=filters), role="north")
    assert number(res) == expected
    assert not any("rights" in n or "South" in n for n in res.notes)


# ================================================================ the rule query and the question query
@pytest.mark.parametrize("filters, expected", [([], 1), ([Filter(member=CHANNEL, op="eq", values=["phone"])], 1)],
                         ids=["fixed_filter", "question_replaces_it"])
def test_the_fixed_filter_of_the_area_enters_the_rule(world, filters, expected):
    """RUL-3: only P2 has 3 web orders in June. Wrong builds: no fixed filter 4, the filter of the question 2."""
    assert number(world.ask(question(view="web_orders", time=period((6, 1), (7, 1)), filters=filters))) == expected


def test_the_rule_uses_its_own_date(world):
    """RUL-14 REL-5: active by order date in September (Q2, Q3), with a delivery in September: Q2. Wrong builds: the rule
    by delivery date 2, no rule 4, the question by order date 2."""
    assert number(world.ask(question(time=period((9, 1), (10, 1), "delivery_date")))) == 1


@pytest.mark.parametrize("ir", [question(rule="rare guests"), question(keep="no")], ids=["at_most", "not_active"])
def test_a_customer_without_rows_for_the_rule_has_the_value_0(world, ir):
    """RUL-6 RUL-8: Q1, Q4 and Q5 have deliveries in September and no order. Wrong build (inner join): 0."""
    res = world.ask(ir.model_copy(update={"time": period((9, 1), (10, 1), "delivery_date")}))
    assert number(res) == 3


def test_a_blank_sum_counts_as_0(world):
    """RUL-6: Z2 has one order without a value; Z1 has 300."""
    assert number(world.ask(question(rule="small spenders", time=MARCH))) == 1


def test_a_blank_customer_is_never_counted(world):
    """RUL-7 RUL-T2: three orders in March have no customer."""
    res = world.ask(question(ORDERS, time=MARCH))
    assert number(res) == 3 and "Rows without Customer are not counted." in res.notes
    assert "Rows without Customer are not counted." not in world.ask(question(ORDERS)).notes


def test_order_limit_and_group_filter_come_after_the_rule(world):
    """RUL-20. Without the rule North has 5 cancelled orders and South 4."""
    first = question(ORDERS, dimensions=[REGION], filters=[CANCELLED], order_by=[(ORDERS, "desc")], limit=1)
    assert rows(world.ask(first), REGION, ORDERS) == {("South", 4)}
    over_3 = first.model_copy(update={"limit": None, "having": [Having(measure=ORDERS, op="gt", values=[3])]})
    assert rows(world.ask(over_3), REGION, ORDERS) == {("South", 4)}


def test_the_currency_is_checked_on_the_kept_rows(world):
    """RUL-26: K6 has another currency and is not active."""
    assert number(world.ask(question(VALUE))) == 231
    res = world.ask(question(VALUE, keep="no"))
    assert (res.status, res.error_code, res.rows) == ("not_covered", "mixed_currency", [])


def test_the_currency_of_the_rule_itself_is_checked(world):
    """RUL-25 D.11: in November the value of the rule is in two currencies (K6), in March in one."""
    res = world.ask(question(rule="small spenders"))
    assert (res.status, res.error_code, res.rows) == ("not_covered", "mixed_currency", [])
    kept = question(rule="small spenders", filters=[Filter(member=CUSTOMER, op="neq", values=["K6"])])
    assert world.ask(kept).error_code == "mixed_currency"               # the filter does not enter the rule
    assert world.ask(question(rule="small spenders", time=MARCH)).status == "ok"


@pytest.mark.parametrize("measure, expected", [(CUSTOMERS, 0), (ORDERS, 0), (VALUE, None)])
def test_a_total_over_nobody(world, measure, expected):
    """D.11: a count is 0, never blank; a sum stays blank."""
    assert number(world.ask(question(measure, rule="giant accounts"))) == expected


def test_a_number_of_a_table_that_repeats_per_customer_is_refused(world):
    """RUL-15 (b): the values of the customers may be added only when a row belongs to one customer."""
    doc = model()
    towns = {"name": "r_towns", "source": {"kind": "table", "identifier": ["wh_r", "r_towns"]}, "primary_key": ["town"],
             "fields": [{"name": "town", "expression": {"sql": "town"}, "datatype": "String"}],
             "metrics": [{"name": "people", "expression": {"sql": "SUM(people)"}, "datatype": "Integer",
                          "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"additivity": "additive"}}]}],
             "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {
                 "ident": {"parts": ["wh_r", "r_towns"]}, "grain_keys": ["town"]}}]}
    doc["datasets"].append(towns)
    doc["relationships"] = [{"name": "order_town", "from": "r_orders", "to": "r_towns", "from_columns": ["region"],
                             "to_columns": ["town"]}]
    h.views(doc)[0]["datasets"].append("r_towns")
    h.views(doc)[0]["measures"].append("r_towns.people")
    refused(world.ask(question("r_towns.people"), doc=doc), "rule_measure_not_counted", NOT_COUNTED)


def test_no_group_left_is_an_empty_result(world):
    """RUL-29 RUL-31: the marker row is removed."""
    res = world.ask(question(rule="giant accounts", dimensions=[REGION]))
    assert (res.status, res.error_code, res.rows) == ("empty", None, [])


def test_a_fiscal_quarter_is_the_period_of_the_rule(world):
    """RUL-13: the year starts in February, so August to October is one quarter: Q1, Q2, Q3 and Q5 have 3 orders."""
    doc = model()
    cephei(doc)["tenant"]["calendar"].update(type="fiscal_month", fiscal_year_start_month=2)
    ir = question(rule="steady shoppers", time=period((8, 1), (11, 1)))
    assert number(world.ask(ir, doc=doc)) == 4
    text = ('The rule "steady shoppers" is counted per quarter. Ask for one complete quarter, or ask for the numbers by '
            "quarter.")
    refused(world.ask(ir), "rule_period_not_complete", text)                             # the calendar year
    refused(world.ask(ir.model_copy(update={"time": period((7, 1), (10, 1))}), doc=doc), "rule_period_not_complete", text)


# ================================================================ comparisons
def _compare(world, ir: IRv1, compare: Compare, periods: tuple):
    dates = [(p.start, p.end) for p in periods]
    sides, combine = split_compare(ir.model_copy(update={"compare": compare}),
                                   ResolvedCompare(compare.kind, compare.compare_mode, *dates))
    t = world.tenant_of(None)
    return RUN(run_crossview(world.engine, sides, combine, user(t, "manager"), ctx(t), today=TODAY, card=True,
                             by_position=True))


def test_two_periods_each_with_their_own_rule(world):
    """RUL-21: November 4, September 2 (Q2 in North, Q3 in South)."""
    asked = Compare(kind="arbitrary_periods", period_a=NOVEMBER, period_b=SEPTEMBER)
    total = _compare(world, question(), asked, (NOVEMBER, SEPTEMBER))
    assert (total.status, total.error_code) == ("ok", None)
    assert [float(total.side_totals[i][CUSTOMERS]) for i in (0, 1)] == [4, 2]
    split = _compare(world, question(dimensions=[REGION]), asked, (NOVEMBER, SEPTEMBER))
    assert (split.status, split.error_code) == ("ok", None)
    at = [split.columns.index(c) for c in (REGION, f"a:{CUSTOMERS}", f"b:{CUSTOMERS}")]
    assert {tuple(r[i] for i in at) for r in split.rows} == {("North", 3, 1), ("South", 3, 1)}


def test_a_compared_period_must_be_complete(world):
    """RUL-21 RUL-12."""
    half = period((9, 1), (9, 16))
    res = _compare(world, question(), Compare(kind="arbitrary_periods", period_a=NOVEMBER, period_b=half), (NOVEMBER, half))
    assert (res.status, res.error_code) == ("not_covered", "rule_period_not_complete")


def test_two_segments_are_compared_after_the_rule(world):
    """RUL-21: orders of active customers in North: 2 cancelled, 4 delivered."""
    delivered = Filter(member=STATUS, op="eq", values=["Delivered"])
    res = _compare(world, question(ORDERS, filters=[Filter(member=REGION, op="eq", values=["North"])]),
                   Compare(kind="segments", filter_left=[CANCELLED], filter_right=[delivered]), (NOVEMBER, NOVEMBER))
    assert (res.status, res.error_code) == ("ok", None)
    assert [float(res.side_totals[i][ORDERS]) for i in (0, 1)] == [2, 4]


# ================================================================ refusals, with the full text
PERIOD_TEXT = 'The rule "active customers" is counted per month. Ask for one complete month, or ask for the numbers by month.'


@pytest.mark.parametrize("kw", [
    dict(time=period((9, 1), (12, 1))), dict(time=period((11, 1), (11, 16))), dict(time=period((12, 1), (2026, 1, 1))),
    dict(time=TimeRange(kind="all_time")), dict(time=period((10, 1), (12, 1)), time_grain="week"),
    dict(time=TimeRange(kind="relative", unit="month", n=1, anchor="to_date")),
], ids=["three_months", "half_a_month", "open_december", "all_time", "another_grain", "month_to_date"])
def test_the_period_must_be_one_complete_period_of_the_rule(world, kw):
    """RUL-10 RUL-12. The nearest allowed case is November, and a trend by month."""
    refused(world.ask(question(**kw)), "rule_period_not_complete", PERIOD_TEXT)


NOT_COUNTED = 'This number cannot be calculated together with the rule "active customers".'


@pytest.mark.parametrize("measure", [O + "value_average", O + "ticket_count"], ids=["average", "count_of_something_else"])
def test_a_number_that_cannot_come_from_customers_is_refused(world, measure):
    """RUL-15."""
    refused(world.ask(question(measure)), "rule_measure_not_counted", NOT_COUNTED)


def _without_count(doc: dict) -> dict:
    ds = h.dataset(doc, "r_orders")
    ds["metrics"] = [m for m in ds["metrics"] if m["name"] != "customer_count"]
    for v in h.views(doc):
        v["measures"] = [m for m in v["measures"] if m != CUSTOMERS]
    return doc


def test_the_model_needs_a_count_of_the_entity(world):
    """RUL-16: a count of distinct things is asked, and the area has no count of the customers."""
    refused(world.ask(question(O + "ticket_count"), doc=_without_count(model())), "rule_count_measure_missing",
            'The data has no approved count for the rule "active customers", so it cannot be counted.')


def test_a_rule_of_another_area_is_refused(world):
    """RUL-17: the area "counter" has no customers."""
    refused(world.ask(question(ORDERS, view="counter")), "rule_not_in_area",
            'The rule "active customers" cannot be used for this part of the data.')


def test_an_unknown_and_a_hidden_rule_give_the_general_sentence(world):
    """SHR-5 GEN-6, in the engine too."""
    unknown = world.ask(question(ORDERS, rule="other rule"))
    hidden = world.ask(question(ORDERS), role="no_customer")
    refused(unknown, "deferred_feature", GENERAL)
    refused(hidden, "deferred_feature", GENERAL)


def _own_date(doc: dict) -> dict:
    h.ext_data(h.metric(doc, "r_orders", "order_count"))["date"] = O + "order_date"
    return doc


@pytest.mark.parametrize("change", [lambda d: d, _own_date], ids=["default_date_of_the_area", "declared_date"])
def test_the_date_of_the_rule_is_a_member_of_the_rule(world, validate, change):
    """SHR-4 D.11: the user may not see the date by which the rule is calculated; the question uses another date."""
    doc = change(model())
    cephei(doc)["tenant"]["roles"].append({"name": "no_date", "access_scope": "all_rows",
                                           "column_blocks": [O + "order_date"]})
    ir = question(time=period((9, 1), (10, 1), "delivery_date"))
    refused(world.ask(ir, role="no_date", doc=doc), "deferred_feature", GENERAL)
    r = validate(ir, "how many active customers", role="no_date", doc=doc)
    assert (r.code, r.notice) == ("deferred_feature", GENERAL)
    assert "active customers" not in _prompts("no_date", doc)[1]


def test_personal_data_as_the_entity_is_refused(world):
    """RUL-23: never calculated on the protected column. With a key: test_items_rules_personal.py."""
    doc = model()
    h.dim_ext(doc, "r_orders", "customer_ref")["pii"] = "allow_aggregate_only"
    refused(world.ask(question(ORDERS), doc=doc), "masked_list_needs_key",
            "A list by this personal data is not available, because people with the same name could not be kept apart.")


@pytest.mark.parametrize("change", [dict(value=0), dict(value=-1), dict(measure=O + "value_average")],
                         ids=["at_least_0", "below_0", "average"])
def test_the_engine_repeats_the_load_checks(world, change):
    """RUL-34 RUL-35, for a version that is already published; the other rules of the model still run."""
    doc = model()
    cephei(doc)["calculated_rules"][0].update(change)
    refused(world.ask(question(ORDERS), doc=doc), "calculated_rule_not_supported",
            "A business rule that needs its own calculation is not supported yet.")
    assert number(world.ask(question(rule="rare guests"), doc=doc)) == 2


# ================================================================ the limit of the inner queries
@pytest.fixture
def inner_cap():
    old = config.LIMITS.rule_inner_cap
    yield lambda n: object.__setattr__(config.LIMITS, "rule_inner_cap", n)
    object.__setattr__(config.LIMITS, "rule_inner_cap", old)


@pytest.mark.parametrize("cap_, ir", [
    (5, question(filters=[CANCELLED, Filter(member=REGION, op="eq", values=["South"])])),
    (6, question()),
    (7, question(dimensions=[REGION, STATUS])),
    (5, question(rule="giant accounts", dimensions=[REGION])),
], ids=["rule_query", "exactly_the_cap", "question_query", "no_group_left"])
def test_a_full_inner_query_gives_no_number(world, inner_cap, cap_, ir):
    """RUL-27 RUL-29. November: the rule query has 6 rows; the question by region and status has 10."""
    inner_cap(cap_)
    refused(world.ask(ir), "rule_too_many_rows",
            "There are too many Customer in this period to calculate the rule safely.")


def test_below_the_limit_the_number_is_given(world, inner_cap):
    """RUL-29, nearest allowed case."""
    inner_cap(7)
    assert number(world.ask(question())) == 4


# ================================================================ the SQL
def _q(name: str, dialect: str) -> str:
    return f"[{name}]" if dialect == "tsql" else f'"{name}"'


def outer_text(rule_sql: str, ask_sql: str, n: int, dialect: str) -> str:
    """The hand-written text of D.3 around two Cube bodies: customers by region, at least; `n`: the number of the last
    parameter. Aliases are those of Cube."""
    q = lambda name: _q(name, dialect)                                                       # noqa: E731
    ent, per, val = (q(f"orders__r_orders__{x}") for x in ("customer_ref", "order_date_month", "order_count"))
    region, customers = (q(f"orders__r_orders__{x}") for x in ("region", "customer_count"))
    value = f"CAST(@_{n} AS DECIMAL(38, 10))" if dialect == "tsql" else f"CAST(${n} AS numeric)"
    last = "" if dialect == "tsql" else " NULLS LAST"
    return f"""
WITH cr__rule AS ({rule_sql}), cr__ask AS ({ask_sql}), cr__size AS (
  SELECT (SELECT COUNT(*) FROM cr__rule) AS {q("cr__rule_n")}, (SELECT COUNT(*) FROM cr__ask) AS {q("cr__ask_n")},
         (SELECT COUNT(*) FROM cr__ask WHERE {ent} IS NULL) AS {q("cr__blank_n")}
), cr__kept AS (
  SELECT a.* FROM cr__ask AS a
  LEFT JOIN cr__rule AS r ON r.{ent} = a.{ent} AND r.{per} = a.{per}
  WHERE a.{ent} IS NOT NULL AND COALESCE(r.{val}, 0) >= {value}
), cr__out AS (
  SELECT {region}, COUNT(DISTINCT {ent}) AS {customers}, 1 AS {q("cr__hit")} FROM cr__kept GROUP BY {region}
)
SELECT o.{region}, o.{customers}, o.{q("cr__hit")}, s.{q("cr__rule_n")}, s.{q("cr__ask_n")}, s.{q("cr__blank_n")}
FROM cr__size AS s LEFT JOIN cr__out AS o ON 1 = 1
ORDER BY o.{customers} DESC{last}""".strip()


def _by_hand(engine, doc: dict, tenant: str, role: str) -> tuple[str, list]:
    """The outer text with the two bodies that Cube gives, in Cube's form of the parameters."""
    who = user(tenant, role)
    token = engine._proc.token(rls.security_context(doc, who, ["orders"], tenant, 1))
    parts = []
    for ir in (question(ORDERS, None, dimensions=[CUSTOMER], time_grain="month"),
               question(CUSTOMERS, None, dimensions=[CUSTOMER, REGION], time_grain="month", filters=[CANCELLED])):
        query = translate.ir_to_cube_query(ir, doc, today=TODAY, dialect=engine.dialect)
        parts.append(engine.client.sql({**query, "order": [], "limit": config.LIMITS.rule_inner_cap}, token))
    rule, asked = parts
    params = [*rule.params, *asked.params, "3"]
    second = _renumber(asked.sql.strip(), len(asked.params), len(rule.params), engine.dialect)
    return outer_text(rule.sql.strip(), second, len(params), engine.dialect), params


def _policy(doc: dict, tenant: str, role: str) -> tuple[dict, dict]:
    return rls.view_policies(doc, user(tenant, role), "orders", tenant), {"r_orders": "wh_r.r_orders"}


def _same(sql: str) -> str:
    return re.sub(r"\s*([(),])\s*", r"\1", " ".join(sql.split()))


@pytest.fixture
def tsql():
    """An engine on Cube's T-SQL dialect: it compiles, it has no warehouse."""
    from phase_b.engine.cube.engine import CubeEngine
    with CubeProcess(engine="mssql") as process:
        engine = CubeEngine(process, lambda: None)
        engine.register("t1", 1, model())
        yield engine


def _checked(engine, tenant: str) -> tuple[str, list]:
    """SEC-3 passes on the outer text and refuses it when the rights condition is missing in one of the bodies; the
    gateway guard takes it with its row limit."""
    doc = model()
    sql, params = _by_hand(engine, doc, tenant, "north")
    policies, tables = _policy(doc, tenant, "north")
    check_policy_sql(sql, params, engine.dialect, policies, tables)
    column = r'"r_orders"\.(?:\[region\]|"region"|region) = '
    spots = list(re.finditer(column, sql))
    assert len(spots) == 2, sql
    for spot in spots:
        without = sql[:spot.start()] + spot.group().replace(" = ", " <> ") + sql[spot.end():]
        with pytest.raises(SqlCheckRefusal) as exc:
            check_policy_sql(without, params, engine.dialect, policies, tables)
        assert exc.value.code == "policy_predicate_missing"
    text, values = gateway_form(sql, params, engine.dialect)
    limited = add_row_limit(text, engine.dialect, 1000)
    assert limited.endswith(" LIMIT 1000") if engine.dialect == "postgres" else "SELECT TOP (1000) o." in limited
    return text, values


def test_the_outer_query_passes_sec3_and_the_gateway(world):
    """RUL-30, the form itself (no product code of the rule): it runs through the gateway and gives the numbers."""
    tenant = world.tenant_of(None)
    _checked(world.engine, tenant)
    for role, expected in (("manager", {("North", 2), ("South", 2)}), ("north", {(None, None)})):
        text, values = gateway_form(*_by_hand(world.engine, model(), tenant, role), "postgres")
        res = RUN(world.engine.execute(CompiledQuery(text, values, "postgres", ["orders"]), ctx(tenant)))
        assert res.status == "ok", res.error_code
        assert {tuple(r[:2]) for r in res.rows} == expected and all(len(r) == 6 for r in res.rows)


def test_the_outer_query_passes_sec3_and_the_gateway_in_tsql(tsql):
    """RUL-30 D.7."""
    _checked(tsql, "t1")


def _engine_writes_it(engine, tenant: str) -> None:
    text, values = gateway_form(*_by_hand(engine, model(), tenant, "north"), engine.dialect)
    ir = question(dimensions=[REGION], filters=[CANCELLED])
    cq = engine.compile(ir, user(tenant, "north"), ctx(tenant), today=TODAY)
    assert _same(cq.sql) == _same(text)
    assert [str(p) for p in cq.params] == [str(v) for v in values]


def test_the_engine_writes_the_text_of_the_spec(world):
    """RUL-25 to RUL-28, RUL-31: Postgres."""
    _engine_writes_it(world.engine, world.tenant_of(None))


def test_the_engine_writes_the_text_of_the_spec_in_tsql(tsql):
    """RUL-25 to RUL-28, RUL-31, D.7: T-SQL text only."""
    _engine_writes_it(tsql, "t1")


def test_more_than_9_parameters_keep_their_order(world):
    """RUL-28: rule query (3), question query (8), the value of the rule, the number of the group filter. Without K5:
    North 2, South 1. Swapped last numbers: at least 1 order, more than 3 cancelled ones: nothing is left."""
    ir = question(ORDERS, view="web_orders", dimensions=[REGION], having=[Having(measure=ORDERS, op="gt", values=[1])],
                  filters=[CANCELLED, Filter(member=REGION, op="in", values=["North", "South"]),
                           Filter(member=CUSTOMER, op="not_in", values=["K5", "K9"])])
    assert rows(world.ask(ir), REGION, ORDERS) == {("North", 2)}
    params = [str(p) for p in world.compile(ir).params]
    assert len(params) == 13 and params[-2:] == ["3", "1"] and params[3:11].count("Cancelled") == 1
    assert "Cancelled" not in params[:3]


def test_a_question_without_a_rule_does_not_see_the_rules_of_the_model(world):
    """RUL-38."""
    plain = model()
    del cephei(plain)["calculated_rules"]
    ir = question(rule=None, dimensions=[REGION])
    assert world.compile(ir).sql == world.compile(ir, doc=plain).sql


# ================================================================ texts on the card
ALL_ROWS = "The rule uses all rows of the period, before the filters of the question."


@pytest.mark.parametrize("ir, texts", [
    (question(), [f"active customers: at least 3 Number of orders per month. {ALL_ROWS}"]),
    (question(rule="rare guests"), [f"rare guests: at most 2 Number of orders per month. {ALL_ROWS}",
                                    "Customer without any matching row in the period are not in this result."]),
    (question(keep="no"), [f"Not active customers. The rule is: at least 3 Number of orders per month. {ALL_ROWS}",
                           "Customer without any matching row in the period are not in this result."]),
    (question(dimensions=[REGION]), [f"active customers: at least 3 Number of orders per month. {ALL_ROWS}",
                                     "One Customer can be in several groups, so the groups may add up to more than the total."]),
    (question(ORDERS, dimensions=[REGION]), [f"active customers: at least 3 Number of orders per month. {ALL_ROWS}"]),
], ids=["at_least", "at_most", "not", "grouped_count", "grouped_additive"])
def test_the_texts_on_the_card(world, ir, texts):
    """RUL-T1 RUL-T3 RUL-T5 RUL-8."""
    assert world.ask(ir).notes == texts


# ================================================================ helper queries
def _source(world, ir: IRv1, sent: list):
    """The source of the shape step; its statements run on the engine of this file."""
    tenant = world.tenant_of(None)
    who = SimpleNamespace(manifest=model(), user=user(tenant, "manager"))
    source = _GatewaySource(world.engine, who, None, None, w4d.resolved_of(ir, today=TODAY), [], [])
    source._run = lambda q, slice_filters=True: sent.append(q) or world.ask(q)
    return source


def test_the_grand_total_keeps_the_rule(world):
    """RUL-18 RUL-32: 3, never 4. The benchmark is not in the query."""
    sent: list[IRv1] = []
    ir = question(dimensions=[REGION], filters=[CANCELLED], benchmark=BenchmarkUse())
    total = _source(world, ir, sent).grand_total(w4d.run_for(ir, []))
    assert total == {CUSTOMERS: 3}
    assert [(q.rules, q.benchmark) for q in sent] == [(ir.rules, None)]


def test_a_trend_of_a_rule_has_no_total(world):
    """RUL-18 RUL-32: no query is sent."""
    sent: list[IRv1] = []
    ir = question(time=period((10, 1), (12, 1)), time_grain="month")
    assert _source(world, ir, sent).grand_total(w4d.run_for(ir, [])) == {} and sent == []


def test_the_check_of_an_empty_result_keeps_the_rule_and_the_period(world):
    """RUL-33."""
    sent: list[IRv1] = []
    ir = question(ORDERS, filters=[Filter(member=REGION, op="eq", values=["West"])])
    source = _source(world, ir, sent)
    assert source.diagnose(w4d.run_for(ir, [])).has_rows is True
    assert [(q.rules, q.time, q.time_grain, q.filters) for q in sent] == [(ir.rules, NOVEMBER, None, [])]


def test_the_check_of_an_empty_total_and_trend(world):
    """RUL-33: a total over nobody (0) is no row; a trend keeps the grain of the rule."""
    sent: list[IRv1] = []
    ir = question(rule="giant accounts", filters=[CANCELLED])
    assert _source(world, ir, sent).diagnose(w4d.run_for(ir, [])).has_rows is False
    trend = question(time=period((10, 1), (12, 1)), time_grain="month", filters=[CANCELLED])
    assert _source(world, trend, sent).diagnose(w4d.run_for(trend, [])).has_rows is True
    assert sent[1].time_grain == "month"


def test_a_period_that_is_left_out_is_not_filled_with_0():
    """RUL-11: September is cut and December is open: no point; October is complete and has nobody: 0."""
    ir = question(ORDERS, time=period((9, 17), (2026, 1, 1)), time_grain="month")
    shaper = Shaper(w4b.ctx_of(model(), "manager"), None)
    rows_, _, no_data = shaper._time_fixes(w4d.run_for(ir, [], data_as_of=None), w4d.resolved_of(ir, today=TODAY), ir,
                                           [{"bucket": "2025-11-01", ORDERS: 13}], w4d.run_for(ir, [{}]).rows_meta)
    assert [(r["bucket"], r[ORDERS]) for r in rows_] == [("2025-10-01", 0), ("2025-11-01", 13)] and not no_data


def test_why_keeps_the_rule():
    """RUL-21: the steps of "why" are calculated with the rule of the question."""
    from phase_b.rca import tools
    ir = question(compare=Compare(kind="previous_period"))
    rc = tools.RcaContext(engine=None, ctx=w4b.ctx_of(model(), "manager"), gctx=None, loop=None, baseline=ir, today=TODAY)
    sides = tools._sides(rc, [ORDERS], [REGION])
    assert [(s.rules, s.time.start) for s in sides] == [(ir.rules, date(2025, 11, 1)), (ir.rules, date(2025, 10, 1))]


def test_the_text_of_an_empty_result_names_the_rule(monkeypatch):
    """RUL-33: "The filters and the rule removed all rows."; without a rule the text of today."""
    for rule, text in (("active customers", "The filters and the rule removed all rows."),
                       (None, "The filters removed all rows.")):
        ir = question(ORDERS, rule, filters=[CANCELLED])
        source = SimpleNamespace(diagnose=lambda run: SimpleNamespace(has_rows=True))
        shaper = Shaper(w4b.ctx_of(model(), "manager"), source, None, index=None)
        monkeypatch.setattr(shaper, "_statement", lambda fn, *a: fn(*a))
        monkeypatch.setattr(shaper, "_suggest", lambda *a: [])
        common = dict(subtitle="", measure_label="m", unit=None, dimension_label=None)
        assert shaper._empty(w4d.run_for(ir, []), ir, common, w4d.resolved_of(ir)).message == text
        source.diagnose = lambda run: SimpleNamespace(has_rows=False)
        text = "No rows matched the question." if rule else "No data in this time range."     # the rule left nothing
        assert shaper._empty(w4d.run_for(ir, []), ir, common, w4d.resolved_of(ir)).message == text


# ================================================================ B7
@pytest.fixture
def validate(monkeypatch):
    monkeypatch.setattr(b7.connect, "tenant_scope", lambda *a: nullcontext())
    monkeypatch.setattr(b7.security_audit, "write_event", lambda *a: None)

    def go(ir: IRv1, text: str = "how many", role: str = "manager", doc: dict | None = None):
        sq = w4b.card(plans=[ir]).model_copy(update={"question_span": text})
        return b7.validate(None, w4b.ctx_of(doc or model(), role), sq, turn_id="t", question=text, spans=(text,))
    return go


def test_the_declaration_is_built():
    """RUL-39."""
    assert cap.DECLARATIONS["calculated_rules"] is None


@pytest.mark.parametrize("text", ["how many active customers", "count the engaged accounts", "the lapsed buyers"],
                         ids=["name", "other_word", "label"])
def test_a_named_rule_that_the_plan_leaves_out_is_refused(validate, text):
    """RUL-24. The same question with the rule runs."""
    r = validate(question(rule=None), text)
    assert (r.status, r.code) == ("not_covered", "rule_not_used")
    assert r.notice == ('The question uses the rule "active customers", but the calculation did not use it. Please ask '
                        "the question again in other words.")
    assert validate(question(), text).status == "ok"


def test_a_named_rule_with_a_hidden_member_gives_the_general_sentence(validate):
    """RUL-24 SHR-5 GEN-6."""
    r = validate(question(ORDERS, rule=None), "orders of active customers", role="no_customer")
    assert (r.status, r.code, r.notice) == ("not_covered", "deferred_feature", GENERAL)


def test_a_measure_with_the_words_of_the_rule_is_not_the_rule(validate):
    """RUL-24, the exception of GAT-2."""
    doc = model()
    h.metric(doc, "r_orders", "customer_count")["display_name"] = "Active customers"
    assert validate(question(rule=None), "how many active customers", doc=doc).status == "ok"


@pytest.mark.parametrize("part, code, text", [
    (dict(rules=[RuleUse(name="active customers"), RuleUse(name="rare guests")]), "rule_only_one",
     "Only one business rule can be used in one question."),
    (dict(dimensions=[REGION], share=Share(measure=CUSTOMERS, by=REGION)), "rule_with_share",
     "A share of the total cannot be combined with a business rule yet."),
], ids=["two_rules", "share"])
def test_parts_that_do_not_go_together(validate, part, code, text):
    """RUL-9 RUL-22. One rule without the other part runs."""
    r = validate(question(**part))
    assert (r.status, r.code, r.notice) == ("not_covered", code, text)
    assert validate(question()).status == "ok"


# ================================================================ the AI context (SHR-4)
def _prompts(role: str, doc: dict | None = None) -> tuple[str, str]:
    context = w4b.ctx_of(doc or model(), role)
    return b4_plan._system_prompt(context), b4_plan._user_prompt("how many", ContextPack(), context)


def test_the_planner_gets_the_rules_that_the_user_may_see():
    """SHR-3 SHR-4 D.6: the names, and how to use them; for another user, or a model without rules, nothing."""
    how = ("Use `rules` when the question uses the name of a listed rule. For several months, set time_grain to the "
           "period of the rule.")
    one_line = lambda text: " ".join(text.split())                                           # noqa: E731
    system, context = _prompts("manager")
    for part in ('`keep` "no" keeps the others', "set_rule", "remove_rule"):               # RUL-6, SHR-7
        assert part in one_line(system)
    assert how in one_line(system) and cap.REFUSALS["rule_only_one"].planner in one_line(system)
    assert "active customers" in context and "engaged accounts" in context
    plain = model()
    del cephei(plain)["calculated_rules"]
    for role, doc in (("no_customer", None), ("manager", plain)):
        system, context = _prompts(role, doc)
        assert not any(x in system for x in ("`rules`", "`keep`", "set_rule", "remove_rule")) and "active customers" not in context


# ================================================================ load checks
def _checked_model(change=None, doc: dict | None = None):
    doc = doc or model()
    if change:
        cephei(doc)["calculated_rules"][0].update(change)
    m = policy.get_model(doc)._m
    item_checks.check_static(m)
    return m


def _stock(doc: dict) -> dict:
    h.ext_data(h.metric(doc, "r_orders", "value_total")).update(additivity="semi_additive", semi_additive_rule="last")
    return doc


def _apart(doc: dict) -> dict:
    """The area with the customers has no number of orders; the area with the number has no customers."""
    cephei(doc)["calculated_rules"] = cephei(doc)["calculated_rules"][:1]
    for v in h.views(doc)[:2]:
        v["measures"].remove(ORDERS)
    return doc


@pytest.mark.parametrize("change, doc, code", [
    (dict(measure=O + "value_average"), None, "rule_measure_not_supported"),
    (dict(measure=VALUE), _stock, "rule_measure_not_supported"),
    (dict(value=0), None, "rule_value_invalid"),
    (dict(value=-1), None, "rule_value_invalid"),
    (dict(op="lte", value=-1), None, "rule_value_invalid"),
    (dict(value=float("inf")), None, "rule_value_invalid"),
    (dict(value=float("nan")), None, "rule_value_invalid"),
    (None, _apart, "rule_members_apart"),
], ids=["average", "stock", "at_least_0", "below_0", "at_most_below_0", "infinite", "not_a_number", "apart"])
def test_a_rule_that_cannot_be_calculated_does_not_load(change, doc, code):
    """RUL-34 RUL-35 RUL-36."""
    with pytest.raises(LoaderRefusal) as exc:
        _checked_model(change, doc and doc(model()))
    assert exc.value.code == code


@pytest.mark.parametrize("change", [None, dict(measure=VALUE), dict(measure=CUSTOMERS), dict(value=0.5),
                                    dict(op="lte", value=0)],
                         ids=["rows", "sum", "distinct", "above_0", "at_most_0"])
def test_the_nearest_allowed_rules_load(change):
    """RUL-34 RUL-35 RUL-36."""
    _checked_model(change)


def test_the_load_report_says_that_a_count_is_missing():
    """RUL-16."""
    def lines(doc):
        found = item_checks.check_values(_checked_model(doc=doc), None, False, LoadItem, _rows)
        return [i.name for i in found if i.name.startswith("rule_without_count:")]

    assert "rule_without_count:active customers" in lines(_without_count(model()))
    assert lines(model()) == []


# ================================================================ follow-ups (SHR-7)
def _edit(base: IRv1, **edit) -> IRv1:
    return followup.apply_edits(base, [FollowUpEdit(**edit)])


def test_a_follow_up_keeps_changes_and_removes_the_rule(world):
    """SHR-7 REL-4."""
    base = question(filters=[CANCELLED])
    by_region = _edit(base, op="set_grouping", dimensions=[REGION])
    assert by_region.rules == base.rules
    assert rows(world.ask(by_region), REGION, CUSTOMERS) == {("North", 2), ("South", 2)}
    others = _edit(base, op="set_rule", rule=RuleUse(name="active customers", keep="no"))
    assert number(world.ask(others)) == 2                                                   # K3 and K6
    without = _edit(base, op="remove_rule")
    assert without == question(rule=None, filters=[CANCELLED]) and number(world.ask(without)) == 5
    assert _edit(without, op="set_rule", rule=base.rules[0]) == base
    with pytest.raises(followup.EditRefused):
        _edit(without, op="remove_rule")


def _earlier(*irs: IRv1) -> list[dict]:
    return [{"cards": [{"route": "data", "status": "ok", "sub_question_id": f"sq_{i}", "label": f"answer {i}",
                        "base": ir.model_dump(mode="json")} for i, ir in enumerate(irs, 1)]}]


@pytest.mark.parametrize("text, others, code", [
    ("now without the active customers rule", 0, None),
    ("now without the active customers rule", 1, None),                                     # a question back
    ("without that rule, for engaged accounts", 0, None),                                   # another word of the same rule
    ("now without the active customers rule, for small spenders", 0, "rule_not_used"),
])
def test_the_rule_that_a_follow_up_removes_may_be_named(monkeypatch, validate, text, others, code):
    """SHR-7 RUL-24: the whole turn after B4. Only the rule that the earlier answer had, and this one has not."""
    turns = _earlier(*[question()] * (others + 1))
    follow_up = FollowUp(edits=[FollowUpEdit(op="remove_rule")])
    context, seen = w4b.ctx_of(model(), "manager"), []
    context = context.model_copy(update={"session_turns": turns}) if hasattr(context, "model_copy") else \
        dataclasses.replace(context, session_turns=turns)
    plan = SimpleNamespace(sub_questions=[], follow_up=follow_up, overflow_clauses=[])

    async def planned(*a, **kw):
        return SimpleNamespace(status="ok", plan=plan), None

    async def cards(fn, sqs):
        seen.extend([await turn._validate(t, sq, None) for sq in sqs])
        return []

    async def none(*a, **kw):
        return None

    async def db(fn, *a):
        return fn(None)

    t = turn._Turn.__new__(turn._Turn)
    t.__dict__.update(deps=None, turn_id="t", ctx=context, rules_removed=frozenset(), span=none, db=db)
    monkeypatch.setattr(turn, "_plan", planned)
    monkeypatch.setattr(turn, "_finish", none)
    monkeypatch.setattr(turn.graph, "run_cards", cards)
    RUN(turn._plan_and_run(t, "trace", text, None, {}, 0.0))
    assert [r.code for r in seen] == [code]
    assert validate(question(rule=None), text).code == "rule_not_used"                      # not a follow-up


def test_another_measure_removes_the_benchmark_and_keeps_the_rule():
    """SHR-7."""
    changed = _edit(question(benchmark=BenchmarkUse()), op="set_measure", measure=ORDERS)
    assert (changed.benchmark, changed.rules, changed.measures) == (None, question().rules, [ORDERS])


# ================================================================ the card
def test_the_texts_reach_the_card():
    """RUL-T1, D.11: a text of the rule becomes a disclosure of the card; a snapshot note does not."""
    from phase_b.engine.base import RuleNote
    from phase_b.flow import disclosures, notes
    text = "active customers: at least 3 Number of orders per month."
    label = notes.rule_note([RuleNote(text), "x.y: latest snapshot 2025-11-30", RuleNote("Only complete periods are shown.")])
    assert label == {"note:business_rule": f"{text} Only complete periods are shown."}
    assert disclosures.TEXTS["business_rule"].format(v=text) == text
    assert notes.rule_note(["x.y: latest snapshot 2025-11-30"]) == {}


# ================================================================ the company "shop" (turns 1 and 2)
@pytest.fixture(scope="module")
def shop(pb_db):
    with companies.warehouse("shop", config.ADMIN_DSN) as reader, CubeProcess(reader) as process:
        engine, runner = engine_for(process, reader, pb_db)
        company, tenant = companies.load_company("shop", None, items=True), new_tenant()
        engine.register(tenant, 1, company.model)
        who = company.users["all"].model_copy(update={"tenant_id": tenant})
        try:
            yield lambda ir: RUN(engine.run(ir, who, ctx(tenant), today=date(2025, 5, 1)))
        finally:
            runner.close()


def test_the_release_conversation_turns_1_and_2(shop):
    """REL-1 REL-2 REL-4: the filter holds the stored codes, because the words of the codes are step 8."""
    turns = {t["turn"]: t["expected"] for t in h.read_doc(companies.ROOT / "shop" / "conversation.yaml")["conversation"]}
    s = "shop_orders2."
    first = IRv1(view="shopping", measures=[s + "customer_count"], time=MARCH, rules=[RuleUse(name="active customers")],
                 filters=[Filter(member=s + "status_code", op="in", values=["C", "CANC"])])
    assert [[number(shop(first))]] == turns[1]["rows"] == [[2]]
    second = _edit(first, op="set_grouping", dimensions=[s + "region"])
    assert rows(shop(second), s + "region", s + "customer_count") == {tuple(r) for r in turns[2]["rows"]}
    only_c = first.model_copy(update={"filters": [Filter(member=s + "status_code", op="eq", values=["C"])]})
    assert rows(shop(_edit(only_c, op="set_grouping", dimensions=[s + "region"])), s + "region",
                s + "customer_count") != {tuple(r) for r in turns[2]["rows"]}


# ================================================================ needs another step
@pytest.mark.skip(reason="needs step 8 (value meanings): the stored codes C and CANC are both the word Cancelled")
def test_the_stored_codes_of_one_word_select_the_same_rows(world):
    """RUL-15 VAL-12: 3. With the code C alone: 2."""
    doc = model()
    h.dim_ext(doc, "r_orders", "status_code")["dirty_value_map"] = {"Cancelled": ["C", "CANC"], "Delivered": ["D"]}
    for value in ("Cancelled", "CANC"):
        coded = Filter(member=O + "status_code", op="eq", values=[value])
        assert number(world.ask(question(filters=[coded]), doc=doc)) == 3


@pytest.mark.skip(reason="needs step 3 (personal data): a masked column does not load, and the replaced counts and the "
                         "marker test have no interface yet")
def test_a_masked_entity_is_counted_by_its_key(world):
    """RUL-23: K1 and K2 have one name. By key 4 active customers, by name 3."""
    doc = model()
    h.dim_ext(doc, "r_orders", "customer_name").update(pii="mask", person_key="customer_ref")
    cephei(doc)["calculated_rules"][0]["entity"] = O + "customer_name"
    assert number(world.ask(question(), doc=doc)) == 4
