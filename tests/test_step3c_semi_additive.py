"""Step 3c: semi-additive `latest_snapshot` (spec 4.4, owner decision 19 Dec 2026: built in v1). Synthetic fixture beta only
(Postgres). measure_h (snap_b.balance_b) IS `latest_snapshot` in beta, so the fixture model is used as is.

Definition encoded here: ONE shared date = the latest snapshot date that exists inside the requested range (after RLS
and filters), and inside each time bucket when a time_grain is asked; the measure = SUM of the values on that date only.
An entity with no row on that date contributes nothing (so its row is ABSENT from a by-entity result). This is what
differs from `last` (per entity, its value at its own last snapshot in the bucket, summed over entities).

API the tests expect (new): `EngineResult.notes: list[str]` (default []). Each used snapshot date is disclosed as a
note that names the measure id and the ISO date, e.g. "snap_b.measure_h: latest snapshot 2024-12-31".

Beta data: snap_b has one row per entity 1..20 on every month-end 2023-04-30 .. 2024-12-31. Tests that need entities
without a row on the latest date insert rows with the admin DSN and delete them in `finally`."""
from __future__ import annotations

import asyncio
import datetime as dt
from contextlib import contextmanager
from decimal import Decimal

import psycopg
import pytest

from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.engine.cube.engine import EngineRefusal
from phase_b.engine.cube.process import CubeProcess
from tests.step3b_common import admin_dsn_of, ctx, doc, engine_for, new_tenant, ref, user

RUN = asyncio.run
MH, EK_D = "snap_b.measure_h", "snap_b.entity_key"
Y2024 = TimeRange(kind="absolute", start=dt.date(2024, 1, 1), end=dt.date(2025, 1, 1))
INSERT = "INSERT INTO wh_b.snap_b (entity_key, snap_date, balance_b) VALUES (%s, %s, %s)"


@pytest.fixture(scope="module")
def proc(fixture_beta):
    p = CubeProcess(fixture_beta, statement_log=True).start()
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture(scope="module")
def beta(proc, pb_db, fixture_beta):
    eng, runner = engine_for(proc, fixture_beta, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, doc("beta"))
    try:
        yield eng, tenant
    finally:
        runner.close()


@contextmanager
def extra_rows(fixture_beta, rows):
    """Insert rows with the admin DSN of the throw-away DB; always delete exactly those rows afterwards."""
    with psycopg.connect(admin_dsn_of(fixture_beta), autocommit=True) as conn:
        conn.cursor().executemany(INSERT, rows)
    try:
        yield
    finally:
        with psycopg.connect(admin_dsn_of(fixture_beta), autocommit=True) as conn:
            for e, d, v in rows:
                conn.execute("DELETE FROM wh_b.snap_b WHERE entity_key = %s AND snap_date = %s AND balance_b = %s", (e, d, v))


def run(beta, ir, role="role_b2"):
    eng, tenant = beta
    res = RUN(eng.run(ir, user(tenant, role), ctx(tenant, freshness=new_tenant())))
    assert res.status == "ok", (res.status, res.error_code)
    return res


def day(x):
    return x.date() if isinstance(x, dt.datetime) else x


def _dec(x):
    return Decimal(str(x))


# ---------------------------------------------------------------- 1
def test_no_grain_is_the_sum_on_the_latest_date_inside_the_range(beta, fixture_beta):
    """Spec 4.4: latest_snapshot, no time grain, absolute range 2024 = SUM(balance_b) on MAX(snap_date) in the range
    (2024-12-31), not the sum over all snapshots of the range."""
    res = run(beta, IRv1(view="view_d", measures=[MH], time=Y2024))
    expected = ref(fixture_beta, "SELECT SUM(balance_b) FROM wh_b.snap_b WHERE snap_date = (SELECT MAX(snap_date) FROM "
                   "wh_b.snap_b WHERE snap_date >= '2024-01-01' AND snap_date < '2025-01-01')")[0][0]
    plain = ref(fixture_beta, "SELECT SUM(balance_b) FROM wh_b.snap_b WHERE snap_date >= '2024-01-01' AND snap_date < '2025-01-01'")[0][0]
    assert expected != plain                       # the fixture tells latest_snapshot from a plain SUM
    assert len(res.rows) == 1
    assert _dec(res.rows[0][-1]) == _dec(expected)
    assert _dec(res.rows[0][-1]) != _dec(plain)


