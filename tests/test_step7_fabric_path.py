"""Step 7 prep: the Engine -> Fabric path, proven with a FAKE pyodbc (no warehouse is ever contacted).

Path under test: IR -> CubeEngine on a mssql CubeProcess (compiles with no live connection) -> sql_checks (T-SQL, @_n by
index) -> Gateway (TOP row limit, audit, turn cap) -> FabricReadOnlyRunner with pyodbc faked. Synthetic fixtures
(alpha, beta) only. The throw-away Postgres database is used only as the gateway store (audit, turn counter).

For each query the tests assert on what the fake cursor received: exactly ONE statement, equal to the gateway's executed
text, T-SQL with TOP (n) on the outermost SELECT and `?` placeholders; the bound values in order; a read-only session;
check_policy_sql on that very text (placeholders read back by index); the audit row; the turn counter; the rows."""
from __future__ import annotations

import asyncio
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import pytest
import sqlglot
from sqlglot import exp
from sqlglot.tokens import TokenType

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.contracts.plan import CrossFactCombine
from phase_b.db import connect
from phase_b.engine import rls
from phase_b.engine.crossview import run_crossview
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.cube.process import CubeProcess
from phase_b.engine.sql_checks import check_policy_sql
from phase_b.gateway import turn_counter
from phase_b.gateway.gateway import Gateway
from phase_b.gateway.guard import GatewayRefusal
from phase_b.index import policy
from phase_b.s1 import fabric_runner
from phase_b.s1.fabric_runner import FabricReadOnlyRunner, FabricSettings
from tests.step3b_common import ctx, doc, new_tenant, user

RUN = asyncio.run
ALL = TimeRange(kind="all_time")
MEASURE_A = "events_a.measure_b"
MD, MG, MF, MH = "flows_b.measure_d", "ledger_b.measure_g", "flow_lines_b.measure_f", "snap_b.measure_h"
EK_B, EK_C = "flows_b.entity_key", "ledger_b.entity_key"
CH_NOT_NULL = Filter(member="flows_b.channel_b", op="is_not_null")


# ================================================================ fake pyodbc
class _Cursor:
    def __init__(self, conn):
        self.conn, self.description, self._rows = conn, None, []

    def execute(self, sql, *params):
        self.conn.fake.executed.append((sql, params))
        self.description = [(c, str, None, None, None, None, None) for c in self.conn.fake.columns]
        self._rows = list(self.conn.fake.rows)
        return self

    def fetchall(self):
        return self._rows

    def close(self):
        pass


class _Conn:
    def __init__(self, fake, cs, kw):
        self.fake, self.cs, self.kw, self.timeout, self.closed = fake, cs, kw, None, False

    def cursor(self):
        return _Cursor(self)

    def close(self):
        self.closed = True


class Fake:
    """Everything the fake pyodbc saw. `columns` / `rows` are what the fake cursor answers with."""

    def __init__(self):
        self.executed: list[tuple[str, tuple]] = []
        self.conns: list[_Conn] = []
        self.columns: list[str] = ["c0"]
        self.rows: list[tuple] = []


@pytest.fixture
def fake(monkeypatch):
    f = Fake()

    def connect_(cs, **kw):
        c = _Conn(f, cs, kw)
        f.conns.append(c)
        return c

    monkeypatch.setattr(fabric_runner.pyodbc, "connect", connect_)
    return f


# ================================================================ rig: engine + gateway + fake runner
SETTINGS = FabricSettings(host="fabric.example.test", database="wh_synth", user="svc_synth", password="synthetic-pw")


@dataclass
class Pack:
    eng: CubeEngine
    runner: FabricReadOnlyRunner
    tenant: str
    d: dict
    pb_db: str

    def reset(self) -> None:
        self.runner.close()
        self.runner.statements = 0
        self.runner.log.clear()

    def store(self):
        return connect.connect_app(self.pb_db)

    def gw_ctx(self, turn=None):
        return ctx(self.tenant, turn=turn or uuid.uuid4().hex, freshness=uuid.uuid4().hex)

    def tables(self) -> dict[str, str]:
        info = policy.get_model(self.d)
        return {ds: ".".join(info._m.ds_ext[ds].ident.parts) for ds in info._m.ds_ext}

    def policies(self, usr, *views) -> dict:
        out: dict = {}
        for v in views:
            out.update(rls.view_policies(self.d, usr, v, self.tenant))
        return out


@pytest.fixture(scope="module")
def mssql_proc():
    p = CubeProcess(engine="mssql").start()
    try:
        yield p
    finally:
        p.stop()


def _pack(mssql_proc, pb_db, name) -> Pack:
    runner = FabricReadOnlyRunner(SETTINGS, budget=1000)
    eng = CubeEngine(mssql_proc, Gateway(runner, lambda: connect.connect_app(pb_db)))
    tenant, d = new_tenant(), doc(name)
    eng.register(tenant, 1, d)
    return Pack(eng, runner, tenant, d, pb_db)


