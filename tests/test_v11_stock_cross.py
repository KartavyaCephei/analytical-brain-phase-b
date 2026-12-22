"""v1.1 Task 21 (MEA-5, MEA-6): a breakdown of compared query plans with a stock measure. Each side runs alone, code joins
the complete results by key (CMP-8), and the rest is the same as for a stitched result.

First part: pure (the real run_crossview over a fake engine). Second part: made-up companies; the expected rows come from
SQL written here by hand."""
from __future__ import annotations

import asyncio
import datetime as dt
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest

from phase_b import config
from phase_b.contracts.ir import Compare, Filter, Having, IRv1, Rank, TimeRange
from phase_b.contracts.plan import CrossFactCombine
from phase_b.engine import capabilities as cap
from phase_b.engine.base import EngineResult
from phase_b.engine.crossview import run_crossview
from phase_b.flow import disclosures, notes
from phase_b.flow.b14_answer import _notes_of
from phase_b.index import policy
from tests.fixtures import world4a as w4
from tests.fixtures.companies import load_company, tenant_of
from tests.step3b_common import ctx, doc, ref, user
from tests.test_step3c_semi_additive import limits_set
from tests.test_v11_companies import engine_of, normal, warehouses  # noqa: F401 - fixture
from tests.test_v11_compare import absolute, company_ctx, run_plans
from tests.test_v11_measures import model_of

RUN = asyncio.run
ALL = TimeRange(kind="all_time")
D = dt.date
MD, MH = "flows_b.measure_d", "snap_b.measure_h"
KEY_B, KEY_D, DAY_B, DAY_D = "flows_b.entity_key", "snap_b.entity_key", "flows_b.date_b", "snap_b.snap_date"
OFF = cap.CROSS_STOCK_ROWS


# ================================================================ pure: a fake engine
class Sides:
    """Gives the prepared result of each view; a list is a result for each call. A compile is an AttributeError."""
    dialect = "postgres"

    def __init__(self, manifest=None, **results):
        self.manifest, self.results, self.asked = manifest or doc("beta"), results, []

    def _manifest(self, c, u):
        return self.manifest

    async def run(self, ir, u, c, *, today=None, **kw):
        self.asked.append(ir)
        res = self.results[ir.view]
        return res.pop(0) if isinstance(res, list) else res


def flow(rows, columns=(KEY_B, MD), **kw) -> EngineResult:
    return EngineResult(rows, list(columns), "ok" if rows else "empty", **kw)


def stock(rows, columns=(KEY_D, MH), days=(), **kw) -> EngineResult:
    return flow(rows, columns, notes=[f"{MH}: latest snapshot {d}" for d in days], **kw)


def irs(*, grain=None, **extra) -> list[IRv1]:
    b, d = ([], []) if grain else ([KEY_B], [KEY_D])
    return [IRv1(view="view_b", measures=[MD], dimensions=b, time=ALL, time_grain=grain, **extra),
            IRv1(view="view_d", measures=[MH], dimensions=d, time=ALL, time_grain=grain)]


def join(b, d, sides=None, *, ops=("diff",), manifest=None, **kw):
    engine = Sides(manifest, view_b=b, view_d=d)
    res = RUN(run_crossview(engine, sides or irs(), CrossFactCombine(side_indices=[0, 1], ops=list(ops), **kw),
                            user("t1", "role_b2"), ctx("t1"), card=True))
    res.asked = engine.asked
    return res


def refused(res, code):
    assert (res.status, res.error_code, res.rows, res.derived_metrics) == ("not_covered", code, [], {})
    assert disclosures.NOT_SUPPORTED[code]