# ---------------------------------------------------------------- 2
def test_by_entity_only_entities_with_a_row_on_the_latest_date_appear_and_it_differs_from_last(beta, fixture_beta):
    """Spec 4.4: grouped by snap_b.entity_key, every entity's value is its value on the ONE global latest date. Entities
    1..5 get a row on 2025-01-15 (a later date inside the range); entities 6..20 have none there, so their rows are
    ABSENT from the result (not zero, not None). The total differs from the `last` reading (which keeps 6..20)."""
    rows = [(e, dt.date(2025, 1, 15), Decimal("7.77")) for e in range(1, 6)]
    rng = TimeRange(kind="absolute", start=dt.date(2024, 1, 1), end=dt.date(2025, 2, 1))
    with extra_rows(fixture_beta, rows):
        res = run(beta, IRv1(view="view_d", measures=[MH], dimensions=[EK_D], time=rng))
        got = {r[0]: _dec(r[-1]) for r in res.rows}
        expected = {e: _dec(v) for e, v in ref(fixture_beta, "SELECT entity_key, SUM(balance_b) FROM wh_b.snap_b WHERE "
                    "snap_date = (SELECT MAX(snap_date) FROM wh_b.snap_b WHERE snap_date >= '2024-01-01' AND snap_date < "
                    "'2025-02-01') GROUP BY 1")}
        assert set(expected) == {1, 2, 3, 4, 5}                              # the reference itself drops 6..20
        assert got == expected
        assert not any(e in got for e in range(6, 21))
        last_total = ref(fixture_beta, "SELECT SUM(s.balance_b) FROM wh_b.snap_b s WHERE s.snap_date >= '2024-01-01' AND "
                         "s.snap_date < '2025-02-01' AND s.snap_date = (SELECT MAX(x.snap_date) FROM wh_b.snap_b x WHERE "
                         "x.entity_key = s.entity_key AND x.snap_date >= '2024-01-01' AND x.snap_date < '2025-02-01')")[0][0]
        assert sum(got.values()) == Decimal("38.85") != _dec(last_total)
        assert any("2025-01-15" in n and MH in n for n in res.notes)         # the used date is disclosed


# ---------------------------------------------------------------- 3
def test_by_month_the_latest_date_is_taken_inside_each_month_and_it_differs_from_last(beta, fixture_beta):
    """Spec 4.4 with a time grain: per month, the latest date in that month across all entities, SUM on that date.
    New entities 21..23 have only a mid-month row (2024-03-15), so for March `last` counts them (their own last date) and
    latest_snapshot does not (the March latest date is 2024-03-31)."""
    rows = [(e, dt.date(2024, 3, 15), Decimal("1000.00")) for e in (21, 22, 23)]
    with extra_rows(fixture_beta, rows):
        res = run(beta, IRv1(view="view_d", measures=[MH], time_grain="month", time=Y2024))
        got = {day(r[0]): _dec(r[1]) for r in res.rows}
        expected = {day(d): _dec(v) for d, v in ref(fixture_beta,
                    "SELECT date_trunc('month', s.snap_date)::date, SUM(s.balance_b) FROM wh_b.snap_b s WHERE s.snap_date = "
                    "(SELECT MAX(x.snap_date) FROM wh_b.snap_b x WHERE date_trunc('month', x.snap_date) = "
                    "date_trunc('month', s.snap_date) AND x.snap_date >= '2024-01-01' AND x.snap_date < '2025-01-01') "
                    "AND s.snap_date >= '2024-01-01' AND s.snap_date < '2025-01-01' GROUP BY 1")}
        last_ref = {day(d): _dec(v) for d, v in ref(fixture_beta,
                    "SELECT date_trunc('month', s.snap_date)::date, SUM(s.balance_b) FROM wh_b.snap_b s WHERE s.snap_date = "
                    "(SELECT MAX(x.snap_date) FROM wh_b.snap_b x WHERE x.entity_key = s.entity_key AND "
                    "date_trunc('month', x.snap_date) = date_trunc('month', s.snap_date)) AND s.snap_date >= '2024-01-01' "
                    "AND s.snap_date < '2025-01-01' GROUP BY 1")}
        march = dt.date(2024, 3, 1)
        assert expected[march] != last_ref[march]                            # the data tells the two rules apart
        assert got == expected
        assert got[march] != last_ref[march]
        assert len(got) == 12


