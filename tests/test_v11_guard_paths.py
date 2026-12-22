"""v1.1 Task 3 (CUR-5, CUR-8): the currency / unit guard on every path that is not a plain single-view run.

Paths in the code that read a measure: engine.run (Task 2; here: stock measures and a cut ranking), the two joined
paths of run_crossview (rows, totals), the B10 extra statements (share denominator, grand total) and the "why" tools
(through run_crossview). Synthetic fixtures only: F-alpha `events_a.region_code`, F-beta `snap_b.entity_key`,
`flows_b.channel_b` and `ledger_b.zone_b` play the currency column. Expected numbers come from hand-written SQL."""
from __future__ import annotations

import asyncio
import datetime as dt
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import psycopg
import pytest

from phase_b.contracts.ir import Compare, Filter, IRv1, Rank, Share, TimeRange
from phase_b.contracts.plan import CrossFactCombine, PlannedSubQuestion
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.engine import unit_guard
from phase_b.engine.base import EngineResult
from phase_b.engine.crossview import CrossViewRefusal, dispatch, run_crossview
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import turn
from phase_b.rca import tools as rca_tools
from phase_b.rca.loop import WhyAnswer, WhyResult
from tests.fixtures import helpers as h
from tests.fixtures import world4d_shape as w
from tests.step3b_common import admin_dsn_of, ctx, doc, engine_for, new_tenant, ref, user
from tests.test_step3c_semi_additive import extra_rows
from tests.test_step4d_shape_step import FakeEngine, make

RUN = asyncio.run
ALL = TimeRange(kind="all_time")
AMOUNT, QTY, CODE, SEG = "events_a.measure_a", "events_a.measure_b", "events_a.region_code", "segments_a.seg_name"
MD, ME, MG, MH = "flows_b.measure_d", "flows_b.measure_e", "ledger_b.measure_g", "snap_b.measure_h"
ENTITY = "snap_b.entity_key"
FAR = 2071                                   # a year with no fixture data


def guarded(name: str, **column_of) -> dict:
    """The fixture model with a currency column on the given measures (dataset__measure=column)."""
    d = doc(name)
    for key, column in column_of.items():
        ds, met = key.split("__")
        h.ext_data(h.metric(d, ds, met))["currency_column"] = column
    return d


def alpha_doc() -> dict:
    return guarded("alpha", events_a__measure_a="region_code")


def beta_doc() -> dict:
    return guarded("beta", flows_b__measure_d="channel_b", ledger_b__measure_g="zone_b")


# ================================================================ the rule between the sides (no database)
EUR, USD = frozenset({"EUR"}), frozenset({"USD"})


def test_sides_that_are_combined_need_one_currency_and_sides_next_to_each_other_do_not():
    sides = [{("a.x", "currency"): EUR}, {("b.y", "currency"): USD}]
    assert unit_guard.joined_code(sides, one_for_all=True) == "mixed_currency"
    assert unit_guard.joined_code(sides, one_for_all=False) is None
    assert unit_guard.joined_units(sides) == {"a.x": ("EUR", "USD"), "b.y": ("EUR", "USD")}


def test_the_same_measure_on_two_sides_is_a_comparison():
    """The "why" tools send no op and calculate the difference themselves."""
    sides = [{("a.x", "unit"): EUR, ("a.z", "unit"): USD}, {("a.x", "unit"): EUR, ("a.z", "unit"): USD}]
    assert unit_guard.joined_code(sides, one_for_all=False) is None
    assert unit_guard.joined_code([sides[0], {("a.x", "unit"): USD}], one_for_all=False) == "mixed_unit"


def test_a_difference_with_a_side_that_has_no_currency_column_is_refused():
    d = guarded("beta", flows_b__measure_d="channel_b")
    sides = [IRv1(view="view_b", measures=[MD], time=ALL), IRv1(view="view_c", measures=[MG], time=ALL)]
    with pytest.raises(CrossViewRefusal) as e:
        dispatch(sides, CrossFactCombine(side_indices=[0, 1], ops=["diff"]), d)
    assert e.value.code == "unit_mismatch"
    assert dispatch(sides, CrossFactCombine(side_indices=[0, 1], ops=["ratio"]), d).case == 1