def test_the_joined_rows_have_the_form_of_a_stitched_result():
    """The columns of a side come in any order; a key on one side only, also a blank one, keeps a blank value."""
    res = join(flow([(Decimal(30), 1), (Decimal(5), None)], (MD, KEY_B)), stock([(1, Decimal(20)), (3, Decimal(7))]),
               irs(order_by=[(KEY_B, "asc")]), ops=["diff", "pct_diff"])
    assert (res.status, res.case, res.statements) == ("ok", 2, 2)
    assert res.columns == [KEY_B, f"a:{MD}", f"b:{MH}", "in_a", "in_b", "diff", "pct_diff"]
    assert res.rows == [(1, 30, 20, 1, 1, 10.0, 0.5), (3, None, 7, 0, 1, None, None), (None, 5, None, 1, 0, None, None)]
    assert all(ir.limit is None and ir.having == [] and ir.rank is None for ir in res.asked)


@pytest.mark.parametrize("b,d,want", [
    ([], [(1, 20)], [(1, None, 20, 0, 1, None, 1)]), ([(1, 30)], [], [(1, 30, None, 1, 0, None, 1)]), ([], [], [])])
def test_a_side_without_rows_keeps_its_column(b, d, want):
    res = join(flow(b), stock(d), irs(rank=Rank(by=MD, n=3)))
    assert res.status == ("ok" if want else "empty") and res.rows == want


def test_filter_rank_and_order_read_the_joined_rows():
    b, d = flow([(1, 9), (2, 8), (3, 7), (4, 1)]), stock([(1, 1), (2, 6), (3, 2), (4, 0)])
    keys = lambda **kw: [r[0] for r in join(b, d, irs(**kw)).rows]          # noqa: E731    diff: 8, 2, 5, 1
    assert keys(order_by=[("diff", "asc")]) == [4, 2, 3, 1]
    assert keys(rank=Rank(by="diff", n=2)) == [1, 3]
    assert keys(having=[Having(measure="diff", op="lt", values=[8])], rank=Rank(by="diff", n=1)) == [3]


def test_a_missing_stock_value_is_never_zero():
    res = join(flow([(1, 30)]), stock([(1, 20), (3, 7)]), missing_key_policy="zero_fill")
    assert res.rows[1] == (3, 0, 7, 0, 1, -7.0)                             # no flow is 0, as in the stitch
    assert join(flow([(1, 30)]), stock([]), missing_key_policy="zero_fill").rows == [(1, 30, None, 1, 0, None)]


def test_a_trend_matches_the_same_month():
    jan, feb = dt.datetime(2024, 1, 1), dt.datetime(2024, 2, 1)
    res = join(flow([(jan, 5), (feb, 6)], (f"{DAY_B}.month", MD)), stock([(feb.date(), 2)], (DAY_D, MH)),
               irs(grain="month"))
    assert res.columns[0] == f"{DAY_B}.month" and res.rows == [(jan, 5, None, 1, 0, None), (feb, 6, 2, 1, 1, 4.0)]


@pytest.mark.parametrize("asked", ["month", "day"])
def test_a_trend_reaches_the_card_with_the_months_in_order(asked):
    """The flow has no January; nobody has March. The balance side is asked by month, so a day rolls up to a month."""
    lent, day, first = "loan_book.principal_total", "loan_book.paid_out_on", [dt.datetime(2025, m, 1) for m in (1, 2, 4)]
    sides = [IRv1(view=v, measures=[m], time=absolute((D(2025, 1, 1), D(2025, 4, 20))), time_grain=g)
             for v, m, g in (("lending", lent, asked), ("deposits", BALANCE, "month"))]
    engine = Sides(load_company("bank", None).model, lending=EngineResult(
        [(first[1], 6.0), (first[2], 8.0)], [f"{day}.month", lent], "ok"), deposits=EngineResult(
        [(first[0], 3.0), (first[1], 2.0)], ["daily_position.position_date", BALANCE], "ok"))
    c = company_ctx("bank")
    out = run_plans(c, ctx(c.tenant_id), engine, sides, D(2025, 4, 20), combine=CrossFactCombine(side_indices=[0, 1]))
    a, b = f"a:{lent}", f"b:{BALANCE}"
    assert [(r["bucket"], r[a], r[b]) for r in out.sr.rows] == [
        ("2025-01-01", None, 3.0), ("2025-02-01", 6.0, 2.0), ("2025-04-01", 8.0, None)]
    assert all(lent not in r for r in out.sr.rows) and out.sr.run.rows_meta.partial_period_buckets == ["2025-04-01"]
    chart, = out.card.charts
    assert chart.series == [a, b] and [r[1:] for r in chart.data.rows] == [[None, 3.0], [6.0, 2.0], [8.0, None]]