# ---------------------------------------------------------------- 4
def test_the_latest_date_is_inside_the_requested_range_not_the_table_max(beta, fixture_beta):
    """Spec 4.4: the range ends before the table max (2024-12-31); the date used is the latest snapshot inside the range
    (2024-08-31), and the disclosure names that date."""
    rng = TimeRange(kind="absolute", start=dt.date(2024, 1, 1), end=dt.date(2024, 9, 1))
    res = run(beta, IRv1(view="view_d", measures=[MH], time=rng))
    expected = ref(fixture_beta, "SELECT SUM(balance_b) FROM wh_b.snap_b WHERE snap_date = '2024-08-31'")[0][0]
    at_table_max = ref(fixture_beta, "SELECT SUM(balance_b) FROM wh_b.snap_b WHERE snap_date = '2024-12-31'")[0][0]
    assert expected != at_table_max
    assert _dec(res.rows[0][-1]) == _dec(expected)
    assert any("2024-08-31" in n and MH in n for n in res.notes)
    assert not any("2024-12-31" in n for n in res.notes)


# ---------------------------------------------------------------- 5
def test_the_result_discloses_the_snapshot_date_in_notes(beta):
    """Spec 4.4 disclosure: EngineResult.notes (list[str], default []) carries 'snap_b.measure_h: latest snapshot
    2024-12-31'. A query without a semi-additive measure has empty notes."""
    res = run(beta, IRv1(view="view_d", measures=[MH], time=Y2024))
    assert isinstance(res.notes, list)
    assert any(MH in n and "2024-12-31" in n for n in res.notes), res.notes
    other = run(beta, IRv1(view="view_b", measures=["flows_b.measure_d"], time=TimeRange(kind="all_time")))
    assert other.notes == []


# ---------------------------------------------------------------- 6
def test_policy_free_view_compiles_and_a_role_not_allowed_on_the_view_is_refused(beta):
    """SEC-3 / policy: view_d has no row rule in beta, so it compiles for role_b2 (the SEC-3 check inside compile passes
    on the latest_snapshot SQL, which still reads wh_b.snap_b); role_b is not allowed on view_d and is refused with
    policy_denied, never with a translation error."""
    eng, tenant = beta
    ir = IRv1(view="view_d", measures=[MH], time=Y2024)
    cq = eng.compile(ir, user(tenant, "role_b2"), ctx(tenant))
    assert "snap_b" in cq.cube_sql
    with pytest.raises(EngineRefusal) as exc:
        eng.compile(ir, user(tenant, "role_b"), ctx(tenant))
    assert exc.value.status == "policy_denied"


# ================================================================ final-review fixes (Step 3c)
import re  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from phase_b.config import LIMITS  # noqa: E402
from phase_b.engine import semi_additive  # noqa: E402
from phase_b.engine.semi_additive import Plan, SemiRefusal  # noqa: E402
from phase_b.gateway import guard  # noqa: E402

DAY, VAL, ENT = "view_d.snap_b__snap_date.day", "view_d.snap_b__measure_h", "view_d.snap_b__entity_key"


def _plan(rule="latest_snapshot", grain="month", limit=None, order_by=(), dims=()):
    return Plan(rule, (MH,), (VAL,), "view_d.snap_b__snap_date", grain, (), (), tuple(dims), tuple(order_by), limit, "mon")


def _compiled(dialect, ent_alias="ek_x"):
    """A stand-in for Cube's compiled query (text + alias map only); build() reads nothing else."""
    if dialect == "tsql":
        text = (f"SELECT [t].[snap_date] AS [v_day], SUM([t].[bal]) AS [bal_m], [t].[ek] AS [{ent_alias.replace(']', ']]')}] "
                f"FROM [wh_b].[snap_b] AS [t] GROUP BY [t].[snap_date], [t].[ek]")
    else:
        text = (f'SELECT "t"."snap_date" AS "v_day", SUM("t"."bal") AS "bal_m", "t"."ek" AS "{ent_alias}" '
                f'FROM wh_b.snap_b AS "t" GROUP BY 1, 3')
    return SimpleNamespace(sql=text, alias_to_member={"v_day": DAY, "bal_m": VAL, ent_alias: ENT})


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


# ---------------------------------------------------------------- S4
@pytest.mark.parametrize("grain, dims, order_by", [("month", (), ()), (None, ("snap_b.entity_key",), ((ENT, "desc"),)),
                                                    ("month", ("snap_b.entity_key",), ())])
