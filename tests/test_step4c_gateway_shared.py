"""Step 4c, gateway items: shared statement cap (2 OS processes), RLS on the counter, S5 cache keys per
grants (policy_hash from B1 only), one Gateway per event loop, runner pool parallelism and the B9 limit.
Throw-away databases only. Synthetic names only. DSNs and passwords are passed to children through the
environment and are never printed."""
from __future__ import annotations

import asyncio
import dataclasses
import importlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.s1_ext import WarehousePolicy
from phase_b.db import connect
from phase_b.flow.b1_load import load as b1_load
from phase_b.gateway import cache
from phase_b.gateway.gateway import Gateway, GatewayContext
from phase_b.gateway.guard import GatewayRefusal
from tests.conftest import FIXTURES
from tests.fixtures import world4a as w4
from tests.fixtures.meta import META

REPO = FIXTURES.parent.parent
CAP = LIMITS.max_total_warehouse_statements_per_turn
HEAVY = "SELECT count(*) AS c FROM generate_series(1, {n}) g WHERE g % 7 = 3"
HEAVY_N = 6_000_000          # about 0.3 to 0.6 s on a normal machine (checked in the report)


def _mod(name: str):
    return importlib.import_module(name)


@pytest.fixture
def tenants(pb_db, admin_conn):
    made: list[str] = []

    def new() -> str:
        t = f"tenant_{uuid.uuid4().hex[:10]}"
        made.append(t)
        return t

    yield new
    if admin_conn.execute("SELECT to_regclass('phase_b.turn_statements')").fetchone()[0]:
        for t in made:
            admin_conn.execute("DELETE FROM phase_b.turn_statements WHERE tenant_id = %s", (t,))
    for t in made:
        for table in ("result_cache", "gateway_audit", "security_audit"):
            admin_conn.execute(f"DELETE FROM phase_b.{table} WHERE tenant_id = %s", (t,))


# ---------- the shared counter, one process ----------
def test_reserve_counts_up_and_refuses_the_next_after_the_limit(app_conn, tenants):
    tc = _mod("phase_b.gateway.turn_counter")
    t, turn = tenants(), uuid.uuid4().hex
    assert [tc.reserve(app_conn, t, turn, CAP) for _ in range(CAP)] == list(range(1, CAP + 1))
    assert tc.count(app_conn, t, turn) == CAP
    with pytest.raises(GatewayRefusal) as exc:
        tc.reserve(app_conn, t, turn, CAP)
    assert exc.value.code == "statement_cap_exceeded"
    other = uuid.uuid4().hex
    assert tc.reserve(app_conn, t, other, CAP) == 1           # another turn has its own counter


def test_counter_table_is_forced_rls_and_another_tenant_sees_nothing(app_conn, admin_conn, tenants):
    tc = _mod("phase_b.gateway.turn_counter")
    a, b, turn = tenants(), tenants(), uuid.uuid4().hex
    tc.reserve(app_conn, a, turn, CAP)
    flags = admin_conn.execute(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = 'phase_b.turn_statements'::regclass"
    ).fetchone()
    assert tuple(flags) == (True, True)
    with connect.tenant_scope(app_conn, b):
        assert app_conn.execute("SELECT count(*) FROM phase_b.turn_statements").fetchone()[0] == 0
    with connect.tenant_scope(app_conn, a):
        assert app_conn.execute("SELECT count(*) FROM phase_b.turn_statements").fetchone()[0] == 1
    assert tc.count(app_conn, b, turn) == 0                   # tenant B has no counter for A's turn id


# ---------- the shared counter, two OS processes ----------
CHILD = r"""
import asyncio, json, os, time
from phase_b.contracts.s1_ext import WarehousePolicy
from phase_b.db import connect
from phase_b.gateway.gateway import Gateway, GatewayContext
from phase_b.gateway.guard import GatewayRefusal
from phase_b.s1.runner import ReadOnlyRunner

DSN, DB = os.environ["PB_READER_DSN"], os.environ["PB_DB"]
SLOT = int(os.environ["PB_SLOT"])


class PerCallRunner:
    dialect = "postgres"

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        with ReadOnlyRunner(DSN, budget=5) as r:
            return r.run(sql, params, timeout_seconds=timeout_seconds)

    def type_categories(self, probes, **kw):
        raise NotImplementedError

    def close(self):
        pass


gw = Gateway(PerCallRunner(), lambda: connect.connect_app(DB))
ctx = GatewayContext(tenant_id=os.environ["PB_TENANT"], user_id="user_1", turn_id=os.environ["PB_TURN"],
                     model_version=1, policy_hash=None, data_freshness=None, warehouse_policy=WarehousePolicy())


async def one(i):
    try:
        await gw.run(f"SELECT {SLOT * 100 + i} AS c", None, ctx)
        return "ok"
    except GatewayRefusal as e:
        return e.code


async def main():
    wait = float(os.environ["PB_START"]) - time.time()
    if wait > 0:
        await asyncio.sleep(wait)
    return await asyncio.gather(*[one(i) for i in range(7)])


print(json.dumps(asyncio.run(main())))
"""