# ================================================================ the B10 extra statements (fake engine)
def _shape(ir: IRv1, *, truncated: bool):
    step, c, g = make(FakeEngine(results=[EngineResult([], [], "not_covered", "mixed_currency")]))
    dim, m = ir.dimensions[0], ir.measures[0]
    rows = [("v1", 3.0), ("v2", 2.0)]
    run = w.run_for(ir, [{}] * 2).model_copy(update={"rows_meta": RowsMeta(row_count=2, truncated=truncated,
                                                                           grand_total=None)})
    return RUN(step.shape(c, g, run, rows, [dim, m], w.resolved_of(ir)))


@pytest.mark.parametrize("path", ["share_denominator", "remainder_row", "grand_total"])
def test_a_refused_total_refuses_the_whole_card(path):
    m, dim = w.measure("alpha"), w.dim_of("alpha")
    kw = {"share_denominator": dict(share=Share(measure=m, by=dim, share_scope="unfiltered", remainder_row=False)),
          "remainder_row": dict(share=Share(measure=m, by=dim), rank=Rank(by=m, n=1)),
          "grand_total": dict(order_by=[(m, "desc")])}[path]
    ir = IRv1(view="view_a", measures=[m], dimensions=[dim], time=ALL, **kw)
    out = _shape(ir, truncated=path == "grand_total")
    assert (out.run.status, out.run.error_code, out.rows) == ("not_covered", "mixed_currency", [])
    assert out.run.rows_meta.grand_total is None


def test_a_cut_table_whose_rows_are_not_compared_only_loses_its_total():
    """For example one row per currency: each row is right, only their sum is not."""
    ir = IRv1(view="view_a", measures=[w.measure("alpha")], dimensions=[w.dim_of("alpha")], time=ALL)
    out = _shape(ir, truncated=True)
    assert out.run.status == "ok" and len(out.rows) == 2 and out.run.rows_meta.grand_total is None


# ================================================================ the "why" card (fake loop)
def test_a_refused_why_step_refuses_the_card_and_keeps_no_number(monkeypatch):
    base = IRv1(view="view_a", measures=[AMOUNT], time=ALL, compare=Compare(kind="previous_period"))

    def rca_run(i, status, code=None, **kw):
        return QueryRun(run_id=f"rca_{i}", sub_question_id="rca", purpose="rca_step", ir=base, sql=None, params=None,
                        statements=1, rows_meta=None, shape=None, status=status, error_code=code, **kw)

    async def run_why(rc, question, llm):
        return WhyResult("ok", False, None, WhyAnswer(findings=["It fell by 5."]),
                         [rca_run(1, "ok", derived_metrics={"a": 5.0}), rca_run(2, "not_covered", "mixed_currency")],
                         2, 3, 1, 1)

    async def span(*a, **kw):
        pass

    monkeypatch.setattr(turn, "run_why", run_why)
    c = SimpleNamespace(manifest=alpha_doc(), user=user("t1", "role_all"))
    t = SimpleNamespace(deps=SimpleNamespace(engine=None, llm=None), ctx=c, gctx=None, why_usage=[], span=span)
    sq = PlannedSubQuestion(sub_question_id="sq_1", question_span="why", route="why", query_plans=[base],
                            purposes=["rca_step"])
    card, runs = RUN(turn._why_card(t, sq, base, dt.date(2025, 3, 15)))
    assert (card.status, card.not_covered_reason, card.narrative) == ("not_covered", "mixed_currency", None)
    assert card.offered_alternative == "Show it by Region code."
    assert [r.status for r in runs] == ["not_covered"]


