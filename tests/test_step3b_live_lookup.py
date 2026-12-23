"""Step 3b: live dimension lookup through Cube (limit, timeout, non-equality grants, deny rules)."""
from __future__ import annotations

import dataclasses
import threading

import pytest

from phase_b.config import LIMITS
from phase_b.engine.cube import live_lookup
from phase_b.engine.cube.engine import CubeEngine, EngineRefusal
from phase_b.engine.cube.live_lookup import CubeLiveLookup
from phase_b.engine.cube.process import CubeProcess
from phase_b.index import s2
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from tests.fixtures import helpers as h
from tests.step3b_common import ctx, doc, engine_for, gateway, new_tenant, ref, user


@pytest.fixture(scope="module")
def proc(fixture_alpha):
    p = CubeProcess(fixture_alpha).start()
    try:
        yield p
    finally:
        p.stop()


def _lookup(proc, pb_db, dsn, d, *roles, **kw):
    eng, runner = engine_for(proc, dsn, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, d)
    return CubeLiveLookup(eng, ctx(tenant, **kw)), user(tenant, *roles), runner


def _grant(role, ds, col, op, values):
    return {"role": role, "dataset": {"parts": ["wh_a", ds]}, "column": col, "op": op, "value_source": "literal",
            "values": values}


def test_it_implements_the_protocol_and_finds_values(proc, pb_db, fixture_alpha):
    lk, u, runner = _lookup(proc, pb_db, fixture_alpha, doc("alpha"), "role_all")
    assert callable(getattr(lk, "lookup"))          # the Step 2 LiveLookup protocol (sync, three arguments)
    assert lk.lookup("events_a.region_code", "CODE_", u) == ["code_1", "code_2", "code_3", "code_4", "code_5"]
    assert lk.lookup("events_a.region_code", "code_%", u) == []          # % is a literal, not a wildcard
    runner.close()


def test_the_limit_is_applied_in_the_sql_and_to_the_values(proc, pb_db, fixture_alpha, monkeypatch):
    monkeypatch.setattr(live_lookup, "LIMITS", dataclasses.replace(LIMITS, live_lookup_limit=2))
    lk, u, runner = _lookup(proc, pb_db, fixture_alpha, doc("alpha"), "role_all")
    assert lk.lookup("events_a.region_code", "code", u) == ["code_1", "code_2"]
    assert "LIMIT 2" in lk.last[0].cube_sql
    runner.close()
    assert LIMITS.live_lookup_limit == 50


def test_the_default_limit_is_the_configured_one(proc, pb_db, fixture_alpha):
    lk, u, runner = _lookup(proc, pb_db, fixture_alpha, doc("alpha"), "role_all")
    lk.lookup("events_a.region_code", "code", u)
    assert f"LIMIT {LIMITS.live_lookup_limit}" in lk.last[0].cube_sql
    runner.close()


class _FakeRunner:
    dialect = "postgres"

    def __init__(self):
        self.timeouts, self._l = [], threading.Lock()

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        with self._l:
            self.timeouts.append(timeout_seconds)
        return [("segment_1",)]

    def close(self):
        pass


@pytest.mark.parametrize("policy_timeout,expected", [(10, LIMITS.live_lookup_timeout_seconds), (3, 3)])
def test_the_timeout_passed_to_the_gateway_is_the_shorter_one(proc, pb_db, policy_timeout, expected):
    fake = _FakeRunner()
    eng = CubeEngine(proc, gateway(fake, pb_db))
    tenant = new_tenant()
    eng.register(tenant, 1, doc("alpha"))
    lk = CubeLiveLookup(eng, ctx(tenant, timeout=policy_timeout))
    assert lk.lookup("segments_a.seg_name", "seg", user(tenant, "role_all")) == ["segment_1"]
    assert fake.timeouts == [expected]


def test_a_gte_grant_is_in_the_lookup_sql_and_limits_the_values(proc, pb_db, fixture_alpha):
    d = doc("alpha")
    h.tenant(d)["row_grants"] = [_grant("role_a", "events_a", "seg_id", "gte", ["6"])]
    lk, u, runner = _lookup(proc, pb_db, fixture_alpha, d, "role_a")
    got = lk.lookup("segments_a.seg_name", "segment", u)
    assert got == [r[0] for r in ref(fixture_alpha, "SELECT DISTINCT s.seg_name FROM wh_a.events_a e JOIN "
                                                   "wh_a.segments_a s USING (seg_id) WHERE e.seg_id >= 6")] == ["segment_6"]
    assert '"events_a"."seg_id" >= ' in lk.last[0].cube_sql
    runner.close()


