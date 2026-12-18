"""Step 1b: the thin read-only Fabric (T-SQL) runner. No network, except the `fabric` live test,
which is skipped when the connection variables are absent."""
from __future__ import annotations

import os

import pytest

from phase_b.s1 import fabric_runner
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from phase_b.s1.fabric_runner import (
    FabricReadOnlyRunner, FabricSettings, build_connection_string, fabric_settings,
)
from phase_b.s1.runner import LoaderBudgetExceeded, assert_single_select

PREFIX = "TST"
SECRET = "s3cr3t-pw-VALUE"
ENV = {f"{PREFIX}_FABRIC_HOST": "warehouse.example.test", f"{PREFIX}_FABRIC_DATABASE": "db1",
       f"{PREFIX}_FABRIC_USER": "reader@example.test", f"{PREFIX}_FABRIC_PASSWORD": SECRET}


def _settings() -> FabricSettings:
    return fabric_settings(PREFIX, env=ENV)


# ---------- settings ----------
def test_settings_read_from_prefixed_env():
    s = _settings()
    assert (s.host, s.database, s.user) == ("warehouse.example.test", "db1", "reader@example.test")


def test_settings_missing_names_only_names():
    env = {k: v for k, v in ENV.items() if not k.endswith("_USER")}
    env[f"{PREFIX}_FABRIC_DATABASE"] = ""      # empty counts as missing
    with pytest.raises(LoaderRefusal) as ei:
        fabric_settings(PREFIX, env=env)
    msg = str(ei.value)
    assert f"{PREFIX}_FABRIC_USER" in msg and f"{PREFIX}_FABRIC_DATABASE" in msg
    assert SECRET not in msg and "warehouse.example.test" not in msg
    assert f"{PREFIX}_FABRIC_HOST" not in msg and f"{PREFIX}_FABRIC_PASSWORD" not in msg


def test_settings_never_show_password():
    s = _settings()
    assert SECRET not in repr(s) and SECRET not in str(s)


def test_settings_bad_host_refused_without_value():
    env = {**ENV, f"{PREFIX}_FABRIC_HOST": "bad;host"}
    with pytest.raises(LoaderRefusal) as ei:
        fabric_settings(PREFIX, env=env)
    assert "bad;host" not in str(ei.value)


# ---------- guard (T-SQL) ----------
@pytest.mark.parametrize("sql", [
    "SELECT 1",
    "SELECT TOP 5 a, b FROM s.t WHERE a > 1",
    "WITH x AS (SELECT 1 AS a) SELECT a FROM x",
    "SELECT COUNT(*) FROM [s].[t]",
])
def test_guard_accepts_select(sql):
    assert_single_select(sql, dialect="tsql")


@pytest.mark.parametrize("sql", [
    "INSERT INTO t (a) VALUES (1)",
    "UPDATE t SET a = 1",
    "DELETE FROM t",
    "MERGE t USING s ON t.a = s.a WHEN MATCHED THEN DELETE;",
    "EXEC sp_who",
    "EXECUTE xp_cmdshell 'dir'",
    "SELECT * INTO newt FROM t",
    "SELECT * FROM OPENROWSET('a', 'b', 'c')",
    "SELECT * FROM OPENQUERY(srv, 'select 1')",
    "SELECT * FROM OPENDATASOURCE('a', 'b').d.s.t",
    "SELECT sp_executesql(1)",
    "SELECT xp_cmdshell(1)",
    "SELECT 1; SELECT 2",
    "SELECT 1; DROP TABLE t",
    "DROP TABLE t",
    "CREATE TABLE t (a int)",
])
def test_guard_refuses_everything_else(sql):
    with pytest.raises(ReadOnlyViolation):
        assert_single_select(sql, dialect="tsql")


def test_guard_default_dialect_is_still_postgres():
    assert_single_select("SELECT 1 LIMIT 1")             # postgres only
    with pytest.raises(ReadOnlyViolation):
        assert_single_select("SELECT pg_sleep(1)")


# ---------- connection string ----------
def test_connection_string_has_read_only_and_encrypt():
    cs = build_connection_string(_settings())
    assert "ApplicationIntent=ReadOnly" in cs and "Encrypt=yes" in cs
    assert "Authentication=ActiveDirectoryPassword" in cs
    assert "ODBC Driver 18 for SQL Server" in cs
    assert "TrustServerCertificate=no" in cs


def test_connection_string_escapes_braces_in_password():
    s = FabricSettings(host="h.example.test", database="d", user="u", password="a}b;c")
    assert "PWD={a}}b;c}" in build_connection_string(s)


# ---------- fake pyodbc ----------
class _Cursor:
    def __init__(self, conn):
        self.conn, self.description, self._rows = conn, None, []

    def execute(self, sql, *params):
        self.conn.executed.append((sql, params))
        self.description = [("a",)]
        self._rows = [(1,), (2,)]
        return self

    def fetchall(self):
        return self._rows

    def close(self):
        pass


class _Conn:
    def __init__(self, **kw):
        self.kw, self.executed, self.timeout, self.closed = kw, [], None, False

    def cursor(self):
        return _Cursor(self)

    def close(self):
        self.closed = True