def test_statement_cap_is_shared_across_two_processes(pb_db, fixture_alpha, app_password, admin_conn, tenants):
    tenant, turn = tenants(), uuid.uuid4().hex
    start = time.time() + 6
    procs = []
    for slot in (1, 2):
        env = {**os.environ, "PB_DB": pb_db, "PB_READER_DSN": fixture_alpha, "PB_TENANT": tenant,
               "PB_TURN": turn, "PB_START": str(start), "PB_SLOT": str(slot),
               "PHASE_B_APP_PASSWORD": app_password}
        procs.append(subprocess.Popen([sys.executable, "-c", CHILD], cwd=REPO, env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
    results: list[str] = []
    for p in procs:
        out, err = p.communicate(timeout=120)
        assert p.returncode == 0, f"child failed: {err[-400:]}"
        results += json.loads(out.strip().splitlines()[-1])
    assert len(results) == 14
    assert results.count("ok") == CAP
    assert results.count("statement_cap_exceeded") == 14 - CAP
    used = admin_conn.execute("SELECT statements FROM phase_b.turn_statements WHERE tenant_id = %s AND turn_id = %s",
                              (tenant, turn)).fetchone()[0]
    assert used == CAP  # a refused reservation must not change the count


# ---------- S5 cache keys: policy_hash comes from B1 only ----------
@pytest.fixture
def two_users(pb_db, fixture_alpha, app_conn):
    fx = SimpleNamespace(name="alpha", dsn=fixture_alpha, model=FIXTURES / "alpha" / "model.yaml",
                         meta=META["alpha"])
    doc = w4.doc_of(fx)
    w4.m_role_g(doc, fx)
    pub = w4.publish_doc(fx, pb_db, doc)
    all_rows = b1_load(app_conn, w4.user(pub.tenant, w4.ALL_ROWS_ROLE["alpha"]))
    grants = b1_load(app_conn, w4.user(pub.tenant, w4.ROLE_G))
    return all_rows, grants


def _key(gctx: GatewayContext, sql="SELECT 1 AS c WHERE %s = %s", params=("segment_1", 1)) -> str:
    gctx = dataclasses.replace(gctx, data_freshness="fresh_1")
    return cache.cache_key(gctx.tenant_id, gctx.model_version, sql, params, gctx.policy_hash,
                           gctx.data_freshness)


def test_different_grants_give_different_cache_keys_for_the_same_sql(two_users):
    turn = _mod("phase_b.flow.turn")
    all_rows, grants = two_users
    assert all_rows.user.policy_hash and grants.user.policy_hash
    assert all_rows.user.policy_hash != grants.user.policy_hash
    tid = uuid.uuid4().hex
    g_all, g_grants = turn.gateway_context(all_rows, tid), turn.gateway_context(grants, tid)
    assert g_all.policy_hash == all_rows.user.policy_hash
    assert g_grants.policy_hash == grants.user.policy_hash
    assert g_all.turn_id == g_grants.turn_id == tid
    assert g_all.tenant_id == all_rows.tenant_id and g_all.model_version == all_rows.model_version
    key_all, key_grants = _key(g_all), _key(g_grants)
    assert key_all is not None and key_grants is not None and key_all != key_grants


def test_same_user_twice_gives_the_same_cache_key(two_users):
    turn = _mod("phase_b.flow.turn")
    _, grants = two_users
    assert _key(turn.gateway_context(grants, uuid.uuid4().hex)) == _key(turn.gateway_context(grants, uuid.uuid4().hex))


# ---------- owner decisions 19 Dec 2026 (4c review) ----------
def test_unused_gateway_for_loop_and_release_are_gone():
    # decision 1: the engine keeps its own per-loop map; decision 2: nothing resets a turn's count
    assert not hasattr(_mod("phase_b.gateway.pool"), "gateway_for_loop")
    assert not hasattr(_mod("phase_b.gateway.turn_counter"), "release")


def _age(admin_conn, tenant: str, turn: str, hours: float) -> None:
    admin_conn.execute(
        "UPDATE phase_b.turn_statements SET updated_at = now() - make_interval(secs => %s) "
        "WHERE tenant_id = %s AND turn_id = %s", (hours * 3600, tenant, turn))


def _turns(admin_conn, tenant: str) -> set[str]:
    return {r[0] for r in admin_conn.execute(
        "SELECT turn_id FROM phase_b.turn_statements WHERE tenant_id = %s", (tenant,)).fetchall()}


def test_cleanup_removes_only_old_rows_of_the_own_tenant(app_conn, admin_conn, tenants):
    tc = _mod("phase_b.gateway.turn_counter")
    ttl = LIMITS.turn_statements_ttl_hours
    a, b = tenants(), tenants()
    old_a, recent_a, old_b = uuid.uuid4().hex, uuid.uuid4().hex, uuid.uuid4().hex
    tc.reserve(app_conn, a, old_a, CAP)
    tc.reserve(app_conn, a, recent_a, CAP)
    tc.reserve(app_conn, b, old_b, CAP)
    _age(admin_conn, a, old_a, ttl + 1)
    _age(admin_conn, b, old_b, ttl + 1)
    assert tc.cleanup(app_conn, a) == 1
    assert _turns(admin_conn, a) == {recent_a}          # the active (recent) turn is kept
    assert _turns(admin_conn, b) == {old_b}             # another tenant's rows are never touched
    assert tc.count(app_conn, a, recent_a) == 1
    # RLS (FORCE): under tenant A's scope even an unfiltered DELETE cannot reach tenant B's row
    with connect.tenant_scope(app_conn, a):
        assert app_conn.execute(
            "DELETE FROM phase_b.turn_statements WHERE tenant_id = %s", (b,)).rowcount == 0
    assert _turns(admin_conn, b) == {old_b}
    assert admin_conn.execute(
        "SELECT has_table_privilege('phase_b_app', 'phase_b.turn_statements', 'TRUNCATE')").fetchone()[0] is False


def test_cleanup_never_removes_a_recent_row(app_conn, admin_conn, tenants):
    tc = _mod("phase_b.gateway.turn_counter")
    t, turn = tenants(), uuid.uuid4().hex
    for _ in range(CAP):
        tc.reserve(app_conn, t, turn, CAP)
    assert tc.cleanup(app_conn, t) == 0
    assert tc.count(app_conn, t, turn) == CAP
    with pytest.raises(GatewayRefusal):
        tc.reserve(app_conn, t, turn, CAP)                # still capped


def test_cleanup_uses_the_config_ttl(app_conn, admin_conn, tenants, monkeypatch):
    tc = _mod("phase_b.gateway.turn_counter")
    t, turn = tenants(), uuid.uuid4().hex
    tc.reserve(app_conn, t, turn, CAP)
    _age(admin_conn, t, turn, 2)
    assert LIMITS.turn_statements_ttl_hours > 2
    assert tc.cleanup(app_conn, t) == 0                 # 2 h old, default TTL is longer
    monkeypatch.setattr(tc, "LIMITS", dataclasses.replace(LIMITS, turn_statements_ttl_hours=1))
    assert tc.cleanup(app_conn, t) == 1
    assert _turns(admin_conn, t) == set()


def test_cleanup_now_argument_sets_the_reference_time(app_conn, tenants):
    tc = _mod("phase_b.gateway.turn_counter")
    t, turn = tenants(), uuid.uuid4().hex
    tc.reserve(app_conn, t, turn, CAP)
    later = datetime.now(timezone.utc) + timedelta(hours=LIMITS.turn_statements_ttl_hours + 1)
    assert tc.cleanup(app_conn, t, now=later) == 1


def test_cleanup_refuses_a_ttl_below_one_hour(app_conn, tenants, monkeypatch):
    tc = _mod("phase_b.gateway.turn_counter")
    monkeypatch.setattr(tc, "LIMITS", dataclasses.replace(LIMITS, turn_statements_ttl_hours=0))
    with pytest.raises(ValueError):
        tc.cleanup(app_conn, tenants())


class _OkRunner:
    dialect = "postgres"

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        return [(1,)]

    def close(self):
        pass


def _gw_ctx(pb_db, tenant: str, turn: str):
    gw = Gateway(_OkRunner(), lambda: connect.connect_app(pb_db))
    return gw, GatewayContext(tenant_id=tenant, user_id="user_1", turn_id=turn, model_version=1,
                              policy_hash=None, data_freshness=None, warehouse_policy=WarehousePolicy())


def test_gateway_cleans_old_rows_once_on_the_first_reservation_of_a_turn(pb_db, app_conn, admin_conn,
                                                                         tenants, monkeypatch):
    tc = _mod("phase_b.gateway.turn_counter")
    t, old, turn = tenants(), uuid.uuid4().hex, uuid.uuid4().hex
    tc.reserve(app_conn, t, old, CAP)
    _age(admin_conn, t, old, LIMITS.turn_statements_ttl_hours + 1)
    calls: list[str] = []
    real = tc.cleanup

    def spy(conn, tenant_id, **kw):
        calls.append(tenant_id)
        return real(conn, tenant_id, **kw)

    monkeypatch.setattr(tc, "cleanup", spy)
    gw, ctx = _gw_ctx(pb_db, t, turn)

    async def three():
        for i in range(3):
            await gw.run(f"SELECT {i} AS c", None, ctx)

    asyncio.run(three())
    assert calls == [t]                                 # once per turn in this process
    assert _turns(admin_conn, t) == {turn}              # the old row is gone, the active one kept
    assert tc.count(app_conn, t, turn) == 3


def test_a_failed_cleanup_is_logged_and_never_fails_the_statement(pb_db, app_conn, tenants, monkeypatch, caplog):
    tc = _mod("phase_b.gateway.turn_counter")
    t, turn = tenants(), uuid.uuid4().hex

    def boom(conn, tenant_id, **kw):
        raise RuntimeError("cleanup failed")

    monkeypatch.setattr(tc, "cleanup", boom)
    gw, ctx = _gw_ctx(pb_db, t, turn)
    with caplog.at_level("WARNING"):
        result = asyncio.run(gw.run("SELECT 1 AS c", None, ctx))
    assert result.rows == [(1,)]
    assert tc.count(app_conn, t, turn) == 1             # the slot is still taken
    assert any("turn_statements cleanup failed" in r.getMessage() for r in caplog.records)


# ---------- runner pool ----------
def test_pool_runs_three_statements_in_parallel(fixture_alpha):
    pool = _mod("phase_b.gateway.pool")
    runner = pool.RunnerPool(fixture_alpha, size=3, budget=100)
    spans: list[tuple[float, float]] = []
    lock = threading.Lock()

    def one(i: int):
        t0 = time.monotonic()
        rows = runner.run(HEAVY.format(n=HEAVY_N + i))
        t1 = time.monotonic()
        with lock:
            spans.append((t0, t1))
        assert len(rows) == 1

    try:
        threads = [threading.Thread(target=one, args=(i,)) for i in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
    finally:
        runner.close()
    assert len(spans) == 3
    assert max(s for s, _ in spans) < min(e for _, e in spans), "the three statements did not overlap"


class _Counting:
    """Wraps a runner and records the peak number of statements running at one moment."""
    dialect = "postgres"

    def __init__(self, inner):
        self._inner, self._lock = inner, threading.Lock()
        self.running = self.peak = self.calls = 0

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        with self._lock:
            self.running += 1
            self.calls += 1
            self.peak = max(self.peak, self.running)
        try:
            return self._inner.run(sql, params, budget=budget, timeout_seconds=timeout_seconds)
        finally:
            with self._lock:
                self.running -= 1

    def type_categories(self, *a, **k):
        raise NotImplementedError

    def close(self):
        self._inner.close()


def test_gateway_with_the_pool_never_runs_more_than_the_limit_at_once(pb_db, fixture_alpha, tenants):
    pool = _mod("phase_b.gateway.pool")
    counting = _Counting(pool.RunnerPool(fixture_alpha, size=LIMITS.max_parallel_warehouse_statements, budget=100))
    tenant = tenants()
    gw = Gateway(counting, lambda: connect.connect_app(pb_db))

    def ctx(i: int) -> GatewayContext:
        return GatewayContext(tenant_id=tenant, user_id="user_1", turn_id=f"turn_{i}", model_version=1,
                              policy_hash=None, data_freshness=None, warehouse_policy=WarehousePolicy())

    async def many():
        await asyncio.gather(*[gw.run(HEAVY.format(n=HEAVY_N + i), None, ctx(i)) for i in range(9)])

    try:
        asyncio.run(many())
    finally:
        counting.close()
    assert counting.calls == 9
    assert 2 <= counting.peak <= LIMITS.max_parallel_warehouse_statements
