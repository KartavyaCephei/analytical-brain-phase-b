"""Engine gap from the live check (owner, 19 Dec 2026): an ADDITIVE measure of the form SUM(col) / constant (a unit
conversion, e.g. kilograms to tonnes) was skipped by the translator ("compound_additive_expression") and could not be
queried. It is now a Cube `number` measure over one hidden SUM helper, in both dialects, so the warehouse expression
keeps its exact meaning (the constant is applied after the grouping, like the model's SQL). Anything else that mixes
aggregates in an additive measure stays skipped. Synthetic F-alpha / F-beta fixtures only (spec 0.1)."""
from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
import yaml

from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.engine import rls
from phase_b.engine.cube import translate as t
from phase_b.engine.cube.process import CubeProcess
from tests.fixtures import helpers as h
from tests.step3b_common import ctx, doc, engine_for, new_tenant, ref, sort_rows, tables, user

RUN = asyncio.run


def with_metric(d: dict, dataset: str, view: str, name: str, sql: str, *, additivity: str = "additive") -> dict:
    """The fixture model plus one metric on `dataset`, listed in `view`."""
    ds = next(x for x in d["datasets"] if x["name"] == dataset)
    ds.setdefault("metrics", []).append({
        "name": name, "expression": {"sql": sql}, "datatype": "Decimal",
        "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"unit": "unit_t", "additivity": additivity}}]})
    v = next(x for x in h.views(d) if x["name"] == view)
    v["measures"].append(f"{dataset}.{name}")
    return d


def alpha_t(sql: str = "SUM(amount_a) / 1000", **kw) -> dict:
    return with_metric(doc("alpha"), "events_a", "view_a", "measure_t", sql, **kw)


def _cube(d: dict, dialect: str = "postgres") -> dict:
    m = yaml.safe_load(t.to_cube_model(d, dialect))
    return next(c for c in m["cubes"] if c["name"] == "events_a")


# ---------------------------------------------------------------- the translator (both dialects)
@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
@pytest.mark.parametrize("sql,needle", [("SUM(amount_a) / 1000", "/ 1000"), ("SUM(amount_a) * 0.001", "* 0.001"),
                                        ("(SUM(amount_a)) / 1000.0", "/ 1000.0")])
def test_sum_over_a_constant_is_a_number_measure_over_one_hidden_sum(dialect, sql, needle):
    d = alpha_t(sql)
    assert "events_a.measure_t" not in [m for m, _ in t.model_skipped(d, dialect)]
    ev = _cube(d, dialect)
    m = next(x for x in ev["measures"] if x["name"] == "measure_t")
    assert m["type"] == "number" and needle in m["sql"] and m["meta"]["additivity"] == "additive"
    helpers = [x for x in ev["measures"] if x["name"].startswith("agg__measure_t__")]
    assert len(helpers) == 1 and helpers[0]["type"] == "sum" and helpers[0]["public"] is False
    assert "amount_a" in helpers[0]["sql"] and "{" + helpers[0]["name"] + "}" in m["sql"]
    assert "events_a.measure_t" in t.available_members(d, dialect)["view_a"]


@pytest.mark.parametrize("sql", ["SUM(amount_a) / SUM(qty_a)",      # two aggregates: not a unit conversion
                                 "SUM(amount_a) + 1",                 # not a scaling
                                 "SUM(amount_a) / 0",                 # division by zero
                                 "1000 / SUM(amount_a)",              # constant over the sum
                                 "AVG(amount_a) / 1000",              # only SUM is additive
                                 "SUM(amount_a) / qty_a"])            # a column, not a constant
def test_other_compound_additive_expressions_stay_skipped(sql):
    skipped = dict(t.model_skipped(alpha_t(sql)))
    assert skipped.get("events_a.measure_t") == "compound_additive_expression"


# ---------------------------------------------------------------- end to end on the fixtures (Postgres)
@pytest.fixture(scope="module")
def proc(fixture_alpha):
    p = CubeProcess(fixture_alpha).start()
    try:
        yield p
    finally:
        p.stop()


def _engine(proc, dsn, pb_db, d):
    eng, runner = engine_for(proc, dsn, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, d)
    return eng, runner, tenant


def test_alpha_total_and_breakdown_equal_the_reference_sql(proc, pb_db, fixture_alpha):
    d = alpha_t()
    eng, runner, tenant = _engine(proc, fixture_alpha, pb_db, d)
    try:
        table = tables(d)["events_a"]
        total = RUN(eng.run(IRv1(view="view_a", measures=["events_a.measure_t"], time=TimeRange(kind="all_time")),
                            user(tenant, "role_all"), ctx(tenant)))
        assert total.status == "ok"
        (expected,), = ref(fixture_alpha, f"SELECT SUM(amount_a) / 1000 FROM {table}")
        assert Decimal(str(total.rows[0][-1])) == pytest.approx(expected)
        by = RUN(eng.run(IRv1(view="view_a", measures=["events_a.measure_t"], dimensions=["events_a.region_code"],
                              time=TimeRange(kind="all_time")), user(tenant, "role_all"), ctx(tenant)))
        expected_rows = ref(fixture_alpha, f"SELECT region_code, SUM(amount_a) / 1000 FROM {table} GROUP BY 1")
        got = {r[0]: float(r[1]) for r in by.rows}
        assert got == pytest.approx({r[0]: float(r[1]) for r in expected_rows}) and len(got) == len(expected_rows)
    finally:
        runner.close()


def test_beta_total_equals_the_reference_sql(proc, pb_db, fixture_beta):
    d = with_metric(doc("beta"), "flows_b", "view_b", "measure_t", "SUM(amount_b) / 1000")
    eng, runner, tenant = _engine(proc, fixture_beta, pb_db, d)
    try:
        res = RUN(eng.run(IRv1(view="view_b", measures=["flows_b.measure_t", "flows_b.measure_d"],
                               time=TimeRange(kind="all_time")), user(tenant, "role_b2"), ctx(tenant)))
        assert res.status == "ok"
        # view_b has the default filter channel_b IS NOT NULL (fixture model), so the reference has it too
        (expected,), = ref(fixture_beta, f"SELECT SUM(amount_b) / 1000 FROM {tables(d)['flows_b']} "
                                         "WHERE channel_b IS NOT NULL")
        scaled, plain = (float(v) for v in res.rows[0][-2:])
        assert scaled == pytest.approx(float(expected)) and scaled == pytest.approx(plain / 1000)
    finally:
        runner.close()


# ---------------------------------------------------------------- T-SQL compiles (no live T-SQL warehouse)
def test_tsql_compiles_the_scaled_sum():
    from phase_b.engine.cube.client import CubeClient
    p = CubeProcess(engine="mssql").start()
    try:
        d, tenant = alpha_t(), new_tenant()
        p.register_model(tenant, 1, t.to_cube_model(d, "tsql"))
        sc = rls.security_context(d, user(tenant, "role_all"), ["view_a"], tenant, 1)
        q = t.ir_to_cube_query(IRv1(view="view_a", measures=["events_a.measure_t"], time=TimeRange(kind="all_time")),
                               d, dialect="tsql")
        sql = CubeClient(p).sql(q, p.token(sc)).sql
        assert "/ 1000" in sql and "sum(" in sql.lower()
    finally:
        p.stop()
