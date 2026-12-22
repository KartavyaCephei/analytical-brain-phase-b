"""v1.1 Task 20 (MEA-1 to MEA-4): a sum or difference of additive aggregates, a count as a stock measure and the stock
rules `first` and `avg` equal hand-written SQL, as a total, by category and by month; or they are refused.

Made-up companies and the synthetic fixture beta only. Expected rows come from the SQL written here by hand."""
from __future__ import annotations

import asyncio
import datetime as dt
from decimal import Decimal
from types import SimpleNamespace
from typing import get_args

import pytest
import yaml

from phase_b import config
from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter, Having, IRv1, Rank, Share, TimeRange
from phase_b.contracts.s1_ext import MeasureExt
from phase_b.engine import capabilities as cap
from phase_b.engine import semi_additive as semi
from phase_b.engine.base import CompiledQuery
from phase_b.engine.cube import translate
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import disclosures, notes
from phase_b.flow.b10_shape import TIME_KEY
from phase_b.flow.b14_answer import _how_made
from phase_b.gateway import guard
from phase_b.index import policy
from phase_b.s1 import measure_shapes as shapes
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures import world4d_shape as w
from tests.fixtures.companies import load_company, tenant_of
from tests.fixtures.world4f import card
from tests.step3b_common import ctx, doc, engine_for, new_tenant, ref, user
from tests.test_measure_shapes import NoWarehouse, NoWarehouseRunner, with_metric
from tests.test_step3c_semi_additive import extra_rows
from tests.test_step3c_sql_checks import DIALECTS, IN12, _check, _ph, _policies, _q, _refused, _tbl
from tests.test_step4d_shape_step import FakeEngine, _ok, go, make
from tests.test_v11_companies import engine_of, normal, warehouses  # noqa: F401 - fixture
from tests.test_v1_engine import FakeProcess

RUN = asyncio.run
ALL = TimeRange(kind="all_time")


# ================================================================ models: the companies with a few more measures
def with_measures(model: dict, view: str, dataset: str, *measures: tuple) -> dict:
    """`measures`: (name, SQL, extension data), added to the dataset and to the view."""
    for name, sql, data in measures:
        h.dataset(model, dataset)["metrics"].append({
            "name": name, "expression": {"sql": sql}, "datatype": "Decimal",
            "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": data}]})
        next(v for v in h.views(model) if v["name"] == view)["measures"].append(f"{dataset}.{name}")
    return model


def stock(rule: str, **kw) -> dict:
    return {"additivity": "semi_additive", "semi_additive_rule": rule, **kw}


ADD = {"additivity": "additive"}
OTHER_LOANS = "SUM(principal) - SUM(CASE WHEN loan_purpose = 'vehicle' THEN principal END)"
METALS_GAP = "SUM(gross_amount) - SUM(CASE WHEN desk_name = 'metals' THEN gross_amount END)"


def model_of(name: str) -> dict:
    model = h.clone(load_company(name, None).model)
    if name == "shop":
        return with_measures(model, "sales", "order_lines",
                             ("net_sales", "SUM(line_value) - SUM(refunded_value)", ADD),
                             ("value_and_lines", "SUM(line_value) + SUM(refunded_value) - COUNT(*)", ADD))
    if name == "bank":
        with_measures(model, "lending", "loan_book", ("other_loans", OTHER_LOANS, {**ADD, "unit": "EUR"}))
        return with_measures(model, "deposits", "daily_position", ("open_accounts", "COUNT(*)", stock("latest_snapshot")),
                             ("mean_balance", "SUM(closing_balance)", stock("avg", unit="EUR")))
    if name == "hospital":
        return with_measures(model, "census", "open_case_census", ("wards_counted", "COUNT(*)", stock("last")),
                             ("cases_at_start", "SUM(open_cases)", stock("first")),
                             ("cases_on_average", "SUM(open_cases)", stock("avg")))
    guarded = {"currency_column": "currency_code"}
    return with_measures(model, "trading", "trade_entries", ("gap_to_metals", METALS_GAP, {**ADD, **guarded}))