@pytest.fixture
def fake(monkeypatch):
    made: list[_Conn] = []

    def connect(cs, **kw):
        c = _Conn(cs=cs, **kw)
        made.append(c)
        return c

    monkeypatch.setattr(fabric_runner.pyodbc, "connect", connect)
    return made


def test_run_returns_tuples_and_sets_session(fake):
    with FabricReadOnlyRunner(_settings(), budget=5, timeout_seconds=7) as r:
        assert r.run("SELECT 1 AS a", (3,)) == [(1,), (2,)]
        conn = fake[0]
        assert conn.kw["autocommit"] is True
        assert conn.timeout == 7
        assert conn.executed == [("SELECT 1 AS a", (3,))]
        assert "ApplicationIntent=ReadOnly" in conn.kw["cs"]
    assert conn.closed


def test_run_smaller_call_timeout_wins(fake):
    r = FabricReadOnlyRunner(_settings(), budget=5, timeout_seconds=10)
    r.run("SELECT 1", timeout_seconds=3)
    r.run("SELECT 1", timeout_seconds=99)
    assert fake[0].timeout == 10 and r.timeouts_used == {3, 10}


def test_budget_counting(fake):
    r = FabricReadOnlyRunner(_settings(), budget=2)
    r.run("SELECT 1")
    r.run("SELECT 2")
    with pytest.raises(LoaderBudgetExceeded):
        r.run("SELECT 3")
    assert r.statements == 2 and len(r.log) == 2
    r2 = FabricReadOnlyRunner(_settings(), budget=10)
    r2.run("SELECT 1")
    with pytest.raises(LoaderBudgetExceeded):
        r2.run("SELECT 2", budget=1)                       # a call may only lower the budget


def test_refused_statement_is_not_counted_and_not_run(fake):
    r = FabricReadOnlyRunner(_settings(), budget=5)
    with pytest.raises(ReadOnlyViolation):
        r.run("DELETE FROM t")
    assert r.statements == 0 and fake == []


def test_connect_error_is_scrubbed(monkeypatch):
    seen = {}

    def boom(cs, **kw):
        seen["cs"] = cs
        raise fabric_runner.pyodbc.Error("28000", f"Login failed for {cs}")

    monkeypatch.setattr(fabric_runner.pyodbc, "connect", boom)
    r = FabricReadOnlyRunner(_settings(), budget=5)
    with pytest.raises(LoaderRefusal) as ei:
        r.run("SELECT 1")
    for text in (str(ei.value), repr(ei.value), str(ei.value.detail)):
        assert SECRET not in text and seen["cs"] not in text
        assert "reader@example.test" not in text and "warehouse.example.test" not in text
    assert ei.value.__cause__ is None and ei.value.__suppress_context__


def test_failed_connect_is_not_counted_as_a_statement(monkeypatch):
    calls = {"n": 0}

    def flaky(cs, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise fabric_runner.pyodbc.Error("FA004", "sign-in failed")
        return _Conn(cs=cs, **kw)

    monkeypatch.setattr(fabric_runner.pyodbc, "connect", flaky)
    r = FabricReadOnlyRunner(_settings(), budget=1)
    with pytest.raises(LoaderRefusal) as ei:
        r.run("SELECT 1")
    assert ei.value.code == "fabric_connect_failed"
    assert r.statements == 0 and r.log == []        # nothing reached the warehouse
    assert r.run("SELECT 1") == [(1,), (2,)]        # the budget of 1 is still available
    assert r.statements == 1 and len(r.log) == 1


def test_query_error_is_scrubbed_and_typed(fake, monkeypatch):
    def execute(self, sql, *params):
        raise fabric_runner.pyodbc.Error("42S22", f"Invalid column; PWD={SECRET}; UID=reader@example.test")

    monkeypatch.setattr(_Cursor, "execute", execute)
    r = FabricReadOnlyRunner(_settings(), budget=5)
    with pytest.raises(LoaderRefusal) as ei:
        r.run("SELECT 1")
    assert ei.value.code == "fabric_query_failed" and ei.value.detail["sqlstate"] == "42S22"
    assert SECRET not in str(ei.value) and "reader@example.test" not in str(ei.value)


def test_timeout_maps_to_statement_timeout(fake, monkeypatch):
    def execute(self, sql, *params):
        raise fabric_runner.pyodbc.Error("HYT00", "Query timeout expired")

    monkeypatch.setattr(_Cursor, "execute", execute)
    r = FabricReadOnlyRunner(_settings(), budget=5, timeout_seconds=4)
    with pytest.raises(ReadOnlyViolation) as ei:
        r.run("SELECT 1")
    assert ei.value.code == "statement_timeout" and ei.value.detail == {"seconds": 4}


# ---------- live (skipped without the variables) ----------
@pytest.mark.fabric
def test_live_select_one():
    prefix = os.environ.get("PHASE_B_FABRIC_PREFIX")
    if not prefix:
        pytest.skip("PHASE_B_FABRIC_PREFIX is not set")
    names = [f"{prefix}_FABRIC_{n}" for n in ("HOST", "DATABASE", "USER", "PASSWORD")]
    if not all(os.environ.get(n) for n in names):
        pytest.skip("Fabric connection variables are not set")
    with FabricReadOnlyRunner(fabric_settings(prefix), budget=2, timeout_seconds=30) as r:
        assert r.run("SELECT 1") == [(1,)]