# ================================================================ the real engine
@pytest.fixture(scope="module")
def proc(fixture_alpha):
    p = CubeProcess(fixture_alpha).start()
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture
def world(proc, pb_db, fixture_alpha, fixture_beta):
    """world(name, model) -> (engine, tenant)."""
    runners = []

    def go(name: str, d: dict):
        eng, runner = engine_for(proc, {"alpha": fixture_alpha, "beta": fixture_beta}[name], pb_db)
        runners.append(runner)
        tenant = new_tenant()
        eng.register(tenant, 1, d)
        return eng, tenant

    try:
        yield go
    finally:
        for r in runners:
            r.close()


def joined(pack, sides, *, role="role_all", ops=(), **kw):
    eng, tenant = pack
    comb = CrossFactCombine(side_indices=list(range(len(sides))), ops=list(ops))
    return RUN(run_crossview(eng, sides, comb, user(tenant, role), ctx(tenant, policy_hash=role), **kw))


def single(pack, ir, role):
    eng, tenant = pack
    return RUN(eng.run(ir, user(tenant, role), ctx(tenant, policy_hash=role)))


def side_a(*codes, start=None, end=None, **kw) -> IRv1:
    kw.setdefault("measures", [AMOUNT])
    time = TimeRange(kind="absolute", start=start, end=end) if start else ALL
    filters = [Filter(member=CODE, op="in", values=list(codes))] if codes else []
    return IRv1(view="view_a", time=time, filters=filters, **kw)


def refused(res, code="mixed_currency"):
    assert (res.status, res.error_code, res.rows) == ("not_covered", code, [])


DIMS = [pytest.param([SEG], id="rows"), pytest.param([], id="totals")]


@pytest.mark.parametrize("dims", DIMS)
def test_a_side_with_two_currencies_is_refused(world, dims):
    res = joined(world("alpha", alpha_doc()),
                 [side_a("code_1", "code_2", dimensions=dims), side_a("code_1", dimensions=dims)], ops=["ratio"])
    refused(res)
    assert res.side_totals == {} and res.derived_metrics == {}


@pytest.mark.parametrize("dims", DIMS)
@pytest.mark.parametrize("ops", [["diff"], ["abs_diff"], ["pct_diff"], ["sum"], ["ratio"], []])
def test_two_sides_with_one_currency_each_but_not_the_same_are_refused(world, dims, ops):
    res = joined(world("alpha", alpha_doc()),
                 [side_a("code_1", dimensions=dims), side_a("code_2", dimensions=dims)], ops=ops)
    refused(res)
    assert res.side_totals == {} and res.derived_metrics == {}


PERIODS = [dict(start=dt.date(2024, 1, 1), end=dt.date(2024, 7, 1)),
           dict(start=dt.date(2024, 7, 1), end=dt.date(2025, 1, 1))]


def test_joined_rows_in_one_currency_equal_the_hand_written_sql(world, fixture_alpha):
    res = joined(world("alpha", alpha_doc()), [side_a("code_1", dimensions=[SEG], **p) for p in PERIODS],
                 ops=["diff"])
    parts = [ref(fixture_alpha, "SELECT s.seg_name, SUM(e.amount_a) FROM wh_a.events_a e LEFT JOIN wh_a.segments_a s "
                 "ON s.seg_id = e.seg_id WHERE e.region_code = 'code_1' AND e.date_a >= %s AND e.date_a < %s GROUP BY 1",
                 (p["start"], p["end"])) for p in PERIODS]
    a, b = map(dict, parts)
    assert res.status == "ok" and res.statements == 1 and res.units == {AMOUNT: ("CODE_1",)}
    assert res.columns == [SEG, f"a:{AMOUNT}", f"b:{AMOUNT}", "in_a", "in_b", "diff"]
    assert {r[0]: r[1:5] for r in res.rows} == {k: (a.get(k), b.get(k), int(k in a), int(k in b)) for k in {*a, *b}}