def beta_model() -> dict:
    return with_measures(doc("beta"), "view_d", "snap_b", ("at_start", "SUM(balance_b)", stock("first")),
                         ("on_average", "SUM(balance_b)", stock("avg")), ("rows_now", "COUNT(*)", stock("last")))


# ================================================================ needs the database: equal to hand-written SQL
@pytest.fixture(scope="module")
def company(warehouses, pb_db):                                             # noqa: F811
    """(name, IR, user key) -> the result; the DSN of the company is company.dsn(name). It publishes on first use."""
    made = {}

    def run(name: str, ir: IRv1, who: str = "all"):
        if name not in made:
            made[name] = w4.publish_doc(SimpleNamespace(dsn=warehouses(name)), pb_db, model_of(name),
                                        tenant=tenant_of(name))
        pub = made[name]
        with engine_of(warehouses(name), pb_db, pub) as engine:
            return RUN(engine.run(ir, load_company(name, None).users[who], ctx(pub.tenant, pub.version)))

    run.dsn = warehouses
    return run


def same(res, columns: list[str], expected: list[tuple]) -> None:
    assert res.status == "ok", res
    at = [res.columns.index(c) for c in columns]
    got = [tuple(v.date() if isinstance(v, dt.datetime) else v for v in (r[i] for i in at)) for r in res.rows]
    assert expected and normal(got) == normal(expected)


SALES = "wh_shop.order_lines l LEFT JOIN wh_shop.orders o ON o.order_no = l.order_no " \
        "LEFT JOIN wh_shop.products p ON p.sku = l.sku"
LOANS = "wh_bank.loan_book l LEFT JOIN wh_bank.branch_office b ON b.branch_code = l.booking_branch"
NET, OTHER = "SUM(l.line_value) - SUM(l.refunded_value)", \
    "SUM(l.principal) - SUM(CASE WHEN l.loan_purpose = 'vehicle' THEN l.principal END)"
# company, view, measure, SQL of the value, FROM, dimension, SQL of the dimension, SQL of the date, time member
COMBINED = [("shop", "sales", "order_lines.net_sales", NET, SALES, "products.category_code", "p.category_code",
             "o.placed_on", "orders.placed_on"),
            ("shop", "sales", "order_lines.value_and_lines", "SUM(l.line_value) + SUM(l.refunded_value) - COUNT(*)",
             SALES, "products.category_code", "p.category_code", "o.placed_on", "orders.placed_on"),
            ("bank", "lending", "loan_book.other_loans", OTHER, LOANS, "branch_office.branch_label", "b.branch_label",
             "l.paid_out_on", "loan_book.paid_out_on")]


@pytest.mark.parametrize("name,view,measure,value,source,dim,dim_sql,day,time_dim", COMBINED)
def test_a_combined_measure_as_total_by_category_and_by_month(company, name, view, measure, value, source, dim,
                                                              dim_sql, day, time_dim):
    dsn = company.dsn(name)
    base = dict(view=view, measures=[measure], time=TimeRange(kind="all_time", time_dim=time_dim))
    same(company(name, IRv1(**base)), [measure], ref(dsn, f"SELECT {value} FROM {source}"))
    groups = ref(dsn, f"SELECT {dim_sql}, {value} FROM {source} GROUP BY 1")
    same(company(name, IRv1(**base, dimensions=[dim])), [dim, measure], groups)
    same(company(name, IRv1(**base, time_grain="month")), [time_dim, measure],
         ref(dsn, f"SELECT date_trunc('month', {day})::date, {value} FROM {source} GROUP BY 1"))
    if name == "bank":          # two branches have no vehicle loan: blank as in SQL, so the groups do not add up
        assert sum(v is None for _, v in groups) == 2
        assert sum(v for _, v in groups if v is not None) != ref(dsn, f"SELECT {value} FROM {source}")[0][0]