@pytest.fixture(scope="module")
def alpha_pack(mssql_proc, pb_db):
    p = _pack(mssql_proc, pb_db, "alpha")
    yield p
    p.runner.close()


@pytest.fixture(scope="module")
def beta_pack(mssql_proc, pb_db):
    p = _pack(mssql_proc, pb_db, "beta")
    yield p
    p.runner.close()


@pytest.fixture
def alpha(alpha_pack, fake):
    alpha_pack.reset()
    return alpha_pack


@pytest.fixture
def beta(beta_pack, fake):
    beta_pack.reset()
    return beta_pack


# ================================================================ helpers
def _tokens(sql: str):
    return sqlglot.Dialect.get_or_raise("tsql").tokenize(sql)


def to_numbered(sql: str) -> str:
    """Gateway form `?` -> `@_1, @_2 ...` in text order (tokens: a `?` inside a string is never touched)."""
    spots = [t.start for t in _tokens(sql) if t.token_type == TokenType.PLACEHOLDER and t.text == "?"]
    out, last = [], 0
    for k, start in enumerate(spots, 1):
        out += [sql[last:start], f"@_{k}"]
        last = start + 1
    return "".join(out) + sql[last:]


def top_of_outermost(sql: str) -> int:
    tree = sqlglot.parse_one(re.sub(r"@_\d+", "NULL", to_numbered(sql)), read="tsql")
    assert isinstance(tree, exp.Select)
    lim = tree.args.get("limit")
    assert lim is not None, "the outermost SELECT has no TOP"
    return int(lim.find(exp.Literal).name)


def cube_order(cube_sql: str, cube_params: list) -> list:
    """Reference binding: Cube's @_n in order of appearance -> params[n-1]."""
    return [cube_params[int(n) - 1] for n in re.findall(r"@_(\d+)", cube_sql)]


def audit_rows(p: Pack, turn: str) -> list[tuple]:
    conn = p.store()
    try:
        with connect.tenant_scope(conn, p.tenant):
            return [tuple(r) for r in conn.execute(
                "SELECT sql, status, row_count FROM phase_b.gateway_audit WHERE turn_id = %s", (turn,)).fetchall()]
    finally:
        conn.close()


def refusal_codes(p: Pack, turn: str) -> list[str]:
    conn = p.store()
    try:
        with connect.tenant_scope(conn, p.tenant):
            return [r[0] for r in conn.execute(
                "SELECT payload->>'code' FROM phase_b.security_audit WHERE event = 'gateway_refusal' "
                "AND payload->>'turn_id' = %s ORDER BY id", (turn,)).fetchall()]
    finally:
        conn.close()


def turn_count(p: Pack, turn: str) -> int:
    conn = p.store()
    try:
        return turn_counter.count(conn, p.tenant, turn)
    finally:
        conn.close()


def assert_fabric_statement(p: Pack, fake: Fake, c, sql: str, params, rows, policies: dict, *, expect_policy: bool,
                            returned_rows=None) -> None:
    """The proof for ONE statement that passed engine -> gateway -> FabricReadOnlyRunner."""
    # 1. exactly one statement reached the (fake) cursor, and it is the gateway's executed text
    assert len(fake.executed) == 1
    got_sql, got_params = fake.executed[0]
    assert got_sql == sql and got_params == tuple(params)
    assert p.runner.log == [sql] and p.runner.statements == 1
    # 2. T-SQL shape: TOP (n) on the outermost SELECT, `?` placeholders, nothing Postgres
    assert top_of_outermost(sql) == LIMITS.gateway_row_limit
    assert f"TOP ({LIMITS.gateway_row_limit})" in sql
    assert ("?" in sql) == bool(params) and "@_" not in sql and "%s" not in sql and not re.search(r"\bLIMIT\b", sql)
    n_marks = len([t for t in _tokens(sql) if t.token_type == TokenType.PLACEHOLDER])
    assert n_marks == len(params)
    # 3. read-only, encrypted, autocommit session; one connection
    assert len(fake.conns) == 1
    conn = fake.conns[0]
    assert "ApplicationIntent=ReadOnly" in conn.cs and "Encrypt=yes" in conn.cs
    assert conn.kw["autocommit"] is True
    # 4. SEC-3 on the FINAL text: `?` read back as @_k by position, so the predicate value at each index is checked
    numbered = to_numbered(sql)
    check_policy_sql(numbered, list(params), "tsql", policies, p.tables())
    if expect_policy:
        assert any(pol.grants or pol.denies for pol in policies.values())
    # 5. audit row and turn counter
    turn = c.turn_id
    audited = audit_rows(p, turn)
    assert len(audited) == 1
    assert audited[0][0] == sql and audited[0][1] == "ok" and audited[0][2] == len(fake.rows)
    assert turn_count(p, turn) == 1
    # 6. rows from the fake cursor come back
    assert rows == (returned_rows if returned_rows is not None else [tuple(r) for r in fake.rows])


