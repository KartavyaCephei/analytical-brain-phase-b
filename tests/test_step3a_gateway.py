"""Step 3a: gateway B9, result cache S5, audit (SEC-1, SEC-4, SEC-8, SEC-12, spec 7.3).
Postgres fixture F-alpha and fake runners only. Synthetic names only."""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from phase_b.config import LIMITS
from phase_b.contracts.s1_ext import WarehousePolicy
from phase_b.db import connect
from phase_b.gateway import audit, cache
from phase_b.gateway.gateway import Gateway, GatewayContext
from phase_b.gateway.guard import GatewayRefusal
from phase_b.s1.errors import ReadOnlyViolation
from phase_b.s1.runner import ReadOnlyRunner

T0 = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)
ROWS = [(Decimal("1.50"), date(2024, 1, 2), datetime(2024, 1, 2, 3, 4, 5), None, 3, 2.5, "x", True)]


class FakeRunner:
    dialect = "postgres"

    def __init__(self, dialect="postgres", rows=None, delay=0.0, error=None):
        self.dialect = dialect
        self.rows = ROWS if rows is None else rows
        self.delay, self.error = delay, error
        self.calls: list[tuple] = []
        self._lock = threading.Lock()
        self.running = self.peak = 0

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        with self._lock:
            self.calls.append((sql, params, timeout_seconds))
            self.running += 1
            self.peak = max(self.peak, self.running)
        try:
            time.sleep(self.delay)
            if self.error:
                raise self.error
            return list(self.rows)
        finally:
            with self._lock:
                self.running -= 1

    def type_categories(self, probes, **kw):
        raise NotImplementedError

    def close(self):
        pass


@pytest.fixture
def tenants(admin_conn):
    made: list[str] = []

    def new() -> str:
        t = f"tenant_{uuid.uuid4().hex[:10]}"
        made.append(t)
        return t

    yield new
    for t in made:
        for table in ("result_cache", "gateway_audit", "security_audit"):
            admin_conn.execute(f"DELETE FROM phase_b.{table} WHERE tenant_id = %s", (t,))


@pytest.fixture
def make(pb_db, tenants):
    state = {"now": T0}

    def build(runner=None, **over):
        runner = runner or FakeRunner()
        tenant = over.pop("tenant", None) or tenants()
        policy = over.pop("policy", WarehousePolicy())
        ctx = GatewayContext(
            tenant_id=tenant, user_id="user_1", turn_id=over.pop("turn_id", "turn_1"),
            model_version=over.pop("model_version", 1),
            policy_hash=over.pop("policy_hash", "policy_a"),
            data_freshness=over.pop("data_freshness", "fresh_1"), warehouse_policy=policy)
        assert not over
        gw = Gateway(runner, lambda: connect.connect_app(pb_db), now=lambda: state["now"])
        return gw, ctx, runner, state

    return build


def run(gw, sql, ctx, params=None, **kw):
    return asyncio.run(gw.run(sql, params, ctx, **kw))


def refusal(gw, sql, ctx, code, params=None):
    with pytest.raises(GatewayRefusal) as exc:
        run(gw, sql, ctx, params)
    assert exc.value.code == code
    return exc.value


def rows_of(admin_conn, table, tenant):
    return admin_conn.execute(
        f"SELECT * FROM phase_b.{table} WHERE tenant_id = %s ORDER BY id" if table != "result_cache"
        else f"SELECT * FROM phase_b.{table} WHERE tenant_id = %s", (tenant,)).fetchall()