CUT = "cross_fact_truncated_v1_1"


@pytest.mark.parametrize("cut", [stock([(1, 20)], truncated=True),
                                 EngineResult([], [KEY_D, MH], "error", "semi_additive_inner_truncated")])
def test_a_cut_side_is_refused(cut):
    res = join(flow([(1, 30)]), cut)
    refused(res, CUT)
    assert res.truncated_sides == [1]


def test_a_failed_side_and_a_time_column_that_is_not_clear_give_no_rows():
    res = join(flow([(1, 30)]), EngineResult([], [], "error", "warehouse_query_failed"))
    assert (res.status, res.error_code, res.rows, res.side_status) == ("error", "warehouse_query_failed", [], {1: "error"})
    res = join(flow([(D(2024, 1, 1), 5)], (f"{DAY_B}.month", MD)), stock([(2,)], (MH,)), irs(grain="month"))
    assert (res.status, res.error_code, res.rows) == ("error", "crossview_side_sql_failed", [])


def test_names_that_differ_only_by_case_are_refused():
    refused(join(flow([("North", 30)]), stock([("north ", 20)])), "merge_key_ambiguous")


EUR, USD = (frozenset({c}) for c in ("EUR", "USD"))


def test_two_currencies_are_refused():
    units = lambda m, *found: {(m, "currency"): frozenset().union(*found)}                 # noqa: E731
    b, d = flow([(1, 30)], guard_units=units(MD, EUR)), stock([(1, 20)], guard_units=units(MH, USD))
    refused(join(b, d, ops=["ratio"]), "mixed_currency")
    assert join(b, d, ops=[]).status == "ok"                                # next to each other, as in the stitch
    refused(join(b, EngineResult([], [], "not_covered", "mixed_currency")), "mixed_currency")
    # one side is ranked: its rows are compared, so they need one currency
    refused(join(flow([(1, 30), (2, 5)], guard_units=units(MD, EUR, USD)), stock([(1, 20)]),
                 irs(rank=Rank(by=MD, n=1)), ops=[]), "mixed_currency")


def test_the_snapshot_days_of_the_sides():
    one, two = (stock([(1, 2)], days=[d]) for d in ("2024-12-31", "2024-11-30"))
    both = [irs()[1], irs()[1].model_copy(update={"filters": [Filter(member=KEY_D, op="eq", values=[1])]})]

    def said(*results):
        res = RUN(run_crossview(Sides(view_d=list(results)), both, CrossFactCombine(side_indices=[0, 1]),
                                user("t1", "role_b2"), ctx("t1")))
        return notes.snapshot_note(res.notes)

    assert said(one, one) == {"note:latest_snapshot": "2024-12-31"}
    assert said(one, two) == {"note:latest_snapshot": "2024-12-31, 2024-11-30",
                              "note:snapshot_days_differ": "2024-12-31 and 2024-11-30"}
    months = stock([(1, 2)], days=["2024-10-31", "2024-11-30"])
    assert said(one, months)["note:snapshot_days_differ"] == "2024-12-31 and 2024-10-31 to 2024-11-30"
    assert said(one, stock([])) == {"note:latest_snapshot": "2024-12-31"}


def test_the_feature_can_be_turned_off(monkeypatch):
    line = cap.REFUSALS[OFF].planner
    assert line not in cap.prompt_rules()
    monkeypatch.setattr(config, "FEATURES_OFF", frozenset({OFF}))
    res = join(None, None)
    refused(res, OFF)
    assert res.asked == [] and line in cap.prompt_rules()


