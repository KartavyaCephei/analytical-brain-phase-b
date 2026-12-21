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