def test_a_group_filter_on_a_combined_measure(company):
    m, dim = "loan_book.other_loans", "branch_office.branch_label"
    ir = IRv1(view="lending", measures=[m], dimensions=[dim], time=ALL, having=[Having(measure=m, op="gt", values=[5000])])
    same(company("bank", ir), [dim, m], ref(company.dsn("bank"), f"SELECT b.branch_label, {OTHER} FROM {LOANS} "
                                                                 f"GROUP BY 1 HAVING {OTHER} > 5000"))


def test_a_combined_measure_over_two_currencies_is_refused(company):
    m, market = "trade_entries.gap_to_metals", "trade_entries.market_name"
    res = company("multi_country", IRv1(view="trading", measures=[m], time=ALL))
    assert (res.status, res.error_code, res.rows) == ("not_covered", "mixed_currency", [])
    one = IRv1(view="trading", measures=[m], time=ALL, filters=[Filter(member=market, op="eq", values=["Saltmere"])])
    same(company("multi_country", one), [m], ref(company.dsn("multi_country"), "SELECT SUM(gross_amount) - SUM(CASE WHEN "
         "desk_name = 'metals' THEN gross_amount END) FROM wh_multi.trade_entries WHERE market_name = 'Saltmere'"))


CENSUS = "wh_hosp.open_case_census c LEFT JOIN wh_hosp.wards w ON w.ward_ref = c.ward_ref"
DAILY = f"(SELECT w.specialty AS g, c.census_date AS d, SUM(c.open_cases) AS v FROM {CENSUS} GROUP BY 1, 2) s"
SINCE_6 = TimeRange(kind="absolute", start=dt.date(2025, 4, 6), end=dt.date(2025, 5, 1))      # no census on the 6th


def test_stock_rules_on_the_hospital_census(company):
    """No ward was counted on 6 April and one ward was not counted on the last day."""
    dsn, spec, ds = company.dsn("hospital"), "wards.specialty", "open_case_census"

    def ask(measure, **kw):
        return company("hospital", IRv1(**{"view": "census", "measures": [f"{ds}.{measure}"], "time": ALL, **kw}))

    average = ask("cases_on_average")
    same(average, [f"{ds}.cases_on_average"], ref(
        dsn, "SELECT AVG(v) FROM (SELECT SUM(open_cases) AS v FROM wh_hosp.open_case_census GROUP BY census_date) s"))
    assert average.notes == [f"{ds}.cases_on_average: average over 9 snapshot days"]
    average = ask("cases_on_average", dimensions=[spec])
    same(average, [spec, f"{ds}.cases_on_average"], ref(dsn, f"SELECT g, AVG(v) FROM {DAILY} GROUP BY 1"))
    assert average.notes == [f"{ds}.cases_on_average: average over 8 to 9 snapshot days"]
    same(ask("cases_on_average", dimensions=[spec], having=[Having(measure=f"{ds}.cases_on_average", op="gt", values=[11.2])]),
         [spec, f"{ds}.cases_on_average"], ref(dsn, f"SELECT g, AVG(v) FROM {DAILY} GROUP BY 1 HAVING AVG(v) > 11.2"))
    same(ask("cases_at_start", time=SINCE_6, dimensions=[spec]), [spec, f"{ds}.cases_at_start"], ref(
        dsn, f"SELECT w.specialty, SUM(c.open_cases) FROM {CENSUS} WHERE c.census_date = '2025-04-07' GROUP BY 1"))
    # each ward on its own last day: all four are counted
    same(ask("wards_counted"), [f"{ds}.wards_counted"], [(4,)])


def test_a_limited_user_gets_stock_values_of_the_allowed_rows_only(company):
    dsn, ds = company.dsn("bank"), "daily_position"
    for measure, value in (("open_accounts", "SELECT COUNT(*) FROM wh_bank.daily_position WHERE booking_branch = "
                                             "'BR-SUED' AND position_date = '2025-03-20'"),
                           ("mean_balance", "SELECT AVG(v) FROM (SELECT SUM(closing_balance) AS v FROM wh_bank."
                                            "daily_position WHERE booking_branch = 'BR-SUED' GROUP BY position_date) s")):
        res = company("bank", IRv1(view="deposits", measures=[f"{ds}.{measure}"], time=ALL), "branch_officer")
        same(res, [f"{ds}.{measure}"], ref(dsn, value))


