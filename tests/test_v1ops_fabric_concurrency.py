"""v1.0 ops item 3: the T-SQL runners under parallel statements (gateway B9 runs up to
LIMITS.max_parallel_warehouse_statements statements at once, each in its own thread).

A fake pyodbc (no network) and a fake duckdb module. Like a real single-stream connection without
MARS, a fake connection holds ONE current result: two statements on one connection at the same time
would mix their rows. Each fake connection also records any use by two threads at once.
Synchronisation is by barriers and events (no sleeps). Synthetic names only."""
from __future__ import annotations

import asyncio
import sys
import threading
import types
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from phase_b.config import LIMITS
from phase_b.s1 import fabric_runner
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from phase_b.s1.fabric_runner import FabricReadOnlyRunner, FabricSettings
from phase_b.s1.runner import LoaderBudgetExceeded

SETTINGS = FabricSettings(host="wh.example.test", database="wh_synth", user="svc@example.test",
                          password="synthetic-pw")
PARALLEL = LIMITS.max_parallel_warehouse_statements
WAIT = 10       # seconds: only an upper bound for a broken run; a passing run never waits on it


# ================================================================ fake pyodbc
class FakeOdbc:
    """Everything the fake pyodbc saw. `gate`: when set, every execute waits on it (a barrier)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.conns: list[_Conn] = []
        self.violations: list[str] = []
        self.gate: threading.Barrier | None = None
        self.fail_sql: dict[str, tuple] = {}        # sql -> pyodbc.Error args
        self.connect_hook = None

    def connect(self, cs, **kw):
        if self.connect_hook is not None:
            self.connect_hook()
        c = _Conn(self, cs, kw)
        with self.lock:
            self.conns.append(c)
        return c


class _Conn:
    def __init__(self, fake: FakeOdbc, cs: str, kw: dict):
        self.fake, self.cs, self.kw = fake, cs, kw
        self.timeout = None
        self.closed = False
        self.result: list[tuple] = []          # ONE current result per connection
        self.description = None
        self.timeouts_seen: list[int] = []
        self._busy = threading.Lock()

    def cursor(self):
        if self.closed:
            self.fake.violations.append("cursor on a closed connection")
        return _Cursor(self)

    def close(self):
        if not self._busy.acquire(blocking=False):
            self.fake.violations.append("connection closed while a statement runs on it")
        else:
            self._busy.release()
        self.closed = True


class _Cursor:
    def __init__(self, conn: _Conn):
        self.conn, self.holds = conn, False

    @property
    def description(self):
        return self.conn.description

    def execute(self, sql, *params):
        c = self.conn
        if not c._busy.acquire(blocking=False):
            c.fake.violations.append("connection used by two threads at once")
        else:
            self.holds = True
        c.timeouts_seen.append(c.timeout)
        c.description = [("v", str, None, None, None, None, None)]
        c.result = [(sql, params)]
        if c.fake.gate is not None:
            c.fake.gate.wait(WAIT)
        if sql in c.fake.fail_sql:
            raise fabric_runner.pyodbc.Error(*c.fake.fail_sql[sql])
        return self

    def fetchall(self):
        return list(self.conn.result)

    def close(self):
        if self.holds:
            self.holds = False
            self.conn._busy.release()


@pytest.fixture
def odbc(monkeypatch):
    f = FakeOdbc()
    monkeypatch.setattr(fabric_runner.pyodbc, "connect", f.connect)
    return f


def _sql(i: int) -> str:
    return f"SELECT {i} AS v"


def _assert_read_only_session(conns):
    for c in conns:
        assert "ApplicationIntent=ReadOnly" in c.cs and "Encrypt=yes" in c.cs
        assert c.kw["autocommit"] is True


# ================================================================ Fabric: results, exclusivity, count
def test_three_parallel_statements_each_get_their_own_rows(odbc):
    odbc.gate = threading.Barrier(PARALLEL)          # all three are inside execute at the same time
    r = FabricReadOnlyRunner(SETTINGS, budget=100, timeout_seconds=9)
    with ThreadPoolExecutor(PARALLEL) as ex:
        got = list(ex.map(lambda i: r.run(_sql(i), (i,)), range(PARALLEL)))
    assert got == [[(_sql(i), (i,))] for i in range(PARALLEL)]       # never mixed
    assert odbc.violations == []
    assert len(odbc.conns) == PARALLEL                 # one connection per parallel statement
    _assert_read_only_session(odbc.conns)              # read-only settings on EVERY connection
    assert all(c.timeouts_seen == [9] for c in odbc.conns)
    assert r.statements == PARALLEL and sorted(r.log) == sorted(_sql(i) for i in range(PARALLEL))
    r.close()
    assert all(c.closed for c in odbc.conns)


def test_connections_are_reused_one_after_the_other(odbc):
    r = FabricReadOnlyRunner(SETTINGS, budget=10)
    for i in range(4):
        assert r.run(_sql(i)) == [(_sql(i), ())]
    assert len(odbc.conns) == 1 and r.connections_opened == 1
    r.close()
    assert odbc.conns[0].closed


def test_the_count_is_exact_under_contention(odbc):
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)                        # many thread switches
    try:
        r = FabricReadOnlyRunner(SETTINGS, budget=1000)
        n = 50
        start = threading.Barrier(n)

        def one(i):
            start.wait(WAIT)
            return r.run(_sql(i))

        with ThreadPoolExecutor(n) as ex:
            got = list(ex.map(one, range(n)))
    finally:
        sys.setswitchinterval(old)
    assert got == [[(_sql(i), ())] for i in range(n)]
    assert odbc.violations == []
    assert r.statements == n and len(r.log) == n
    assert r.connections_opened == len(odbc.conns) <= PARALLEL   # bounded, never one per thread
    r.close()
    assert all(c.closed for c in odbc.conns)


def test_the_budget_holds_when_two_statements_race(odbc):
    """budget=1: the first call is still signing in when the second one checks the budget."""
    entered, release = threading.Event(), threading.Event()
    calls = {"n": 0}

    def hold_first():
        calls["n"] += 1
        if calls["n"] == 1:
            entered.set()
            release.wait(WAIT)

    odbc.connect_hook = hold_first
    r = FabricReadOnlyRunner(SETTINGS, budget=1)
    out: dict[str, object] = {}

    def first():
        out["a"] = r.run(_sql(1))

    def second():
        try:
            out["b"] = r.run(_sql(2))
        except LoaderBudgetExceeded as e:
            out["b"] = e

    ta = threading.Thread(target=first)
    ta.start()
    assert entered.wait(WAIT)
    tb = threading.Thread(target=second)
    tb.start()
    tb.join(WAIT)                       # the refusal must not wait for the first statement
    b_done = not tb.is_alive()
    release.set()
    ta.join(WAIT)
    tb.join(WAIT)
    assert b_done
    assert isinstance(out["b"], LoaderBudgetExceeded)
    assert out["a"] == [(_sql(1), ())]
    assert r.statements == 1 and r.log == [_sql(1)]


def test_a_failed_sign_in_gives_the_budget_back_under_parallel_calls(odbc):
    calls = {"n": 0}
    lock = threading.Lock()

    def fail_first():
        with lock:
            calls["n"] += 1
            first = calls["n"] == 1
        if first:
            raise fabric_runner.pyodbc.Error("FA004", "sign-in failed")

    odbc.connect_hook = fail_first
    r = FabricReadOnlyRunner(SETTINGS, budget=1)
    with pytest.raises(LoaderRefusal) as ei:
        r.run(_sql(1))
    assert ei.value.code == "fabric_connect_failed"
    assert r.statements == 0 and r.log == []
    assert r.run(_sql(2)) == [(_sql(2), ())]
    assert r.statements == 1


# ================================================================ Fabric: release after error and timeout
@pytest.mark.parametrize("err, expected", [
    (("42S22", "Invalid column"), "fabric_query_failed"),
    (("HYT00", "Query timeout expired"), "statement_timeout"),
])
def test_a_connection_is_closed_after_an_error_or_a_timeout(odbc, err, expected):
    odbc.fail_sql[_sql(0)] = err
    r = FabricReadOnlyRunner(SETTINGS, budget=10, timeout_seconds=4)
    with pytest.raises((LoaderRefusal, ReadOnlyViolation)) as ei:
        r.run(_sql(0))
    assert ei.value.code == expected
    assert len(odbc.conns) == 1 and odbc.conns[0].closed      # never reused after a failure
    assert r.run(_sql(1)) == [(_sql(1), ())]                  # the next statement gets a new one
    assert len(odbc.conns) == 2 and not odbc.conns[1].closed
    _assert_read_only_session(odbc.conns)
    r.close()
    assert odbc.conns[1].closed and odbc.violations == []


def test_parallel_failures_release_their_slots(odbc):
    """Three parallel statements fail (one timeout, two errors); then three more run in parallel."""
    odbc.gate = threading.Barrier(PARALLEL)
    odbc.fail_sql = {_sql(0): ("HYT00", "timeout"), _sql(1): ("42000", "x"), _sql(2): ("42S02", "y")}
    r = FabricReadOnlyRunner(SETTINGS, budget=100)

    def one(i):
        try:
            return r.run(_sql(i))
        except (LoaderRefusal, ReadOnlyViolation) as e:
            return e.code

    with ThreadPoolExecutor(PARALLEL) as ex:
        codes = list(ex.map(one, range(PARALLEL)))
    assert codes == ["statement_timeout", "fabric_query_failed", "fabric_query_failed"]
    assert len(odbc.conns) == PARALLEL and all(c.closed for c in odbc.conns)
    odbc.gate = threading.Barrier(PARALLEL)
    with ThreadPoolExecutor(PARALLEL) as ex:
        got = list(ex.map(lambda i: r.run(_sql(i)), range(10, 10 + PARALLEL)))
    assert got == [[(_sql(i), ())] for i in range(10, 10 + PARALLEL)]
    assert odbc.violations == [] and r.statements == 2 * PARALLEL
    r.close()
    assert all(c.closed for c in odbc.conns)


def test_close_during_a_statement_closes_that_connection_when_it_is_given_back(odbc):
    entered, release = threading.Event(), threading.Event()

    class Gate:
        def wait(self, _t):
            entered.set()
            release.wait(WAIT)

    odbc.gate = Gate()
    r = FabricReadOnlyRunner(SETTINGS, budget=10)
    t = threading.Thread(target=lambda: r.run(_sql(1)))
    t.start()
    assert entered.wait(WAIT)
    r.close()                                   # must not close a connection in use
    release.set()
    t.join(WAIT)
    assert odbc.violations == []
    assert odbc.conns[0].closed                 # closed when it was given back
    odbc.gate = None
    assert r.run(_sql(2)) == [(_sql(2), ())]    # the runner still works after close()
    assert len(odbc.conns) == 2
    r.close()


# ================================================================ Fabric through the real Gateway
@pytest.fixture
def clean_tenant(admin_conn):
    t = f"tenant_{uuid.uuid4().hex[:10]}"
    yield t
    for table in ("result_cache", "gateway_audit", "security_audit", "turn_statements"):
        admin_conn.execute(f"DELETE FROM phase_b.{table} WHERE tenant_id = %s", (t,))


def test_three_parallel_statements_through_the_gateway(odbc, pb_db, clean_tenant):
    from tests.step3b_common import ctx, gateway

    odbc.gate = threading.Barrier(PARALLEL)
    r = FabricReadOnlyRunner(SETTINGS, budget=100)
    gw = gateway(r, pb_db)
    c = ctx(clean_tenant)
    sqls = [f"SELECT {i} AS v FROM wh.t" for i in range(PARALLEL)]

    async def go():
        return await asyncio.gather(*(gw.run(s, [], c, use_cache=False) for s in sqls))

    results = asyncio.run(go())
    for i, res in enumerate(results):
        assert res.rows == [(res.executed_sql, ())] and f" {i} AS v FROM wh.t" in res.executed_sql
    assert len({res.executed_sql for res in results}) == PARALLEL
    assert odbc.violations == [] and len(odbc.conns) == PARALLEL
    _assert_read_only_session(odbc.conns)
    assert r.statements == PARALLEL
    r.close()
    assert all(c_.closed for c_ in odbc.conns)


# ================================================================ DuckDB runner: same pattern
class _DuckErr(Exception):
    pass


class _DuckInterrupt(_DuckErr):
    pass


class FakeDuck:
    def __init__(self):
        self.lock = threading.Lock()
        self.conns: list[_DuckConn] = []
        self.violations: list[str] = []
        self.gate: threading.Barrier | None = None
        self.module = types.ModuleType("duckdb")
        self.module.Error = _DuckErr
        self.module.InterruptException = _DuckInterrupt
        self.module.connect = self.connect

    def connect(self, path, read_only=False):
        c = _DuckConn(self, read_only)
        with self.lock:
            self.conns.append(c)
        return c


class _DuckConn:
    def __init__(self, fake: FakeDuck, read_only: bool, parent=None):
        self.fake, self.read_only, self.parent = fake, read_only, parent
        self.closed = False
        self.result: list[tuple] = []
        self.description = None
        self.interrupted = 0
        self._busy = threading.Lock()

    def cursor(self):
        c = _DuckConn(self.fake, self.read_only, parent=self)
        with self.fake.lock:
            self.fake.conns.append(c)
        return c

    def execute(self, sql, params=None):
        if not self._busy.acquire(blocking=False):
            self.fake.violations.append("connection used by two threads at once")
            held = False
        else:
            held = True
        try:
            self.description = [("v", "VARCHAR")]
            self.result = [(sql, tuple(params or ()))]
            if self.fake.gate is not None:
                self.fake.gate.wait(WAIT)
            return self
        finally:
            if held:
                self._busy.release()

    def fetchall(self):
        return list(self.result)

    def interrupt(self):
        self.interrupted += 1

    def close(self):
        self.closed = True


@pytest.fixture
def duck(monkeypatch):
    f = FakeDuck()
    monkeypatch.setitem(sys.modules, "duckdb", f.module)
    return f


def test_duckdb_three_parallel_statements_each_get_their_own_rows(duck, tmp_path):
    from phase_b.s1.duckdb_runner import DuckDbReadOnlyRunner

    duck.gate = threading.Barrier(PARALLEL)
    r = DuckDbReadOnlyRunner(tmp_path / "w.duckdb", budget=100)
    with ThreadPoolExecutor(PARALLEL) as ex:
        got = list(ex.map(lambda i: r.run(_sql(i), (i,)), range(PARALLEL)))
    assert [g[0][1] for g in got] == [(i,) for i in range(PARALLEL)]     # never mixed
    assert duck.violations == []
    assert all(c.read_only for c in duck.conns)
    assert r.statements == PARALLEL and len(r.log) == PARALLEL
    r.close()
    assert all(c.closed for c in duck.conns)


def test_duckdb_count_is_exact_and_budget_holds_under_contention(duck, tmp_path):
    from phase_b.s1.duckdb_runner import DuckDbReadOnlyRunner

    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        r = DuckDbReadOnlyRunner(tmp_path / "w.duckdb", budget=30)
        n = 50
        start = threading.Barrier(n)

        def one(i):
            start.wait(WAIT)
            try:
                return r.run(_sql(i), (i,))
            except LoaderBudgetExceeded:
                return "budget"

        with ThreadPoolExecutor(n) as ex:
            got = list(ex.map(one, range(n)))
    finally:
        sys.setswitchinterval(old)
    assert got.count("budget") == n - 30
    assert r.statements == 30 and len(r.log) == 30
    assert duck.violations == []
    r.close()