BALANCE, PRODUCT, BRANCH = "daily_position.balance_total", "deposit_account.product_kind", "daily_position.booking_branch"
LATER, EARLIER = (D(2025, 3, 12), D(2025, 3, 14)), (D(2025, 3, 10), D(2025, 3, 11))
TWO_PERIODS = IRv1(view="deposits", measures=[BALANCE], dimensions=[PRODUCT], compare=Compare(
    kind="arbitrary_periods", period_a=absolute(LATER), period_b=absolute(EARLIER)))


def test_a_comparison_of_two_periods_reaches_the_card():
    day = "{}: latest snapshot {}".format
    engine = Sides(load_company("bank", None).model, deposits=[
        EngineResult([("current", 30.0), ("new", 5.0)], [PRODUCT, BALANCE], "ok", notes=[day(BALANCE, "2025-03-13")]),
        EngineResult([("current", 20.0), ("gone", 7.0)], [PRODUCT, BALANCE], "ok", notes=[day(BALANCE, "2025-03-10")])])
    c = company_ctx("bank")
    out = run_plans(c, ctx(c.tenant_id), engine, [TWO_PERIODS], D(2025, 6, 1))
    assert out.card.status == "ok" and out.runs[0].statements == 2
    assert out.card.tables[0].data.rows == [["current", 30.0, 20.0, 10.0, 0.5], ["new", 5.0, None, None, None],
                                            ["gone", None, 7.0, None, None]]
    c.settings["locale"] = policy.get_model(c.manifest).tenant.locale
    assert disclosures.TEXTS["snapshot_days_differ"].format(v="2025-03-13 and 2025-03-10") in _notes_of(out.runs, c)


# ================================================================ needs the database: equal to hand-written SQL
@pytest.fixture(scope="module")
def opened(warehouses, pb_db):                                              # noqa: F811
    """opened(name) -> a context manager that gives ask(irs, ops, who); the models of test_v11_measures."""
    made = {}

    @contextmanager
    def go(name: str):
        if name not in made:
            made[name] = w4.publish_doc(SimpleNamespace(dsn=warehouses(name)), pb_db, model_of(name),
                                        tenant=tenant_of(name))
        pub = made[name]
        with engine_of(warehouses(name), pb_db, pub) as engine:
            yield lambda sides, ops=("diff",), who="all": RUN(run_crossview(
                engine, sides, CrossFactCombine(side_indices=[0, 1], ops=list(ops)),
                load_company(name, None).users[who], ctx(pub.tenant, pub.version, policy_hash=who), card=True))

    go.dsn = warehouses
    return go


def same(res, a: list[tuple], b: list[tuple]) -> None:
    """`a` and `b`: (key, value) of each side, by hand. A key on one side only is blank on the other side."""
    assert res.status == "ok" and a and b, res
    a, b = dict(a), dict(b)
    number = lambda v: None if v is None else float(v)                      # noqa: E731
    want = [(k, number(a.get(k)), number(b.get(k)), int(k in a), int(k in b),
             None if None in (a.get(k), b.get(k)) else float(a[k]) - float(b[k])) for k in {*a, *b}]
    got = [tuple(v.date() if isinstance(v, dt.datetime) else v for v in r) for r in res.rows]
    assert normal(got) == normal(want)


def on_last_day(group: str, where: str = "TRUE") -> str:
    return (f"SELECT {group}, SUM(p.closing_balance) FROM wh_bank.daily_position p LEFT JOIN wh_bank.deposit_account a "
            f"ON a.account_ref = p.account_ref WHERE {where} AND p.position_date = '2025-03-20' GROUP BY 1")