Y2024 = "s.snap_date >= '2024-01-01' AND s.snap_date < '2025-01-01'"
MONTH = "date_trunc('month', s.snap_date)"


def _picked(pick: str, value: str, by_month: bool) -> str:
    """Each entity on its own first or last day of the period, then one value over the entities."""
    same_month = f" AND date_trunc('month', x.snap_date) = {MONTH}" if by_month else ""
    return (f"SELECT {MONTH + '::date, ' if by_month else ''}{value} FROM wh_b.snap_b s WHERE {Y2024} AND s.snap_date = "
            f"(SELECT {pick}(x.snap_date) FROM wh_b.snap_b x WHERE x.entity_key = s.entity_key AND x.snap_date >= "
            f"'2024-01-01' AND x.snap_date < '2025-01-01'{same_month}){' GROUP BY 1' if by_month else ''}")


def _mean(by_month: bool) -> str:
    daily = f"(SELECT s.snap_date, SUM(s.balance_b) AS v FROM wh_b.snap_b s WHERE {Y2024} GROUP BY 1) s"
    return f"SELECT {MONTH + '::date, ' if by_month else ''}AVG(v) FROM {daily}{' GROUP BY 1' if by_month else ''}"


def test_first_average_and_count_by_month_with_entities_that_start_later(pb_db, fixture_beta):
    """Two entities have only a row in the middle of March: each has its own first day, and March has two days."""
    year = TimeRange(kind="absolute", start=dt.date(2024, 1, 1), end=dt.date(2025, 1, 1))
    later = [(e, dt.date(2024, 3, 15), Decimal("1000.00")) for e in (21, 22)]
    proc = CubeProcess(fixture_beta).start()
    try:
        engine, runner = engine_for(proc, fixture_beta, pb_db)
        tenant = new_tenant()
        engine.register(tenant, 1, beta_model())
        with extra_rows(fixture_beta, later):
            for measure, sql in (("at_start", lambda m: _picked("MIN", "SUM(s.balance_b)", m)), ("on_average", _mean),
                                 ("rows_now", lambda m: _picked("MAX", "COUNT(*)", m))):
                for grain in (None, "month"):
                    ir = IRv1(view="view_d", measures=[f"snap_b.{measure}"], time=year, time_grain=grain)
                    res = RUN(engine.run(ir, user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant())))
                    columns = [*(["snap_b.snap_date"] if grain else []), f"snap_b.{measure}"]
                    same(res, columns, ref(fixture_beta, sql(grain is not None)))
        runner.close()
    finally:
        proc.stop()


# ================================================================ one list of shapes (no database from here on)
def test_the_list_the_loader_the_translator_and_the_capability_table_agree():
    rules = set(get_args(get_args(MeasureExt.model_fields["semi_additive_rule"].annotation)[0]))
    assert rules == set(shapes.SEMI_ADDITIVE_RULES) == {
        k.split(":")[1] for k in cap.MODEL_SETTINGS if k.startswith("semi_additive_rule:")}
    assert {r for *_, r in shapes.SUPPORTED_EXAMPLES if r} == rules
    assert {e[0] for e in shapes.SUPPORTED_EXAMPLES} == set(shapes.SHAPES)
    adds_up = {"SUM(amount_a)", "COUNT(*)", "COUNT(1)", "COUNT(qty_a)"}
    for dialect in ("postgres", "tsql"):
        for kind, sql, additivity, rule in shapes.SUPPORTED_EXAMPLES:
            model, mid = with_metric(sql, additivity, rule)
            assert shapes.classify(sql, additivity, rule, dialect).kind == kind, sql
            with pytest.raises(NoWarehouse):                            # past every refusal without a statement
                load(model, NoWarehouseRunner(dialect))
            assert translate.model_skipped(model, dialect) == []
            assert (rule is None) or cap.setting(f"semi_additive_rule:{rule}") is None
            got = cap.measure_type(policy.get_model(model), mid, dialect)
            assert (got == "stock") == (additivity == "semi_additive"), sql
            assert (got == "additive") == (kind == "scaled_sum" or additivity == "additive" and sql in adds_up), sql