def test_a_neq_grant_is_in_the_lookup_sql_and_excludes_null_rows(proc, pb_db, fixture_alpha):
    d = doc("alpha")
    h.tenant(d)["row_grants"] = [_grant("role_a", "events_a", "region_code", "neq", ["code_1"])]
    lk, u, runner = _lookup(proc, pb_db, fixture_alpha, d, "role_a")
    got = lk.lookup("events_a.region_code", "code", u)
    assert got == ["code_2", "code_3", "code_4", "code_5"]
    sql = lk.last[0].cube_sql
    assert '"events_a"."region_code" <> ' in sql and '"events_a"."region_code" IS NOT NULL' in sql
    assert None not in got
    runner.close()


def test_a_deny_rule_is_applied_to_the_lookup(proc, pb_db, fixture_alpha):
    d = doc("alpha")
    next(r for r in h.tenant(d)["roles"] if r["name"] == "role_all")["deny_rules"] = [
        _grant("role_all", "events_a", "region_code", "eq", ["code_2"])]
    lk, u, runner = _lookup(proc, pb_db, fixture_alpha, d, "role_all")
    got = lk.lookup("events_a.region_code", "code", u)
    assert got == ["code_1", "code_3", "code_4", "code_5"]
    assert "NOT IN" in lk.last[0].cube_sql or '<> ' in lk.last[0].cube_sql
    runner.close()


def test_a_user_without_access_or_a_blocked_dimension_gets_nothing(proc, pb_db, fixture_alpha):
    lk, u, runner = _lookup(proc, pb_db, fixture_alpha, doc("alpha"), "unknown_role")
    assert lk.lookup("events_a.region_code", "code", u) == []
    runner.close()


@pytest.mark.parametrize("error,code", [
    (ReadOnlyViolation("statement_timeout"), "statement_timeout"), (LoaderRefusal("fabric_connect_failed"), "fabric_connect_failed")])
def test_a_failed_statement_is_an_error_with_its_code_never_no_value(proc, pb_db, error, code):
    class Failing(_FakeRunner):
        def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
            raise error
    eng = CubeEngine(proc, gateway(Failing(), pb_db))
    tenant = new_tenant()
    eng.register(tenant, 1, doc("alpha"))
    with pytest.raises(s2.LookupFailed) as e:
        CubeLiveLookup(eng, ctx(tenant)).lookup("segments_a.seg_name", "seg", user(tenant, "role_all"))
    assert e.value.code == code


@pytest.mark.parametrize("codes,expected", [
    ({"a": ("policy_denied", "no_access")}, ["segment_1"]),             # this area is closed to the user: the other counts
    ({"a": ("policy_denied", "no_access"), "b": ("policy_denied", "no_access")}, "no_access"),
    ({"b": ("error", "sec3_check_failed")}, "sec3_check_failed")], ids=["one_closed", "all_closed", "not_compiled"])
def test_an_area_that_cannot_be_read(proc, pb_db, monkeypatch, codes, expected):
    eng = CubeEngine(proc, gateway(_FakeRunner(), pb_db))
    tenant = new_tenant()
    eng.register(tenant, 1, doc("alpha"))
    lk, u, dim = CubeLiveLookup(eng, ctx(tenant)), user(tenant, "role_all"), "segments_a.seg_name"
    [(view, query), *_] = lk._queries(dim, "seg", u)
    monkeypatch.setattr(lk, "_queries", lambda *a: [("a", query), ("b", query)])
    real = eng.compile_query

    def compile_query(q, name, *args):
        if name in codes:
            raise EngineRefusal(*codes[name])
        return real(q, view, *args)
    monkeypatch.setattr(eng, "compile_query", compile_query)
    if isinstance(expected, list):
        assert lk.lookup(dim, "seg", u) == expected
        return
    with pytest.raises(s2.LookupFailed) as e:
        lk.lookup(dim, "seg", u)
    assert e.value.code == expected


def test_it_works_when_called_inside_a_running_loop(proc, pb_db, fixture_alpha):
    import asyncio

    lk, u, runner = _lookup(proc, pb_db, fixture_alpha, doc("alpha"), "role_all")

    async def inside():
        return lk.lookup("events_a.region_code", "code_1", u)

    assert asyncio.run(inside()) == ["code_1"]
    runner.close()
