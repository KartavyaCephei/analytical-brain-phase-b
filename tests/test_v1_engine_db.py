"""v1.0 lane "engine and semantic model": the database tests of the review blockers, on both synthetic fixtures
(F-alpha, F-beta), real Cube process and gateway, rows checked against hand-written reference SQL. Unit tests of the
same items: tests/test_v1_engine.py. Synthetic names only (spec 0.1)."""
from __future__ import annotations

import asyncio
import dataclasses

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.engine.cube.process import CubeProcess
from tests.step3b_common import ctx, doc, engine_for, new_tenant, ref, sort_rows, tables, user

RUN = asyncio.run

# per fixture: view, measure (SUM of a fact column), a dimension (its SQL column), the fact table, the all-rows role,
# and the WHERE of the view's default filters (the reference SQL must hold them too)
F = {
    "alpha": dict(view="view_a", measure="events_a.measure_b", col="qty_a", dim="events_a.region_code",
                  dim_col="region_code", ds="events_a", role="role_all", where=""),
    "beta": dict(view="view_b", measure="flows_b.measure_e", col="units_b", dim="flows_b.entity_key",
                 dim_col="entity_key", ds="flows_b", role="role_b2", where="WHERE channel_b IS NOT NULL"),
}


@pytest.fixture(scope="module")
def proc(fixture_alpha):
    p = CubeProcess(fixture_alpha).start()
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture(params=["alpha", "beta"])
def world(request, proc, pb_db, fixture_alpha, fixture_beta):
    name = request.param
    dsn = fixture_alpha if name == "alpha" else fixture_beta
    d = doc(name)
    eng, runner = engine_for(proc, dsn, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, d)
    try:
        yield name, eng, tenant, dsn, d, F[name]
    finally:
        runner.close()


def _run(eng, tenant, f, ir):
    return RUN(eng.run(ir, user(tenant, f["role"]), ctx(tenant)))


def _breakdown(f, **kw) -> IRv1:
    return IRv1(view=f["view"], measures=[f["measure"]], dimensions=[f["dim"]], time=TimeRange(kind="all_time"),
                **kw)


def _reference(dsn, d, f) -> dict:
    rows = ref(dsn, f"SELECT {f['dim_col']}, SUM({f['col']}) FROM {tables(d)[f['ds']]} {f['where']} GROUP BY 1")
    return {r[0]: r[1] for r in rows}


# ================================================================ B2: a result cut at the row limit is detected
def test_b2_a_breakdown_cut_by_the_gateway_row_limit_is_marked_truncated(world, monkeypatch):
    name, eng, tenant, dsn, d, f = world
    expected = _reference(dsn, d, f)
    assert len(expected) >= 3, "the fixture needs at least 3 groups"
    small = dataclasses.replace(LIMITS, gateway_row_limit=3)
    from phase_b.engine.cube import engine as engine_mod
    from phase_b.gateway import gateway as gateway_mod
    monkeypatch.setattr(engine_mod, "LIMITS", small)
    monkeypatch.setattr(gateway_mod, "LIMITS", small)
    res = _run(eng, tenant, f, _breakdown(f))
    assert res.status == "ok" and res.truncated is True and len(res.rows) == 2
    for key, value in res.rows:                              # the kept rows are real groups with their real values
        assert value == expected[key]


def test_b2_an_ir_limit_below_the_group_count_is_truncated_and_one_equal_to_it_is_not(world):
    name, eng, tenant, dsn, d, f = world
    expected = _reference(dsn, d, f)
    cut = _run(eng, tenant, f, _breakdown(f, limit=len(expected) - 1))
    assert cut.truncated is True and len(cut.rows) == len(expected) - 1
    full = _run(eng, tenant, f, _breakdown(f, limit=len(expected)))
    assert full.truncated is False and sort_rows(full.rows) == sort_rows(list(expected.items()))
    plain = _run(eng, tenant, f, _breakdown(f))
    assert plain.truncated is False and sort_rows(plain.rows) == sort_rows(list(expected.items()))


# ================================================================ B3: Top N by one measure
from phase_b.contracts.ir import Rank                                # noqa: E402


@pytest.mark.parametrize("direction", ["desc", "asc"])
def test_b3_the_engine_returns_the_rows_ordered_by_the_rank_measure(world, direction):
    name, eng, tenant, dsn, d, f = world
    expected = sorted(_reference(dsn, d, f).items(), key=lambda kv: (kv[1] is None, kv[1]),
                      reverse=direction == "desc")
    res = _run(eng, tenant, f, _breakdown(f, rank=Rank(by=f["measure"], n=2, direction=direction)))
    assert res.status == "ok"
    values = [v for _, v in res.rows]
    assert values == [v for _, v in expected]                # the full ordering, the cut is B10's