def test_the_joined_guard_sees_only_the_rows_of_the_user(world):
    d = alpha_doc()
    next(g for g in h.tenant(d)["row_grants"] if g["role"] == "role_a")["values"] = ["code_1"]
    pack = world("alpha", d)
    sides = [side_a(dimensions=[SEG], **p) for p in PERIODS]
    assert joined(pack, sides, role="role_a", ops=["diff"]).status == "ok"
    refused(joined(pack, sides, role="role_all", ops=["diff"]))


def _beta_sides(dims_b=(), dims_c=(), **kw) -> list[IRv1]:
    return [IRv1(view="view_b", measures=[MD], dimensions=list(dims_b), time=ALL,
                 filters=[Filter(member="flows_b.channel_b", op="eq", values=["chan_1"])], **kw),
            IRv1(view="view_c", measures=[MG], dimensions=list(dims_c), time=ALL,
                 filters=[Filter(member="ledger_b.zone_b", op="eq", values=["zone_1"])])]


KEYS = (["flows_b.entity_key"], ["ledger_b.entity_key"])


def test_two_measures_next_to_each_other_may_have_their_own_currency(world, fixture_beta):
    res = joined(world("beta", beta_doc()), _beta_sides(), role="role_b2")
    want = [ref(fixture_beta, "SELECT SUM(amount_b) FROM wh_b.flows_b WHERE channel_b = 'chan_1'")[0][0],
            ref(fixture_beta, "SELECT SUM(value_c) FROM wh_b.ledger_b WHERE zone_b = 'zone_1'")[0][0]]
    assert res.status == "ok" and [res.side_totals[0][MD], res.side_totals[1][MG]] == want
    assert unit_guard.shown_unit(res.units, MD, "unit_b") is None      # no common unit: the fixed one is not shown


@pytest.mark.parametrize("extra", [dict(rank=Rank(by=MD, n=3)), dict(order_by=[(MD, "desc")])])
def test_sides_that_are_ranked_or_ordered_by_value_need_one_currency(world, extra):
    pack = world("beta", beta_doc())
    assert joined(pack, _beta_sides(*KEYS), role="role_b2").status == "ok"
    refused(joined(pack, _beta_sides(*KEYS, **extra), role="role_b2"))


# ---------------------------------------------------------------- stock measures
def stock(world):
    return world("beta", guarded("beta", snap_b__measure_h="entity_key"))


def _stock_ir(**kw) -> IRv1:
    return IRv1(view="view_d", measures=[MH], time=ALL, **kw)


@pytest.mark.parametrize("rule", ["latest_snapshot", "last"])
def test_a_stock_total_over_two_currencies_is_refused(world, rule):
    d = guarded("beta", snap_b__measure_h="entity_key")
    h.ext_data(h.metric(d, "snap_b", "measure_h"))["semi_additive_rule"] = rule
    refused(single(world("beta", d), _stock_ir(), "role_b2"))


def test_a_stock_measure_in_one_currency_equals_the_hand_written_sql(world, fixture_beta):
    pack = stock(world)
    at = "snap_date = (SELECT MAX(snap_date) FROM wh_b.snap_b)"
    one = single(pack, _stock_ir(filters=[Filter(member=ENTITY, op="eq", values=[3])]), "role_b2")
    assert one.columns == [MH] and one.row_units == {MH: ("3",)}
    assert one.rows == ref(fixture_beta, f"SELECT balance_b FROM wh_b.snap_b WHERE {at} AND entity_key = 3")
    by = single(pack, _stock_ir(dimensions=[ENTITY]), "role_b2")
    assert by.status == "ok" and dict(by.rows) == dict(ref(
        fixture_beta, f"SELECT entity_key, balance_b FROM wh_b.snap_b WHERE {at}"))


def test_the_stock_guard_reads_the_rows_of_the_snapshot_day_only(world, fixture_beta):
    day = dt.date(FAR, 1, 15)
    with extra_rows(fixture_beta, [(21, day, 7)]):
        res = single(stock(world), _stock_ir(), "role_b2")
    assert res.status == "ok" and [float(r[0]) for r in res.rows] == [7.0] and res.row_units == {MH: ("21",)}