def test_review_s4_t_sql_with_an_ir_limit_passes_the_guard_and_keeps_top_n(grain, dims, order_by):
    """Review S4: the T-SQL text of a semi-additive query with IR limit 5 passes guard.check and guard.add_row_limit
    (today limit_not_applicable: the WITH text cannot take the gateway TOP) and still holds TOP (5) of the IR."""
    sql, _, _ = semi_additive.build(_compiled("tsql"), "tsql", _plan(grain=grain, limit=5, dims=dims, order_by=order_by))
    guard.check(sql, "tsql")
    limited = guard.add_row_limit(sql, "tsql", 1000)
    assert "TOP (5)" in sql and "TOP (5)" in limited
    top_before_outer = re.search(r"WITH .*TOP \(5\)", sql, re.S)
    assert top_before_outer, "the IR limit belongs inside a CTE, the outer SELECT stays plain"


def test_review_s4_postgres_with_an_ir_limit_still_passes_the_guard():
    """Review S4 control (already green: Postgres keeps LIMIT n on the outer select and the guard accepts it)."""
    sql, _, _ = semi_additive.build(_compiled("postgres"), "postgres", _plan(limit=5))
    guard.check(sql, "postgres")
    assert "LIMIT 5" in guard.add_row_limit(sql, "postgres", 1000)


# ---------------------------------------------------------------- S5
def test_review_s5_the_inner_cap_is_a_limit_in_config():
    """Review S5: LIMITS.semi_additive_inner_cap exists (provisional 50000) and is at least Cube's own 10000 default cap."""
    assert LIMITS.semi_additive_inner_cap == 50_000


def test_review_s5_a_small_configured_cap_makes_the_engine_refuse_with_inner_truncated(beta):
    """Review S5: the cap is read from LIMITS at query time: with cap 5, a latest_snapshot by-entity query over all time
    (hundreds of inner rows) is refused semi_additive_inner_truncated (today the constant 50000 is used: ok)."""
    eng, tenant = beta
    ir = IRv1(view="view_d", measures=[MH], dimensions=[EK_D], time=TimeRange(kind="all_time"))
    with limits_set(semi_additive_inner_cap=5):
        res = RUN(eng.run(ir, user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant())))
    assert (res.status, res.error_code) == ("error", "semi_additive_inner_truncated")
    assert res.rows == []


# ---------------------------------------------------------------- S6
def test_review_s6_t_sql_identifiers_escape_a_closing_bracket():
    """Review S6: an output alias with ']' is quoted [d]]x] in T-SQL (same rule as crossview._quote), never [d]x]."""
    sql, _, _ = semi_additive.build(_compiled("tsql", ent_alias="d]x"), "tsql", _plan(limit=None))
    assert "[d]]x]" in sql and "[d]x]" not in sql.replace("[d]]x]", "")


def test_review_s6_a_t_sql_cube_body_that_starts_with_with_is_refused():
    """Review S6: a Cube T-SQL body with its own WITH cannot be nested as a CTE: build refuses (ValueError or
    SemiRefusal, which the engine maps to an error code), it does not emit invalid T-SQL."""
    c = _compiled("tsql")
    c = SimpleNamespace(sql="WITH x AS (SELECT 1 AS a) " + c.sql, alias_to_member=c.alias_to_member)
    with pytest.raises((ValueError, SemiRefusal)):
        semi_additive.build(c, "tsql", _plan())


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_review_s6_a_limit_with_dimensions_and_no_order_by_orders_by_the_measure_desc(dialect):
    """Review S6: IR limit 5, a dimension, no order_by, no grain: the Top N is taken ORDER BY the measure DESC (Cube's
    default), never an arbitrary 5 rows."""
    sql, _, _ = semi_additive.build(_compiled(dialect), dialect, _plan(grain=None, limit=5, dims=("snap_b.entity_key",)))
    assert re.search(r'ORDER BY\s+[\["]bal_m[\]"]\s+DESC', sql), sql
    assert ("DESC NULLS LAST" in sql) is (dialect == "postgres")        # a blank never takes a place of the Top N


# ================================================================ re-review (Step 3c)
@pytest.mark.parametrize("prefix", ["/* x */ WITH c AS (SELECT 1 AS a) ", "\n;WITH c AS (SELECT 1 AS a) "])
def test_rereview_r5_a_t_sql_cube_body_with_a_leading_comment_or_semicolon_before_with_is_refused(prefix):
    """Re-review R5: the WITH check must see through a leading comment and a leading ';': build refuses (SemiRefusal or
    ValueError), a sqlglot ParseError must not escape."""
    c = _compiled("tsql")
    c = SimpleNamespace(sql=prefix + c.sql, alias_to_member=c.alias_to_member)
    with pytest.raises((ValueError, SemiRefusal)):
        semi_additive.build(c, "tsql", _plan())