def test_a_balance_against_a_flow_by_branch(opened):
    """One branch has no home loan and one group has no branch."""
    dsn, lent = opened.dsn("bank"), "loan_book.principal_total"
    home = [Filter(member="loan_book.loan_purpose", op="eq", values=["home"])]
    sides = [IRv1(view="deposits", measures=[BALANCE], dimensions=[BRANCH], time=ALL),
             IRv1(view="lending", measures=[lent], dimensions=["loan_book.booking_branch"], time=ALL, filters=home)]
    loans = "SELECT booking_branch, SUM(principal) FROM wh_bank.loan_book WHERE loan_purpose = 'home' AND {} GROUP BY 1"
    with opened("bank") as ask:
        res = ask(sides)
        same(res, ref(dsn, on_last_day("p.booking_branch")), ref(dsn, loans.format("TRUE")))
        assert [r[0] for r in res.rows if not r[4]] == ["BR-HAFEN"] and None in [r[0] for r in res.rows]
        assert res.notes == [f"{BALANCE}: latest snapshot 2025-03-20"]
        sud = "booking_branch = 'BR-SUED'"
        same(ask(sides, who="branch_officer"), ref(dsn, on_last_day("p.booking_branch", f"p.{sud}")),
             ref(dsn, loans.format(sud)))
        top = ask([sides[0].model_copy(update={"rank": Rank(by=BALANCE, n=2)}), sides[1]])
        assert [r[0] for r in top.rows] == [k for k, _ in ref(dsn, on_last_day("p.booking_branch") + " ORDER BY 2 DESC LIMIT 2")]
        with limits_set(semi_additive_inner_cap=5):
            refused(ask(sides), CUT)


def test_a_balance_against_its_average(opened):
    dsn = opened.dsn("bank")
    sides = [IRv1(view="deposits", measures=[m], dimensions=[PRODUCT], time=ALL)
             for m in (BALANCE, "daily_position.mean_balance")]
    with opened("bank") as ask:
        res = ask(sides)
    same(res, ref(dsn, on_last_day("a.product_kind")), ref(
        dsn, "SELECT k, AVG(v) FROM (SELECT a.product_kind AS k, SUM(p.closing_balance) AS v FROM wh_bank.daily_position p "
             "LEFT JOIN wh_bank.deposit_account a ON a.account_ref = p.account_ref GROUP BY 1, p.position_date) s GROUP BY 1"))
    assert res.notes == [f"{BALANCE}: latest snapshot 2025-03-20", "daily_position.mean_balance: average over 10 snapshot days"]


CENSUS = "wh_hosp.open_case_census c JOIN wh_hosp.wards w ON w.ward_ref = c.ward_ref"


def picked(group: str, order: str, part: str = "") -> str:
    """Each ward on its own first or last day (of each `part`), then the sum by group."""
    return (f"SELECT g, SUM(v) FROM (SELECT DISTINCT ON (c.ward_ref{part}) {group} AS g, c.open_cases AS v FROM {CENSUS} "
            f"ORDER BY c.ward_ref{part}, c.census_date {order}) s GROUP BY 1")


def test_last_against_first_and_a_trend_by_week(opened):
    dsn, spec, now = opened.dsn("hospital"), "wards.specialty", "open_case_census.open_cases_now"
    with opened("hospital") as ask:
        res = ask([IRv1(view="census", measures=[m], dimensions=[spec], time=ALL)
                   for m in (now, "open_case_census.cases_at_start")])
        same(res, ref(dsn, picked("w.specialty", "DESC")), ref(dsn, picked("w.specialty", "ASC")))
        week = "date_trunc('week', {})::date".format
        res = ask([IRv1(view="census", measures=[now], time=ALL, time_grain="week"),
                   IRv1(view="casualty", measures=["attendances.visit_count"], time=ALL, time_grain="week")])
        same(res, ref(dsn, picked(week("c.census_date"), "DESC", ", " + week("c.census_date"))),
             ref(dsn, f"SELECT {week('arrived_on')}, COUNT(*) FROM wh_hosp.attendances GROUP BY 1"))