def test_b3_a_top_n_survives_a_result_cut_at_the_row_cap(world, monkeypatch):
    """Ordered in SQL: a cap below the group count still keeps the true top 2 (the old default order did not)."""
    name, eng, tenant, dsn, d, f = world
    expected = sorted(_reference(dsn, d, f).items(), key=lambda kv: kv[1], reverse=True)
    assert len(expected) >= 4
    small = dataclasses.replace(LIMITS, gateway_row_limit=3)
    from phase_b.engine.cube import engine as engine_mod
    from phase_b.gateway import gateway as gateway_mod
    monkeypatch.setattr(engine_mod, "LIMITS", small)
    monkeypatch.setattr(gateway_mod, "LIMITS", small)
    res = _run(eng, tenant, f, _breakdown(f, rank=Rank(by=f["measure"], n=2)))
    assert res.truncated is True
    assert [v for _, v in res.rows] == [v for _, v in expected[:2]]


def test_b3_an_unsupported_rank_is_refused_before_any_statement(world):
    name, eng, tenant, dsn, d, f = world
    res = _run(eng, tenant, f, _breakdown(f, rank=Rank(by=f["measure"], n=2, partition_by=[f["dim"]])))
    assert (res.status, res.error_code) == ("not_covered", "deferred_feature:rank_partition")


# ================================================================ B5: time filters that lost values
TIME = {"alpha": ("events_a.date_a", "date_a"), "beta": ("flows_b.date_b", "date_b")}


def _dates(dsn, d, f, name):
    col = TIME[name][1]
    rows = ref(dsn, f"SELECT {col}, COUNT(*) FROM {tables(d)[f['ds']]} {f['where']} GROUP BY 1 ORDER BY 2 DESC, 1")
    return [r[0] for r in rows]


def _total(dsn, d, f, extra_where):
    where = f"{f['where']} AND {extra_where}" if f["where"] else f"WHERE {extra_where}"
    return ref(dsn, f"SELECT SUM({f['col']}) FROM {tables(d)[f['ds']]} {where}")[0][0]


def _time_run(world, flt):
    name, eng, tenant, dsn, d, f = world
    return _run(eng, tenant, f, IRv1(view=f["view"], measures=[f["measure"]], filters=[flt],
                                     time=TimeRange(kind="all_time")))


def test_b5_a_multi_value_time_filter_that_lost_values_is_refused(world):
    from phase_b.contracts.ir import Filter
    name, eng, tenant, dsn, d, f = world
    member, col = TIME[name]
    days = _dates(dsn, d, f, name)
    res = _time_run(world, Filter(member=member, op="in", values=days[:2]))
    engine_total = res.rows[0][0] if res.rows else None
    # the message shows the value the engine gave and the reference (evidence of a lost value before the fix)
    assert (res.status, res.error_code) == ("not_covered", "deferred_feature:time_filter_multi_value"), (
        res.status, engine_total, _total(dsn, d, f, f"{col} IN ('{days[0]}', '{days[1]}')"))


@pytest.mark.parametrize("op", ["gt", "gte"])
def test_b5_a_single_value_gt_gte_time_filter_equals_the_reference(world, op):
    """Evidence for NOT refusing these: one value gives the right total (`> day 23:59:59.999`, `>= day 00:00`)."""
    from phase_b.contracts.ir import Filter
    name, eng, tenant, dsn, d, f = world
    member, col = TIME[name]
    pivot = sorted(_dates(dsn, d, f, name))[len(_dates(dsn, d, f, name)) // 2]
    res = _time_run(world, Filter(member=member, op=op, values=[pivot]))
    assert res.status == "ok"
    assert res.rows[0][0] == _total(dsn, d, f, f"{col} {'>' if op == 'gt' else '>='} '{pivot}'")


# ================================================================ review fix r2: a semi-additive Top N orders by rank.by
def test_r2_a_semi_additive_top_n_survives_a_cut_at_the_row_cap(proc, pb_db, fixture_beta, monkeypatch):
    from datetime import date
    from decimal import Decimal
    d = doc("beta")
    eng, runner = engine_for(proc, fixture_beta, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, d)
    try:
        expected = ref(fixture_beta, "SELECT entity_key, SUM(balance_b) FROM wh_b.snap_b WHERE snap_date = (SELECT "
                       "MAX(snap_date) FROM wh_b.snap_b WHERE snap_date >= '2024-01-01' AND snap_date < '2025-01-01') "
                       "GROUP BY 1")
        assert len(expected) >= 4
        small = dataclasses.replace(LIMITS, gateway_row_limit=3)
        from phase_b.engine.cube import engine as engine_mod
        from phase_b.gateway import gateway as gateway_mod
        monkeypatch.setattr(engine_mod, "LIMITS", small)
        monkeypatch.setattr(gateway_mod, "LIMITS", small)
        for direction in ("asc", "desc"):
            ir = IRv1(view="view_d", measures=["snap_b.measure_h"], dimensions=["snap_b.entity_key"],
                      time=TimeRange(kind="absolute", start=date(2024, 1, 1), end=date(2025, 1, 1)),
                      rank=Rank(by="snap_b.measure_h", n=2, direction=direction))
            res = RUN(eng.run(ir, user(tenant, "role_b2"), ctx(tenant)))
            assert res.status == "ok" and res.truncated is True, (direction, res.status, res.error_code)
            want = sorted((Decimal(str(v)) for _, v in expected), reverse=direction == "desc")[:2]
            assert [Decimal(str(r[-1])) for r in res.rows] == want, direction
    finally:
        runner.close()