@pytest.mark.parametrize("sql", ["SUM(a) - SUM(b)", "SUM(a) + SUM(b)", "SUM(a) - (SUM(b) - COUNT(*))", "COUNT(*) - COUNT(a)"])
def test_a_sum_or_difference_of_additive_aggregates_is_a_combined_sum(sql):
    assert shapes.classify(sql, "additive", None).kind == "combined_sum"


@pytest.mark.parametrize("sql", ["SUM(a) - AVG(b)", "SUM(a) - MAX(b)", "SUM(a) - COUNT(DISTINCT b)", "SUM(a) + 1",
                                 "SUM(a) * SUM(b)", "SUM(a) - b", "SUM(a) - SUM(b) FILTER (WHERE c > 0)",
                                 "SUM(a) - SUM(b) OVER ()"])
def test_other_expressions_declared_additive_stay_refused(sql):
    assert shapes.classify(sql, "additive", None).reason == "compound_additive_expression"


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
@pytest.mark.parametrize("sql", ["MEDIAN(amount_a)", "STDDEV(amount_a)", "STDEV(amount_a)", "STDEVP(amount_a)",
                                 "PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY amount_a)",
                                 "SUM(amount_a) / NULLIF(STDEVP(qty_a), 0)"])
def test_median_and_standard_deviation_are_refused_with_name_and_reason(dialect, sql):
    model, mid = with_metric(sql, "non_additive")
    runner = NoWarehouseRunner(dialect)
    with pytest.raises(LoaderRefusal) as e:
        load(model, runner)
    assert (e.value.code, e.value.detail["member"], e.value.detail["reason"], runner.calls) == \
        ("measure_shape_not_supported", mid, "aggregate_not_supported", 0)
    assert e.value.detail["explanation"] == shapes.REASONS["aggregate_not_supported"]


def test_a_distinct_count_is_no_stock_measure():
    assert shapes.classify("COUNT(DISTINCT a)", "semi_additive", "last").reason == "semi_additive_not_a_sum"


@pytest.mark.parametrize("rule", ["first", "avg"])
def test_a_rule_that_is_turned_off_is_refused_at_publish_with_the_name(monkeypatch, rule):
    monkeypatch.setattr(config, "FEATURES_OFF", frozenset({f"semi_additive_{rule}"}))
    model, mid = with_metric("SUM(balance_b)", "semi_additive", rule)
    with pytest.raises(LoaderRefusal) as e:
        load(model, NoWarehouseRunner("postgres"))
    assert (e.value.code, e.value.detail["member"]) == (f"deferred_feature:semi_additive_{rule}", mid)


# ================================================================ code never adds the group values (MEA-3)
def test_a_combined_measure_is_never_summed_by_code():
    info = policy.get_model(model_of("bank"))
    combined = "loan_book.other_loans"
    assert info.metric_ext(combined).additivity == "non_additive"          # what facts, shares and gap filling read
    assert info.metric_ext("loan_book.principal_total").additivity == "additive"
    assert cap.op_refusal(info, "sum", [combined]) == cap.NON_ADDITIVE_OP and cap.op_refusal(info, "diff", [combined]) is None


def test_both_inputs_go_to_cube_and_the_currency_is_guarded():
    cubes = yaml.safe_load(translate.to_cube_model(model_of("multi_country")))["cubes"]
    made = {m["name"]: m for m in cubes[0]["measures"]}
    assert made["gap_to_metals"]["sql"] == "{agg__gap_to_metals__0} - {agg__gap_to_metals__1}"
    assert [made[f"agg__gap_to_metals__{i}"]["type"] for i in (0, 1)] == ["sum", "sum"]
    assert {f"grd__currency_code__{p}" for p in ("lo", "hi", "blank")} <= set(made)