def _cols(admin_conn, table, tenant):
    cur = admin_conn.execute(
        f"SELECT * FROM phase_b.{table} WHERE tenant_id = %s ORDER BY 1, 2", (tenant,))
    names = [d.name for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


# ---------- text executed ----------
def test_tsql_runner_receives_the_input_text_with_only_top_added(make):
    gw, ctx, fake, _ = make(FakeRunner("tsql"))
    sql = "SELECT APPROX_COUNT_DISTINCT(x) AS n FROM wh.t"
    result = run(gw, sql, ctx)
    expected = f"SELECT TOP ({LIMITS.gateway_row_limit}) APPROX_COUNT_DISTINCT(x) AS n FROM wh.t"
    assert fake.calls[0][0] == expected == result.executed_sql


def test_cte_runs_on_postgres_with_the_limit_on_the_final_select(make, fixture_alpha):
    sql = ("WITH c AS (SELECT seg_id, seg_name FROM wh_a.segments_a) "
           "SELECT seg_name FROM c ORDER BY seg_id")
    with ReadOnlyRunner(fixture_alpha, budget=20) as real:
        gw, ctx, _, _ = make(real)
        result = run(gw, sql, ctx)
    assert result.executed_sql == f"{sql} LIMIT {LIMITS.gateway_row_limit}"
    assert [r[0] for r in result.rows] == [f"segment_{i}" for i in range(1, 7)]


def test_set_operation_runs_on_postgres_and_order_by_is_refused(make, fixture_alpha):
    with ReadOnlyRunner(fixture_alpha, budget=20) as real:
        gw, ctx, _, _ = make(real)
        result = run(gw, "SELECT seg_id FROM wh_a.segments_a UNION SELECT site_id "
                         "FROM wh_a.sites_a", ctx)
        assert len(result.rows) == 12
        refusal(gw, "SELECT seg_id FROM wh_a.segments_a UNION SELECT site_id FROM wh_a.sites_a "
                    "ORDER BY 1", ctx, "set_operation_order_by")
        assert real.statements == 1


def test_outer_limit_larger_than_the_cap_is_capped(make, fixture_alpha):
    with ReadOnlyRunner(fixture_alpha, budget=20) as real:
        gw, ctx, _, _ = make(real)
        result = run(gw, "SELECT event_id FROM wh_a.events_a LIMIT 2000", ctx)
    assert len(result.rows) == LIMITS.gateway_row_limit


def test_comment_is_refused_and_nothing_is_sent(make):
    gw, ctx, fake, _ = make()
    refusal(gw, "SELECT 1 AS a -- tail", ctx, "comment_not_allowed")
    refusal(gw, "SELECT 1 AS a /* tail */", ctx, "comment_not_allowed")
    assert fake.calls == []


def test_a_write_is_refused_and_nothing_is_sent(make):
    gw, ctx, fake, _ = make()
    refusal(gw, "DELETE FROM wh_a.events_a", ctx, "not_read_only")
    assert fake.calls == []


# ---------- statement cap ----------
def test_thirteenth_statement_in_a_turn_is_refused(make, admin_conn):
    gw, ctx, fake, _ = make(policy_hash=None)       # no cache: every call is a statement
    cap = LIMITS.max_total_warehouse_statements_per_turn
    assert cap == 12
    for i in range(cap):
        run(gw, f"SELECT {i} AS c", ctx)
    err = refusal(gw, "SELECT 99 AS c", ctx, "statement_cap_exceeded")
    assert len(fake.calls) == cap
    assert err.detail["limit"] == cap
    other = GatewayContext(**{**ctx.__dict__, "turn_id": "turn_2"})
    run(gw, "SELECT 1 AS c", other)
    assert len(fake.calls) == cap + 1
    # Owner decision 19 Dec 2026 (4c review): forget_turn must NOT reset the shared count, so the
    # 13th statement of the same turn is still refused after forget_turn.
    gw.forget_turn("turn_1")
    refusal(gw, "SELECT 100 AS c", ctx, "statement_cap_exceeded")
    assert len(fake.calls) == cap + 1
    sec = _cols(admin_conn, "security_audit", ctx.tenant_id)
    assert [s["payload"]["code"] for s in sec] == ["statement_cap_exceeded"] * 2


def test_a_failed_statement_still_uses_its_slot(make):
    gw, ctx, fake, _ = make(FakeRunner(error=RuntimeError("boom")), policy_hash=None)
    for i in range(LIMITS.max_total_warehouse_statements_per_turn):
        with pytest.raises(RuntimeError):
            run(gw, f"SELECT {i} AS c", ctx)
    refusal(gw, "SELECT 99 AS c", ctx, "statement_cap_exceeded")


# ---------- load windows ----------
@pytest.mark.parametrize("window,hhmm,code", [
    ("10:00-11:00", (10, 30), "load_window"),
    ("10:00-11:00", (12, 0), None),
    ("22:00-02:00", (23, 30), "load_window"),
    ("22:00-02:00", (1, 0), "load_window"),
    ("22:00-02:00", (12, 0), None),
    ("10:00", (12, 0), "load_window_invalid"),
    ("25:00-26:00", (12, 0), "load_window_invalid"),
    ("aa:bb-cc:dd", (12, 0), "load_window_invalid"),
])
def test_load_window(make, window, hhmm, code):
    gw, ctx, fake, state = make(policy=WarehousePolicy(load_windows=["03:00-03:30", window]))
    state["now"] = datetime(2026, 1, 5, *hhmm, tzinfo=timezone.utc)
    if code is None:
        run(gw, "SELECT 1 AS a", ctx)
        assert len(fake.calls) == 1
    else:
        refusal(gw, "SELECT 1 AS a", ctx, code)
        assert fake.calls == []


# ---------- timeout ----------
@pytest.mark.parametrize("policy_s,expected", [(3, 3), (99, LIMITS.per_query_timeout_seconds)])
def test_timeout_is_the_smaller_of_limit_and_policy(make, policy_s, expected):
    gw, ctx, fake, _ = make(policy=WarehousePolicy(statement_timeout_seconds=policy_s))
    run(gw, "SELECT 1 AS a", ctx)
    assert fake.calls[0][2] == expected


def test_real_slow_statement_times_out_and_is_audited(make, fixture_alpha, admin_conn):
    slow = ("SELECT count(*) FROM wh_a.events_a a, wh_a.events_a b, wh_a.events_a c "
            "WHERE a.qty_a + b.qty_a + c.qty_a < 0")
    with ReadOnlyRunner(fixture_alpha, budget=5) as real:
        gw, ctx, _, _ = make(real, policy=WarehousePolicy(statement_timeout_seconds=1))
        with pytest.raises(ReadOnlyViolation) as exc:
            run(gw, slow, ctx)
    assert exc.value.code == "statement_timeout"
    rows = _cols(admin_conn, "gateway_audit", ctx.tenant_id)
    assert [r["status"] for r in rows] == ["timeout"]


def test_runner_error_is_audited_and_reraised(make, admin_conn):
    gw, ctx, _, _ = make(FakeRunner(error=RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        run(gw, "SELECT 1 AS a", ctx)
    rows = _cols(admin_conn, "gateway_audit", ctx.tenant_id)
    assert [r["status"] for r in rows] == ["error"]
    assert _cols(admin_conn, "result_cache", ctx.tenant_id) == []


# ---------- audit ----------
def test_parameter_values_are_in_gateway_audit_and_refusals_in_security_audit(make, admin_conn):
    gw, ctx, fake, _ = make()
    sql = "SELECT 1 AS a WHERE %s = %s"
    result = run(gw, sql, ctx, ("segment_1", 7))
    rows = _cols(admin_conn, "gateway_audit", ctx.tenant_id)
    assert len(rows) == 1
    row = rows[0]
    assert row["params"] == [["s", "segment_1"], ["i", "7"]]
    assert row["sql"] == result.executed_sql
    assert (row["turn_id"], row["user_id"], row["status"], row["row_count"]) == \
        ("turn_1", "user_1", "ok", len(ROWS))
    assert row["ms"] >= 0 and len(row["sql_hash"]) == 64
    refusal(gw, "DROP TABLE wh_a.events_a", ctx, "not_read_only")
    sec = _cols(admin_conn, "security_audit", ctx.tenant_id)
    assert len(sec) == 1
    assert sec[0]["event"] == "gateway_refusal" and sec[0]["user_id"] == "user_1"
    assert sec[0]["payload"]["code"] == "not_read_only"
    assert sec[0]["payload"]["turn_id"] == "turn_1"
    assert "DROP" not in str(sec[0]["payload"])         # the SQL text is not stored there


# ---------- cache ----------
def test_cache_hit_returns_same_typed_rows_without_a_runner_call_or_slot(make):
    gw, ctx, fake, _ = make()
    first = run(gw, "SELECT 1 AS a", ctx)
    second = run(gw, "SELECT 1 AS a", ctx)
    assert not first.from_cache and second.from_cache
    assert second.rows == first.rows == ROWS
    assert [type(v) for v in second.rows[0]] == [type(v) for v in ROWS[0]]
    assert len(fake.calls) == 1
    for i in range(LIMITS.max_total_warehouse_statements_per_turn - 1):
        run(gw, f"SELECT {i + 2} AS a", ctx)           # 1 + 11 = 12 statements still fit
    assert len(fake.calls) == LIMITS.max_total_warehouse_statements_per_turn


def test_expired_cache_entry_runs_again(make):
    gw, ctx, fake, state = make()
    run(gw, "SELECT 1 AS a", ctx)
    state["now"] = T0 + timedelta(minutes=LIMITS.result_cache_ttl_minutes - 1)
    assert run(gw, "SELECT 1 AS a", ctx).from_cache
    state["now"] = T0 + timedelta(minutes=LIMITS.result_cache_ttl_minutes + 1)
    assert not run(gw, "SELECT 1 AS a", ctx).from_cache
    assert len(fake.calls) == 2


def test_missing_freshness_or_policy_hash_means_no_caching(make, admin_conn):
    for over in ({"data_freshness": None}, {"policy_hash": None}, {"policy_hash": ""}):
        gw, ctx, fake, _ = make(**over)
        run(gw, "SELECT 1 AS a", ctx)
        run(gw, "SELECT 1 AS a", ctx)
        assert len(fake.calls) == 2
        assert _cols(admin_conn, "result_cache", ctx.tenant_id) == []


def test_use_cache_false_skips_read_and_write(make, admin_conn):
    gw, ctx, fake, _ = make()
    run(gw, "SELECT 1 AS a", ctx, use_cache=False)
    assert _cols(admin_conn, "result_cache", ctx.tenant_id) == []


def test_parameters_are_part_of_the_cache_key(make):
    gw, ctx, fake, _ = make()
    run(gw, "SELECT 1 AS a WHERE %s = %s", ctx, ("segment_1", 1))
    assert not run(gw, "SELECT 1 AS a WHERE %s = %s", ctx, ("segment_2", 1)).from_cache
    assert run(gw, "SELECT 1 AS a WHERE %s = %s", ctx, ("segment_1", 1)).from_cache


def test_cache_key_parts():
    def k(**over):
        base = dict(tenant_id="ta", model_version=1, sql="SELECT 1", params=("segment_1",),
                    policy_hash="p1", data_freshness="f1")
        return cache.cache_key(**{**base, **over})

    base = k()
    assert len(base) == 64 and base == k()
    assert k(params=("segment_2",)) != base
    assert k(policy_hash="p2") != base
    assert k(model_version=2) != base
    assert k(data_freshness="f2") != base
    assert k(tenant_id="tb") != base
    assert k(sql="SELECT 2") != base
    assert k(params=(1,)) != k(params=("1",))
    assert k(params=(True,)) != k(params=(1,))
    assert k(params=(1,)) == k(params=[1])
    assert k(data_freshness=None) is None
    assert k(data_freshness="") is None
    assert k(policy_hash=None) is None


def test_cache_roundtrip_types_and_rls(pb_db, tenants, admin_conn):
    a, b = tenants(), tenants()
    rows = [(Decimal("1.50"), date(2024, 1, 2), datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
             None, 3, 2.5, "x", True, float("inf"))]
    key = cache.cache_key(a, 1, "SELECT 1", None, "p", "f")
    with connect.connect_app(pb_db) as conn:
        cache.put(conn, a, key, rows, ["c1", "c2"], 1, "f", T0)
        hit = cache.get(conn, a, key, T0)
        assert hit.rows == rows and hit.columns == ["c1", "c2"]
        assert [type(v) for v in hit.rows[0]] == [type(v) for v in rows[0]]
        assert cache.get(conn, b, key, T0) is None
        assert cache.get(conn, a, key, T0 + timedelta(days=1)) is None
        cache.put(conn, a, key, [(1,)], None, 1, "f", T0)          # upsert on the same key
        assert cache.get(conn, a, key, T0).rows == [(1,)]
        with connect.tenant_scope(conn, b):
            assert conn.execute("SELECT count(*) FROM phase_b.result_cache").fetchone()[0] == 0
        with connect.tenant_scope(conn, a):
            assert conn.execute("SELECT count(*) FROM phase_b.result_cache").fetchone()[0] == 1


# ---------- RLS on the audit tables ----------
class _Ctx:
    def __init__(self, tenant):
        self.tenant_id, self.user_id, self.turn_id = tenant, "user_1", "turn_1"


def test_audit_tables_are_isolated_and_append_only(pb_db, tenants):
    a, b = tenants(), tenants()
    with connect.connect_app(pb_db) as conn:
        audit.write_statement(conn, _Ctx(a), "SELECT 1", ("p",), "ok", 5, 1, "h" * 64)
        audit.write_refusal(conn, _Ctx(a), "not_read_only", {"x": 1}, "h" * 64)
        for table in ("gateway_audit", "security_audit"):
            with connect.tenant_scope(conn, b):
                assert conn.execute(f"SELECT count(*) FROM phase_b.{table}").fetchone()[0] == 0
            with connect.tenant_scope(conn, a):
                assert conn.execute(f"SELECT count(*) FROM phase_b.{table}").fetchone()[0] == 1
            for stmt in (f"UPDATE phase_b.{table} SET tenant_id = tenant_id",
                         f"DELETE FROM phase_b.{table}"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with connect.tenant_scope(conn, a):
                        conn.execute(stmt)


# ---------- semaphore ----------
def test_parallel_statements_never_exceed_the_limit(make):
    fake = FakeRunner(delay=0.15)
    gw, ctx, _, _ = make(fake, policy_hash=None)

    async def many():
        await asyncio.gather(*[
            gw.run(f"SELECT {i} AS a", None,
                   GatewayContext(**{**ctx.__dict__, "turn_id": f"turn_{i}"}))
            for i in range(9)])

    asyncio.run(many())
    assert len(fake.calls) == 9
    assert 2 <= fake.peak <= LIMITS.max_parallel_warehouse_statements


# ---------- review fix C1: unencodable parameters are never cached ----------
class _Odd:
    def __str__(self):
        return "same"


def test_cache_key_is_none_for_an_unencodable_parameter():
    for params in ((_Odd(),), {"p": _Odd()}, ([1, 2],)):
        assert cache.cache_key("ta", 1, "SELECT 1", params, "p1", "f1") is None


def test_unencodable_parameter_is_not_cached_through_the_gateway(make, admin_conn):
    gw, ctx, fake, _ = make()
    run(gw, "SELECT 1 AS a WHERE %s = %s", ctx, (_Odd(), 1))
    run(gw, "SELECT 1 AS a WHERE %s = %s", ctx, (_Odd(), 1))
    assert len(fake.calls) == 2
    assert _cols(admin_conn, "result_cache", ctx.tenant_id) == []