def run_ir(p: Pack, fake: Fake, ir: IRv1, usr, rows, *, returned_rows=None, expect_policy=True):
    cq = p.eng.compile(ir, usr, p.gw_ctx())
    c = p.gw_ctx()
    fake.columns = [f"c{i}" for i in range(len(rows[0]))]
    fake.rows = rows
    res = RUN(p.eng.execute(cq, c))
    assert res.status == "ok", (res.status, res.error_code)
    assert res.sql != cq.cube_sql and cq.dialect == "tsql"
    assert res.params == cq.params
    assert_fabric_statement(p, fake, c, res.sql, res.params, res.rows, p.policies(usr, ir.view),
                            expect_policy=expect_policy, returned_rows=returned_rows)
    return cq, res


# ================================================================ alpha
def test_alpha_scalar_without_a_grant(alpha, fake):
    usr = user(alpha.tenant, "role_all")
    ir = IRv1(view="view_a", measures=[MEASURE_A], time=ALL)
    cq, res = run_ir(alpha, fake, ir, usr, [(Decimal("123"),)], expect_policy=False)
    assert res.rows == [(Decimal("123"),)] and res.columns == [MEASURE_A]
    assert fake.executed[0][1] == ()                       # no filter, no grant: nothing is bound


def test_alpha_breakdown_with_a_grant_binds_the_grant_values_in_order(alpha, fake):
    usr = user(alpha.tenant, "role_a")
    ir = IRv1(view="view_a", measures=[MEASURE_A], dimensions=["events_a.region_code"], time=ALL)
    cq, res = run_ir(alpha, fake, ir, usr, [("code_1", Decimal("5")), ("code_2", Decimal("7"))])
    assert res.columns == ["events_a.region_code", MEASURE_A]
    assert res.rows == [("code_1", Decimal("5")), ("code_2", Decimal("7"))]
    params = list(fake.executed[0][1])
    assert sorted(params) == ["code_1", "code_2"]          # the grant, and nothing else
    assert params == cube_order(cq.cube_sql, cq.cube_params)


@pytest.mark.parametrize("null_policy,needle", [(None, "IS NULL"), ("exclude", "IS NOT NULL")])
def test_alpha_not_in_with_null_rule_and_a_grant(alpha, fake, null_policy, needle):
    usr = user(alpha.tenant, "role_a")
    f = Filter(member="events_a.region_code", op="not_in", values=["code_3"], null_policy=null_policy)
    ir = IRv1(view="view_a", measures=[MEASURE_A], time=ALL, filters=[f])
    cq, res = run_ir(alpha, fake, ir, usr, [(Decimal("9"),)])
    sql, params = fake.executed[0]
    assert needle in sql and "<> ?" in sql
    assert params.count("code_3") == 1 and {"code_1", "code_2"} <= set(params)    # filter value + grant values
    assert list(params) == cube_order(cq.cube_sql, cq.cube_params)


# ================================================================ beta
def test_beta_scalar(beta, fake):
    usr = user(beta.tenant, "role_b2")
    ir = IRv1(view="view_b", measures=[MD], time=ALL)
    run_ir(beta, fake, ir, usr, [(Decimal("77.5"),)], expect_policy=False)


def test_beta_breakdown_with_a_deny_rule(beta, fake):
    usr = user(beta.tenant, "role_b")
    ir = IRv1(view="view_c", measures=[MG], dimensions=["ledger_b.zone_b"], time=ALL)
    cq, res = run_ir(beta, fake, ir, usr, [("zone_1", Decimal("1")), (None, Decimal("2"))])
    sql, params = fake.executed[0]
    assert list(params).count("zone_3") == 1               # the denied value is bound, the rows of it are not returned
    assert "zone_b" in sql and "IS NULL" in sql            # deny keeps NULL zones (NULL rule)
    assert list(params) == cube_order(cq.cube_sql, cq.cube_params)


def test_beta_cross_view_form_c_compare_is_one_statement_with_the_deny_predicate(beta, fake):
    usr = user(beta.tenant, "role_b")
    c = beta.gw_ctx()
    sides = [IRv1(view="view_b", measures=[MF], dimensions=[EK_B], time=ALL, filters=[CH_NOT_NULL]),
             IRv1(view="view_c", measures=[MG], dimensions=[EK_C], time=ALL)]
    comb = CrossFactCombine(side_indices=[0, 1], ops=[], shared_dimensions=["dim_shared"])
    fake.columns = ["k", "m_a", "m_b", "in_a", "in_b"]
    fake.rows = [(1, Decimal("3.5"), Decimal("4.5"), 1, 1), (2, Decimal("1"), None, 1, 0)]
    res = RUN(run_crossview(beta.eng, sides, comb, usr, c))
    assert (res.status, res.error_code) == ("ok", None)
    assert res.statements == 1 and "WITH" in res.sql.upper()
    pols = beta.policies(usr, "view_b", "view_c")
    assert_fabric_statement(beta, fake, c, res.sql, res.params, [tuple(r[:5]) for r in res.rows], pols,
                            expect_policy=True, returned_rows=[tuple(r) for r in fake.rows])
    assert list(fake.executed[0][1]).count("zone_3") == 1