def _combined_beta(model: dict, name: str) -> None:
    ds, metric = w.measure(name).split(".")
    h.metric(model, ds, metric)["expression"]["sql"] = "SUM(amount_b) - COUNT(amount_b)"


def _shaped(ir, rows, columns, total):
    step, _, gctx = make(FakeEngine(results=[_ok([(total,)], [w.measure("beta")])]))
    context = w.ctx("beta", None, _combined_beta)
    return RUN(go(step, context, gctx, ir, rows, columns)), context


def test_the_remainder_row_of_a_combined_measure_has_no_value_and_says_so():
    m, d = w.measure("beta"), w.dim_of("beta")
    ir = w.make_ir("beta", dimensions=[d], rank=Rank(by=m, n=1), share=Share(measure=m, by=d))
    out, context = _shaped(ir, [("c0", 60.0), ("c1", 30.0), ("c2", None)], [d, m], 80.0)
    assert [(r[m], r["share"]) for r in out.rows] == [(60.0, 0.75), (None, None)]
    said = disclosures.shown(_how_made(context, card(), [out.run], dt.datetime.now(dt.timezone.utc)))
    assert disclosures.TEXTS["remainder_not_added"] in said and disclosures.TEXTS["remainder"] not in said


def test_a_month_without_rows_stays_blank_for_a_combined_measure():
    m, t = w.measure("beta"), w.W["beta"].fact + "." + w.W["beta"].time_field
    ir = w.make_ir("beta", time_grain="month", time=TimeRange(kind="absolute", start=dt.date(2025, 1, 1),
                                                              end=dt.date(2025, 4, 1), time_dim=t))
    out, _ = _shaped(ir, [(dt.date(2025, 1, 1), 60.0), (dt.date(2025, 3, 1), 70.0)], [t, m], None)
    assert [(r[TIME_KEY], r[m]) for r in out.rows] == [("2025-01-01", 60.0), ("2025-02-01", None), ("2025-03-01", 70.0)]


# ================================================================ the SQL of the stock rules
V, M = "view_d", "snap_b.measure_h"
DAY, VAL, ENT, KIND = (f"{V}.snap_b__{x}" for x in ("snap_date.day", "measure_h", "entity_key", "kind"))


def _built(dialect: str, rule: str, *, where: bool = True, **kw):
    """`build` on a text in the form of Cube's own, with the row policy on the governed table."""
    e, region = _q(dialect, "e"), f"{_q(dialect, 'e')}.{_q(dialect, 'region_code')}"
    allowed = f" WHERE ({region} IN ({_ph(dialect, 1)}, {_ph(dialect, 2)}))" if where else ""
    text = (f"SELECT {region} AS {_q(dialect, 'kind')}, {e}.{_q(dialect, 'day')} AS {_q(dialect, 'd_day')}, "
            f"SUM({e}.{_q(dialect, 'amount')}) AS {_q(dialect, 'val')}, {region} AS {_q(dialect, 'ent')} "
            f"FROM {_tbl(dialect)} AS {e}{allowed} GROUP BY {region}, {e}.{_q(dialect, 'day')}")
    compiled = SimpleNamespace(sql=text, params=["code_1", "code_2"],
                               alias_to_member={"kind": KIND, "d_day": DAY, "val": VAL, "ent": ENT})
    keys = (ENT,) if rule in ("first", "last") else ()
    plan = semi.Plan(rule, (M,), (VAL,), DAY[:-4], kw.pop("grain", None), keys, (ENT,), ("snap_b.kind",), (),
                     kw.pop("limit", None), "mon", **kw)
    return semi.build(compiled, dialect, plan)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_each_rule_picks_its_own_rows(dialect):
    day, value, ent = (_q(dialect, x) for x in ("d_day", "val", "ent"))
    first, _, _ = _built(dialect, "first")
    assert f"MIN({day}) OVER (PARTITION BY {ent})" in first and f"SUM({value})" in first
    last, _, _ = _built(dialect, "last")
    assert last == first.replace(f"MIN({day}) OVER", f"MAX({day}) OVER")
    average, ids, meta = _built(dialect, "avg")
    assert f"AVG(1.0 * {value}) AS {value}" in average and f"COUNT({value})" in average      # 1.0: T-SQL cuts an int
    assert f"WHERE {day} IS NOT NULL GROUP BY" in average and f"SUM({value}) AS" not in average.split("cq__pick")[-1]
    assert ids == ("snap_b.kind", M) and (meta.tail, meta.days_for, meta.notes_for) == (2, (M,), ())