# ---------------------------------------------------------------- no guard column: the SQL stays
def test_joined_and_stock_measures_without_a_guard_column_keep_their_sql(world):
    d = beta_doc()
    h.ext_data(h.metric(d, "ledger_b", "measure_g")).pop("currency_column")
    sides = [IRv1(view="view_b", measures=[ME], dimensions=KEYS[0], time=ALL),
             IRv1(view="view_c", measures=[MG], dimensions=KEYS[1], time=ALL)]
    sqls = []
    for model in (doc("beta"), d):
        pack = world("beta", model)
        got = [joined(pack, sides, role="role_b2"), single(pack, _stock_ir(), "role_b2")]
        assert [r.status for r in got] == ["ok", "ok"]
        sqls.append([r.sql for r in got])
    assert sqls[0] == sqls[1]


# ---------------------------------------------------------------- rows that only the test uses
@contextmanager
def events(dsn, rows):
    """rows: [(id, day, code, amount)] in F-alpha, deleted afterwards."""
    with psycopg.connect(admin_dsn_of(dsn), autocommit=True) as conn:
        conn.cursor().executemany("INSERT INTO wh_a.events_a (event_id, date_a, region_code, amount_a, qty_a) "
                                  "VALUES (%s, %s, %s, %s, 1)", rows)
    try:
        yield
    finally:
        with psycopg.connect(admin_dsn_of(dsn), autocommit=True) as conn:
            conn.execute("DELETE FROM wh_a.events_a WHERE event_id = ANY(%s)", ([r[0] for r in rows],))


def test_a_top_n_is_refused_when_only_the_cut_rows_have_another_currency(world, fixture_alpha):
    """The first two rows are both code_1; the third one, which the limit cuts away, is code_2."""
    rows = [(9_800_001, dt.date(FAR, 1, 1), "code_1", 300), (9_800_002, dt.date(FAR, 1, 2), "code_1", 200),
            (9_800_003, dt.date(FAR, 1, 3), "code_2", 100)]
    ir = side_a(start=dt.date(FAR, 1, 1), end=dt.date(FAR, 2, 1), time_grain="day", order_by=[(AMOUNT, "desc")],
                limit=1)
    with events(fixture_alpha, rows):
        pack = world("alpha", alpha_doc())
        refused(single(pack, ir, "role_all"))
        ok = single(pack, ir.model_copy(update={"filters": side_a("code_1").filters}), "role_all")
    assert ok.status == "ok" and ok.truncated and len(ok.rows) == 1


@pytest.mark.parametrize("tool,args", [("compare_periods", {}), ("slice_by_dimension", {"dimension": SEG, "top_n": 3})])
def test_a_why_step_over_two_currencies_is_refused(world, fixture_alpha, tool, args):
    """Each period has one currency, but not the same one."""
    rows = [(9_810_001, dt.date(FAR, 5, 5), "code_1", 30), (9_810_002, dt.date(FAR, 4, 5), "code_2", 20)]
    a, b = (TimeRange(kind="absolute", start=dt.date(FAR, m, 1), end=dt.date(FAR, m + 1, 1)) for m in (5, 4))
    base = IRv1(view="view_a", measures=[AMOUNT], time=a,
                compare=Compare(kind="arbitrary_periods", period_a=a, period_b=b))
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        with events(fixture_alpha, rows):
            d = alpha_doc()
            eng, tenant = world("alpha", d)
            who = user(tenant, "role_all")
            settings = w.ctx("alpha").settings
            rc = rca_tools.RcaContext(engine=eng, ctx=SimpleNamespace(manifest=d, user=who, settings=settings),
                                      gctx=ctx(tenant), loop=loop, baseline=base, today=dt.date(FAR, 6, 15))
            out = getattr(rca_tools, tool)(rc, {"measure": AMOUNT, **args})
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
        loop.close()
    assert out == {"error": "mixed_currency"} and rc.stop == "mixed_currency"
    assert [(r.status, r.derived_metrics) for r in rc.runs] == [("not_covered", {})]