def test_beta_semi_additive_latest_snapshot(beta, fake):
    usr = user(beta.tenant, "role_b2")
    ir = IRv1(view="view_d", measures=[MH], time=ALL)
    cq = beta.eng.compile(ir, usr, beta.gw_ctx())
    assert cq.semi is not None and cq.semi.tail == 2
    day = datetime(2024, 12, 31)
    c = beta.gw_ctx()
    fake.columns = [f"c{i}" for i in range(len(cq.columns) + cq.semi.tail)]
    fake.rows = [(Decimal("1000"), 42, day)]                # value, inner row count (hidden), snapshot day (hidden)
    res = RUN(beta.eng.execute(cq, c))
    assert res.status == "ok" and res.rows == [(Decimal("1000"),)]
    assert res.notes == [f"{MH}: latest snapshot 2024-12-31"]
    assert_fabric_statement(beta, fake, c, res.sql, res.params, [(Decimal("1000"), 42, day)],
                            beta.policies(usr, "view_d"), expect_policy=False,
                            returned_rows=[(Decimal("1000"), 42, day)])


# ================================================================ nothing unsafe reaches the cursor
FORBIDDEN = [
    "DELETE FROM wh_a.events_a WHERE 1 = 1",
    "UPDATE wh_a.events_a SET qty_a = 0",
    "INSERT INTO wh_a.events_a (event_id) VALUES (1)",
    "DROP TABLE wh_a.events_a",
    "CREATE TABLE wh_a.t2 (a int)",
    "TRUNCATE TABLE wh_a.events_a",
    "EXEC sp_who",
    "SELECT * INTO wh_a.t2 FROM wh_a.events_a",
    "SELECT 1 AS c; DELETE FROM wh_a.events_a",
    "SELECT xp_cmdshell('dir') AS c",
    "SELECT * FROM OPENROWSET('x', 'y', 'z') AS r",
    "SELECT 1 AS c -- comment",
]


@pytest.mark.parametrize("sql", FORBIDDEN)
def test_a_dml_ddl_or_forbidden_function_never_reaches_the_cursor(alpha, fake, sql):
    c = alpha.gw_ctx()
    with pytest.raises(GatewayRefusal):
        RUN(alpha.eng._gateway.run(sql, [], c))
    assert fake.executed == [] and fake.conns == []        # no statement; not even a connection
    assert alpha.runner.statements == 0
    assert turn_count(alpha, c.turn_id) == 0 and audit_rows(alpha, c.turn_id) == []
    assert len(refusal_codes(alpha, c.turn_id)) == 1       # the refusal is audited


@contextmanager
def limits_set(**kw):
    missing = object()
    old = {k: LIMITS.__dict__.get(k, missing) for k in kw}
    for k, v in kw.items():
        object.__setattr__(LIMITS, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is missing:
                LIMITS.__dict__.pop(k, None)
            else:
                object.__setattr__(LIMITS, k, v)


def test_a_statement_over_the_turn_cap_never_reaches_the_cursor(alpha, fake):
    usr = user(alpha.tenant, "role_all")
    cq = alpha.eng.compile(IRv1(view="view_a", measures=[MEASURE_A], time=ALL), usr, alpha.gw_ctx())
    c = alpha.gw_ctx()
    fake.columns, fake.rows = ["c0"], [(Decimal("1"),)]
    with limits_set(max_total_warehouse_statements_per_turn=2):
        for _ in range(2):
            RUN(alpha.eng._gateway.run(cq.sql, cq.params, c, use_cache=False))
        assert len(fake.executed) == 2 and turn_count(alpha, c.turn_id) == 2
        with pytest.raises(GatewayRefusal) as exc:
            RUN(alpha.eng._gateway.run(cq.sql, cq.params, c, use_cache=False))
    assert exc.value.code == "statement_cap_exceeded"
    assert len(fake.executed) == 2 and alpha.runner.statements == 2        # the third never reached the cursor
    assert turn_count(alpha, c.turn_id) == 2                               # a refusal takes no slot
    assert len(audit_rows(alpha, c.turn_id)) == 2
    assert refusal_codes(alpha, c.turn_id) == ["statement_cap_exceeded"]