@pytest.mark.parametrize("rule", ["first", "avg"])
@pytest.mark.parametrize("dialect", DIALECTS)
def test_the_gateway_and_the_policy_check_accept_the_text_only_with_the_row_policy(dialect, rule):
    kw = dict(having=((M, "gt", "54321"),), limit=5, grain="month")
    sql, _, _ = _built(dialect, rule, **kw)
    params = ["code_1", "code_2", "54321"]
    assert "54321" not in sql
    value = f"AVG(1.0 * {_q(dialect, 'val')})" if rule == "avg" else f"SUM({_q(dialect, 'val')})"
    assert f"HAVING ({value} > CAST({_ph(dialect, 3)} AS" in sql
    guard.check(sql, dialect)
    guard.add_row_limit(sql, dialect, 1000)
    _check(sql, params, dialect, _policies([IN12]))
    _refused(_built(dialect, rule, where=False, **kw)[0], params, dialect, _policies([IN12]))


def test_the_currency_guard_reads_every_averaged_day():
    lo = f"{V}.grd__snap_b__kind__blank"
    sql, _, _ = semi.build(
        SimpleNamespace(sql='SELECT "e"."d" AS "d_day", SUM("e"."v") AS "val", COUNT("e"."c") AS "blank" FROM t AS "e" GROUP BY 1',
                        params=[], alias_to_member={"d_day": DAY, "val": VAL, "blank": lo}), "postgres",
        semi.Plan("avg", (M,), (VAL,), DAY[:-4], None, (), (), (), (), None, "mon", guard_members=(lo,)))
    assert 'SUM("blank") AS "blank"' in sql and '"d_day" = ' not in sql


# ================================================================ the number of days is shown (MEA-2)
def _executed(rows):
    engine = CubeEngine(FakeProcess(), lambda: None)

    async def answer(*a, **kw):
        return SimpleNamespace(rows=rows, executed_sql="", from_cache=False)

    engine._gateway = SimpleNamespace(run=answer)
    meta = _built("postgres", "avg")[2]
    return RUN(engine.execute(CompiledQuery("", [], "postgres", [V], ("snap_b.kind", M), semi=meta), ctx("t1")))


def test_the_days_of_an_average_reach_the_card_as_a_sentence():
    res = _executed([("a", 5.0, 20, 9), ("b", 4.0, 20, 8), ("c", None, 20, 0)])
    assert res.rows == [("a", 5.0), ("b", 4.0), ("c", None)]
    assert res.notes == [f"{M}: average over 8 to 9 snapshot days"]
    labels = notes.snapshot_note([*res.notes, "x: latest snapshot 2024-12-31"])
    assert labels == {"note:snapshot_days": "8 to 9", "note:latest_snapshot": "2024-12-31"}
    assert disclosures.TEXTS["snapshot_days"].format(v="8 to 9").endswith("8 to 9")
    assert _executed([("a", 5.0, 20, 9)]).notes == [f"{M}: average over 9 snapshot days"]
    assert _executed([("c", None, 20, 0)]).notes == []
    cut = _executed([("a", 5.0, LIMITS.semi_additive_inner_cap, 9)])
    assert (cut.error_code, cut.rows) == ("semi_additive_inner_truncated", [])
