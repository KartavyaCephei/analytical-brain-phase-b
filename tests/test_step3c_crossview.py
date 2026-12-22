"""Step 3c: cross-view and segment compare end to end (spec 7A, 14.3 #1-#4, #8-#11, §16 amendment 7 Form C, SEC-3 on the
stitched SQL, SEC-14). Synthetic fixture beta only. Postgres runs the data; T-SQL is text only (a mssql Cube process
compiles without a warehouse, sqlglot parses read="tsql").

Conventions the tests assume of the implementation (each one is listed in the report as a doubt):
- `CrossViewResult.rows` of an aligned compare (case 2) = key columns, then each side's measures in side order, then the
  integer presence flags in_a, in_b, ... (Form C order); derived op columns (if any) come AFTER the flags, then a rank
  column last. Tests that use ops slice or index accordingly.
- `derived_metrics` / `derived_labels` are keyed by the op name ("diff", "pct_diff", ...); `side_totals[i]` is a dict
  keyed by measure member id with one entry per measure; baseline b = side `baseline_side_index` (default 1), a = side 0.
- For a same-view compare, `sides` = one IR per side (filters / period of that side in the IR) and the IR also carries
  the `compare` (and `rank`) object.
- Case 3 (unaligned): run_crossview returns the engine totals and the derived values; each side's breakdown is a
  separate normal engine run by the caller (no extra result field exists in CrossViewResult)."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
from decimal import Decimal

import psycopg
import pytest
import sqlglot
from sqlglot import exp

from phase_b.contracts.ir import Compare, Filter, IRv1, Rank, TimeRange
from phase_b.contracts.plan import CrossFactCombine
from phase_b.engine import rls
from phase_b.engine.cube import translate
from phase_b.engine.cube.bind import gateway_form
from phase_b.engine.cube.client import CubeClient
from phase_b.engine.cube.engine import _columns
from phase_b.engine.cube.process import CubeProcess
from phase_b.engine.crossview import CrossViewRefusal, SideSql, form_c, python_merge, run_crossview
from phase_b.engine.sql_checks import SqlCheckRefusal, check_policy_sql
from phase_b.gateway import guard
from tests.fixtures import helpers as h
from tests.step3b_common import admin_dsn_of, ctx, doc, engine_for, new_tenant, ref, sort_rows, tables, user

RUN = asyncio.run
MD, MG, MF, MH = "flows_b.measure_d", "ledger_b.measure_g", "flow_lines_b.measure_f", "snap_b.measure_h"
EK_B, EK_C, EK_D = "flows_b.entity_key", "ledger_b.entity_key", "snap_b.entity_key"
ALL = TimeRange(kind="all_time")
CH_NOT_NULL = Filter(member="flows_b.channel_b", op="is_not_null")     # = view_b's overridable default filter, explicit
FLOWS = "FROM wh_b.flows_b WHERE channel_b IS NOT NULL"
SHARED = ["dim_shared"]


# ================================================================ fixtures
@pytest.fixture(scope="module")
def proc(fixture_beta):
    p = CubeProcess(fixture_beta, statement_log=True).start()
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture(scope="module")
def mssql_proc():
    p = CubeProcess(engine="mssql").start()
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


@pytest.fixture
def gw_spy(beta, monkeypatch):
    """The SQL text of every statement that reaches the gateway during the test."""
    eng, _ = beta
    calls: list[str] = []
    real = eng._gateway.run

    async def spy(sql, params, c, **kw):
        calls.append(sql)
        return await real(sql, params, c, **kw)

    monkeypatch.setattr(eng._gateway, "run", spy)
    return calls


# ================================================================ helpers
def ir_b(measure=MD, dims=(), filters=(), **kw) -> IRv1:
    return IRv1(**{"view": "view_b", "measures": [measure], "dimensions": list(dims), "time": ALL,
                   "filters": [CH_NOT_NULL, *filters], **kw})


def ir_c(measure=MG, dims=(), filters=(), **kw) -> IRv1:
    return IRv1(**{"view": "view_c", "measures": [measure], "dimensions": list(dims), "time": ALL,
                   "filters": list(filters), **kw})


def ir_d(measure=MH, dims=(), filters=(), **kw) -> IRv1:
    return IRv1(**{"view": "view_d", "measures": [measure], "dimensions": list(dims), "time": ALL,
                   "filters": list(filters), **kw})


def combine(n=2, ops=(), shared=(), **kw) -> CrossFactCombine:
    return CrossFactCombine(side_indices=list(range(n)), ops=list(ops), shared_dimensions=list(shared), **kw)


def cv(pack, sides, comb, role="role_b2", **kw):
    eng, tenant = pack
    return RUN(run_crossview(eng, sides, comb, user(tenant, role), ctx(tenant, freshness=new_tenant()), **kw))


def clone_pack(pack, mutate):
    """Register a mutated clone of the beta model under a new tenant on the same engine."""
    eng, _ = pack
    d = doc("beta")
    mutate(d)
    tenant = new_tenant()
    eng.register(tenant, 1, d)
    return eng, tenant, d


def add_metric(d, ds, view, name, sql, datatype="Decimal", **ext) -> str:
    h.dataset(d, ds)["metrics"].append({"name": name, "expression": {"sql": sql}, "datatype": datatype,
                                        "nonportable_extensions": [{"vendor_name": h.VENDOR, "data": dict(ext)}]})
    next(v for v in h.views(d) if v["name"] == view)["measures"].append(f"{ds}.{name}")
    return f"{ds}.{name}"


def last_rule(d):
    """measure_h is `latest_snapshot` in the fixture (owner question): use `last` (value at the last snapshot)."""
    h.ext_data(h.metric(d, "snap_b", "measure_h"))["semi_additive_rule"] = "last"


def additive_h(d):
    ext = h.ext_data(h.metric(d, "snap_b", "measure_h"))
    ext["additivity"] = "additive"
    ext.pop("semi_additive_rule", None)


def close(got, expected):
    """Equal rows up to order; numbers compare with a tiny tolerance (SQL numeric vs float), None only equals None."""
    g, e = sort_rows(got), sort_rows(expected)
    assert len(g) == len(e), (len(g), len(e))
    for gr, er in zip(g, e):
        assert len(gr) == len(er), (gr, er)
        for x, y in zip(gr, er):
            if x is None or y is None:
                assert x is None and y is None, (gr, er)
            elif isinstance(x, (int, float, Decimal)) and not isinstance(x, bool):
                assert float(x) == pytest.approx(float(y), rel=1e-9, abs=1e-9), (gr, er)
            else:
                assert x == y, (gr, er)


def full_ref(dsn, sides, nkeys, policy="keep_null"):
    """Hand-written NULL-flag reference, independent of Form C. `sides` = [(sql returning keys then measures, n_measures)].
    Distinct keys by UNION (NULLs equal), each side LEFT JOINed with IS NOT DISTINCT FROM, presence flag p = 1."""
    kc = [f"k{j}" for j in range(nkeys)]
    ctes, meas, flags, joins = [], [], [], []
    for i, (sql, nm) in enumerate(sides):
        cols = kc + [f"m{i}_{j}" for j in range(nm)] + [f"p{i}"]
        ctes.append(f"s{i}({', '.join(cols)}) AS (SELECT q.*, 1 FROM ({sql}) AS q)")
        for j in range(nm):
            m = f"s{i}.m{i}_{j}"
            meas.append(f"CASE WHEN s{i}.p{i} IS NULL THEN 0 ELSE {m} END" if policy == "zero_fill" else m)
        flags.append(f"COALESCE(s{i}.p{i}, 0)")
        on = " AND ".join(f"ks.{k} IS NOT DISTINCT FROM s{i}.{k}" for k in kc)
        joins.append(f"LEFT JOIN s{i} ON {on}")
    keys = " UNION ".join(f"SELECT {', '.join(kc)} FROM s{i}" for i in range(len(sides)))
    sql = (f"WITH {', '.join(ctes)}, ks AS ({keys}) SELECT {', '.join('ks.' + k for k in kc)}, "
           f"{', '.join([*meas, *flags])} FROM ks {' '.join(joins)}")
    return ref(dsn, sql)


def lit(rows, cols, types) -> str:
    """A literal-data side: SELECT cols FROM (VALUES ...) with every value CAST (so a NULL column is typed)."""
    def v(x, t):
        return f"CAST({'NULL' if x is None else (repr(x))} AS {t})"
    body = ", ".join("(" + ", ".join(v(x, t) for x, t in zip(r, types)) + ")" for r in rows)
    return f"SELECT {', '.join(cols)} FROM (VALUES {body}) AS t({', '.join(cols)})"


def run_stitched(dsn, sql, params):
    gsql, gparams = gateway_form(sql, params, "postgres")
    return ref(dsn, gsql, gparams)


def blank(sql: str, dialect: str) -> str:
    return re.sub(r"\$\d+", "NULL", sql) if dialect == "postgres" else re.sub(r"@_\d+", "NULL", sql)


def squash(sql: str) -> str:
    return re.sub(r"\s+", "", sql.upper())


def total(dsn, sql):
    return ref(dsn, sql)[0][0]


# ================================================================ Form C on literal data (amendment 7), Postgres
A1 = [(1, 10), (2, 20), (3, 30), (None, 5)]
B1 = [(2, 200), (3, 300), (4, 400), (None, 50)]


def _side1(rows, mname):
    return SideSql(lit(rows, ["k", mname], ["int", "numeric"]), [], ["k"], [mname], ["numeric"])


@pytest.mark.parametrize("policy", ["keep_null", "zero_fill"])
def test_form_c_single_key_equals_the_null_flag_full_join(fixture_beta, policy):
    """Amendment 7: single key (with a NULL key on both sides) = NULL-flag FULL JOIN reference, both policies."""
    a, b = _side1(A1, "ma"), _side1(B1, "mb")
    sql, params = form_c([a, b], "postgres", missing_key_policy=policy)
    got = run_stitched(fixture_beta, sql, params)
    close(got, full_ref(fixture_beta, [(a.sql, 1), (b.sql, 1)], 1, policy))
    by = {r[0]: r for r in got}
    assert by[1][1:] == ((10, None, 1, 0) if policy == "keep_null" else (10, 0, 1, 0))
    assert by[4][1] == (None if policy == "keep_null" else 0) and by[4][2] == 400 and by[4][3:] == (0, 1)
    assert by[None][3:] == (1, 1) and by[None][1] == 5 and by[None][2] == 50     # NULL key of a matches NULL key of b


def test_form_c_two_column_key_with_partial_nulls_equals_the_reference(fixture_beta):
    """Amendment 7: a 2-column key with partial NULLs: (1,NULL) of a matches (1,NULL) of b, (NULL,'y') matches
    (NULL,'y'), (NULL,NULL) matches (NULL,NULL); (1,'x') is NOT (1,NULL)."""
    ra = [(1, "x", 10), (1, None, 11), (None, "y", 12), (None, None, 13), (2, "z", 14)]
    rb = [(1, None, 21), (None, "y", 22), (None, None, 23), (3, "w", 24), (1, "x", 25)]
    types = ["int", "text", "numeric"]
    a = SideSql(lit(ra, ["k1", "k2", "ma"], types), [], ["k1", "k2"], ["ma"], ["numeric"])
    b = SideSql(lit(rb, ["k1", "k2", "mb"], types), [], ["k1", "k2"], ["mb"], ["numeric"])
    sql, params = form_c([a, b], "postgres")
    got = run_stitched(fixture_beta, sql, params)
    close(got, full_ref(fixture_beta, [(a.sql, 1), (b.sql, 1)], 2))
    by = {(r[0], r[1]): r[2:] for r in got}
    assert by[(1, None)] == (11, 21, 1, 1) and by[(None, "y")] == (12, 22, 1, 1) and by[(None, None)] == (13, 23, 1, 1)
    assert by[(1, "x")] == (10, 25, 1, 1) and by[(2, "z")] == (14, None, 1, 0) and by[(3, "w")] == (None, 24, 0, 1)
    assert len(got) == 6


def test_form_c_a_missing_key_is_null_not_zero_and_flagged(fixture_beta):
    """Amendment 7 / 14.3 #2: a key missing on one side: measure None and in_x 0 under keep_null; 0 and in_x 0 under zero_fill."""
    a, b = _side1([(1, 10), (2, 20)], "ma"), _side1([(2, 200), (3, 300)], "mb")
    keep = {r[0]: r for r in run_stitched(fixture_beta, *form_c([a, b], "postgres"))}
    zero = {r[0]: r for r in run_stitched(fixture_beta, *form_c([a, b], "postgres", missing_key_policy="zero_fill"))}
    assert keep[1][1:] == (10, None, 1, 0) and keep[3][1:] == (None, 300, 0, 1)
    assert zero[1][1:] == (10, 0, 1, 0) and zero[3][1:] == (0, 300, 0, 1)
    assert keep[2][1:] == (20, 200, 1, 1) == zero[2][1:]


def test_form_c_a_present_key_with_a_null_measure_is_told_apart_from_a_missing_key(fixture_beta):
    """Amendment 7: key 2 is present on b with a NULL measure (in_b = 1), key 1 is missing on b (in_b = 0); both
    show measure None under keep_null; only the flag tells them apart."""
    a = _side1([(1, 10), (2, 20)], "ma")
    b = _side1([(2, None), (3, 300)], "mb")
    got = {r[0]: r for r in run_stitched(fixture_beta, *form_c([a, b], "postgres"))}
    assert got[1][1:] == (10, None, 1, 0) and got[2][1:] == (20, None, 1, 1)
    close(list(got.values()), full_ref(fixture_beta, [(a.sql, 1), (b.sql, 1)], 1))


def test_form_c_a_measure_that_is_null_in_every_branch_still_sums_and_maxes(fixture_beta):
    """Amendment 7 (CAST(NULL AS <type>)): side b's measure is NULL in every branch; SUM / MAX over it must not fail
    with a type error (an untyped all-NULL column resolves to text on Postgres 16)."""
    a = _side1([(1, 10), (2, 20)], "ma")
    b = SideSql(lit([(2, None), (3, None)], ["k", "mb"], ["int", "numeric"]), [], ["k"], ["mb"], ["numeric"])
    sql, params = form_c([a, b], "postgres")
    gsql, gparams = gateway_form(sql, params, "postgres")
    rows = ref(fixture_beta, f"WITH s(k, ma, mb, ina, inb) AS ({gsql}) SELECT SUM(mb), MAX(mb), SUM(ma) FROM s", gparams)
    assert rows == [(None, None, 30)]
    close(run_stitched(fixture_beta, sql, params), full_ref(fixture_beta, [(a.sql, 1), (b.sql, 1)], 1))


def test_form_c_two_measures_per_side_and_three_sides_equal_the_reference(fixture_beta):
    """Amendment 7 / 14.3 #10: the column order is keys, side a measures, side b measures, side c, then in_a, in_b, in_c."""
    a = SideSql(lit([(1, 1, 2), (2, 3, 4)], ["k", "m1", "m2"], ["int", "numeric", "bigint"]), [], ["k"], ["m1", "m2"],
                ["numeric", "bigint"])
    b = _side1([(2, 7), (3, 8)], "mb")
    c = _side1([(1, 9), (None, 5)], "mc")
    got = run_stitched(fixture_beta, *form_c([a, b, c], "postgres"))
    close(got, full_ref(fixture_beta, [(a.sql, 2), (b.sql, 1), (c.sql, 1)], 1))
    assert len(got[0]) == 1 + 2 + 1 + 1 + 3


# ---------------------------------------------------------------- Form C text, both dialects
_TEXT = {"postgres": ("SELECT k, m FROM (VALUES (1, 10), (2, 20)) AS t(k, m)", "numeric", "$"),
         "tsql": ("SELECT k, m FROM (VALUES (1, 10), (2, 20)) AS t(k, m)", "DECIMAL(18,2)", "@_")}


def _text_sides(dialect, n=2):
    base, typ, _ = _TEXT[dialect]
    return [SideSql(base, [], ["k"], [f"m{i}"], [typ]) for i in range(n)]


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_form_c_text_has_the_cte_shape_typed_nulls_no_top_level_set_op_and_the_guard_limit(dialect):
    """Amendment 7 + SEC-1: CTEs a, b, u, stitched; CAST(NULL AS <type>); GROUP BY + MAX; the outer SELECT has no
    top-level set operation; the guard accepts the statement and puts its limit on the outermost SELECT only."""
    sql, params = form_c(_text_sides(dialect), dialect)
    tree = sqlglot.parse_one(blank(sql, dialect), read=dialect)
    assert {c.alias for c in tree.find_all(exp.CTE)} >= {"a", "b", "u", "stitched"}
    assert isinstance(tree, exp.Select) and not isinstance(tree, exp.SetOperation)
    assert tree.find(exp.Union) is not None                                   # the UNION ALL lives inside CTE u
    s = squash(sql)
    assert "CAST(NULLAS" + squash(_TEXT[dialect][1]) + ")" in s and "GROUPBY" in s and "MAX(" in s and params == []
    gsql, gparams = gateway_form(sql, params, dialect)
    guard.check(gsql, dialect)
    limited = guard.add_row_limit(gsql, dialect, 50)
    out = sqlglot.parse_one(limited.replace("%s", "NULL").replace("?", "NULL"), read=dialect)
    assert out.args.get("limit") is not None
    assert all(not c.this.args.get("limit") for c in out.find_all(exp.CTE))   # the limit is not inside any CTE


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_form_c_renumbers_the_later_sides_placeholders_and_concatenates_the_params(dialect):
    """Amendment 7: side b reuses $1/$2 (@_1/@_2) in its own text, out of order; side c uses 1. After the stitch the
    numbers are global: a keeps 1, b becomes 3 then 2 (shift 1), c becomes 4 (shift 3); params = a + b + c."""
    ph = _TEXT[dialect][2]
    typ = _TEXT[dialect][1]
    base = "SELECT k, m FROM (VALUES (1, 10), (2, 20)) AS t(k, m)"
    a = SideSql(f"{base} WHERE m > {ph}1", [1], ["k"], ["m"], [typ])
    b = SideSql(f"{base} WHERE m < {ph}2 AND m > {ph}1", [5, 100], ["k"], ["m"], [typ])
    c = SideSql(f"{base} WHERE m > {ph}1", [7], ["k"], ["m"], [typ])
    sql, params = form_c([a, b, c], dialect)
    assert params == [1, 5, 100, 7]
    pat = r"\$(\d+)" if dialect == "postgres" else r"@_(\d+)"
    assert re.findall(pat, sql) == ["1", "3", "2", "4"]


def test_form_c_with_parameters_runs_on_postgres_and_equals_the_reference(fixture_beta):
    """Amendment 7: the renumbered parameters bind to the right values (side b: m > 5 AND m < 100)."""
    base = "SELECT k, m FROM (VALUES (1, 3), (2, 20), (3, 50), (4, 400)) AS t(k, m)"
    a = SideSql(f"{base} WHERE m > $1", [10], ["k"], ["m"], ["numeric"])      # the side's own output names
    b = SideSql(f"{base} WHERE m < $2 AND m > $1", [5, 100], ["k"], ["m"], ["numeric"])
    got = run_stitched(fixture_beta, *form_c([a, b], "postgres"))
    close(got, full_ref(fixture_beta, [(f"{base} WHERE m > 10", 1), (f"{base} WHERE m < 100 AND m > 5", 1)], 1))


# ================================================================ 14.3 #1 scalar
def test_14_3_1_scalar_cross_view_totals_and_derived_values_equal_the_reference(beta, fixture_beta):
    """14.3 #1: view_b measure_d vs view_c measure_g, dims []: both totals and diff, pct_diff, ratio = reference."""
    ta = float(total(fixture_beta, f"SELECT SUM(amount_b) {FLOWS}"))
    tb = float(total(fixture_beta, "SELECT SUM(value_c) FROM wh_b.ledger_b"))
    assert tb > 0
    res = cv(beta, [ir_b(), ir_c()], combine(ops=["diff", "pct_diff", "ratio"]))
    assert (res.status, res.case) == ("ok", 1)
    assert [float(v) for v in res.side_totals[0].values()] == pytest.approx([ta])
    assert [float(v) for v in res.side_totals[1].values()] == pytest.approx([tb])
    assert res.derived_metrics["diff"] == pytest.approx(ta - tb)
    assert res.derived_metrics["pct_diff"] == pytest.approx((ta - tb) / tb)
    assert res.derived_metrics["ratio"] == pytest.approx(ta / tb)


# ================================================================ 14.3 #2 missing key
@pytest.mark.parametrize("policy", ["keep_null", "zero_fill"])
def test_14_3_2_a_key_missing_on_one_side_is_kept_with_a_null_measure_not_dropped_not_zero(beta, fixture_beta, policy):
    """14.3 #2: view_c excludes keys 1..5: they stay with view_c's measure None (keep_null; 0 for zero_fill), flag 0;
    the NULL entity_key of both views is matched and null_handling says so. = reference."""
    excl = Filter(member=EK_C, op="not_in", values=[1, 2, 3, 4, 5])
    sides = [ir_b(dims=[EK_B]), ir_c(dims=[EK_C], filters=[excl])]
    res = cv(beta, sides, combine(shared=SHARED, missing_key_policy=policy))
    assert (res.status, res.case, res.missing_key_policy) == ("ok", 2, policy)
    ref_rows = full_ref(fixture_beta, [(f"SELECT entity_key, SUM(amount_b) {FLOWS} GROUP BY 1", 1),
                                       ("SELECT entity_key, SUM(value_c) FROM wh_b.ledger_b WHERE entity_key IS NULL "
                                        "OR entity_key NOT IN (1,2,3,4,5) GROUP BY 1", 1)], 1, policy)
    close(res.rows, ref_rows)
    by = {r[0]: r for r in res.rows}
    for k in range(1, 6):
        assert by[k][1] is not None and by[k][3:5] == (1, 0)
        assert by[k][2] == (None if policy == "keep_null" else 0)
    assert by[None][3:5] == (1, 1) and by[None][1] is not None and by[None][2] is not None
    assert res.null_handling                                              # HowMade.null_handling: NULL keys matched


# ================================================================ 14.3 #3 one-to-many
def test_14_3_3_a_one_to_many_side_is_aggregated_first_and_not_multiplied(beta, fixture_beta):
    """14.3 #3: view_b measure_f (flow_lines_b, one-to-many) vs view_c measure_g by entity_key = the aggregate-first
    reference (each side on its own); the side total equals the plain line total (no multiplication)."""
    res = cv(beta, [ir_b(MF, dims=[EK_B]), ir_c(dims=[EK_C])], combine(shared=SHARED))
    assert (res.status, res.case) == ("ok", 2)
    a_sql = ("SELECT f.entity_key, SUM(l.line_units) FROM wh_b.flows_b f JOIN wh_b.flow_lines_b l ON l.flow_id = f.flow_id "
             "WHERE f.channel_b IS NOT NULL GROUP BY 1")
    close(res.rows, full_ref(fixture_beta, [(a_sql, 1), ("SELECT entity_key, SUM(value_c) FROM wh_b.ledger_b GROUP BY 1", 1)], 1))
    plain = total(fixture_beta, "SELECT SUM(l.line_units) FROM wh_b.flows_b f JOIN wh_b.flow_lines_b l ON l.flow_id = f.flow_id "
                                "WHERE f.channel_b IS NOT NULL")
    assert sum(r[1] for r in res.rows if r[1] is not None) == plain


# ================================================================ 14.3 #4 unaligned
@pytest.mark.parametrize("truncated", [False, True])
def test_14_3_4_unaligned_sides_give_case_3_with_exact_engine_totals_also_when_a_side_is_truncated(beta, fixture_beta, truncated):
    """14.3 #4: view_b by channel_b vs view_c by zone_b: case 3; side_totals = reference totals (the engine's own
    ungrouped total, also when side 0 is cut to 2 rows); derived values come from the totals."""
    extra = {"limit": 2, "order_by": [(MD, "desc")]} if truncated else {}
    side0 = ir_b(dims=["flows_b.channel_b"], **extra)
    sides = [side0, ir_c(dims=["ledger_b.zone_b"])]
    ta = float(total(fixture_beta, f"SELECT SUM(amount_b) {FLOWS}"))
    tb = float(total(fixture_beta, "SELECT SUM(value_c) FROM wh_b.ledger_b"))
    res = cv(beta, sides, combine(ops=["diff", "ratio"]))
    assert (res.status, res.case, res.error_code) == ("ok", 3, None)
    assert [float(v) for v in res.side_totals[0].values()] == pytest.approx([ta])
    assert [float(v) for v in res.side_totals[1].values()] == pytest.approx([tb])
    assert res.derived_metrics["diff"] == pytest.approx(ta - tb) and res.derived_metrics["ratio"] == pytest.approx(ta / tb)
    eng, tenant = beta
    breakdown = RUN(eng.run(side0, user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant())))
    assert len(breakdown.rows) == (2 if truncated else 4)
    if truncated:
        assert sum(float(r[1]) for r in breakdown.rows) != pytest.approx(ta)     # the rows alone are not the total


def test_14_3_4_a_count_distinct_total_is_the_engine_total_not_the_sum_of_breakdown_rows(beta, fixture_beta):
    """14.3 #4: COUNT(DISTINCT entity_key) (cloned measure): the total is the distinct count; summing the
    per-channel rows (the Python-sum shortcut) gives a different, wrong number."""
    def mutate(d):
        add_metric(d, "flows_b", "view_b", "measure_x", "COUNT(DISTINCT entity_key)", datatype="Integer",
                   additivity="non_additive", unit="unit_b")

    eng, tenant, _ = clone_pack(beta, mutate)
    mx = "flows_b.measure_x"
    distinct = total(fixture_beta, f"SELECT COUNT(DISTINCT entity_key) {FLOWS}")
    rows_sum = total(fixture_beta, f"SELECT SUM(c) FROM (SELECT COUNT(DISTINCT entity_key) c {FLOWS} GROUP BY channel_b) q")
    assert rows_sum != distinct                                              # the fixture can tell the two apart
    side0 = ir_b(mx, dims=["flows_b.channel_b"])
    res = cv((eng, tenant), [side0, ir_c(dims=["ledger_b.zone_b"])], combine(ops=["diff"]))
    assert (res.status, res.case) == ("ok", 3)
    assert [float(v) for v in res.side_totals[0].values()] == [float(distinct)]
    got_rows = RUN(eng.run(side0, user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant()))).rows
    assert sum(r[1] for r in got_rows) == rows_sum != distinct


# ================================================================ 14.3 #8 / SEC-14
def test_14_3_8_a_denied_side_is_refused_loudly_with_no_math_and_no_stitched_statement(beta, gw_spy):
    """14.3 #8 / SEC-14: role_b may read view_b but not view_d: side 1 -> policy_denied, derived_metrics empty, rows
    empty, no Cube request for view_d, no gateway statement that reads snap_b or stitches. Control: role_b2 is allowed."""
    eng, tenant, _ = clone_pack(beta, last_rule)
    sides = [ir_b(), ir_d()]
    before = len(eng.client.requests)
    res = cv((eng, tenant), sides, combine(ops=["diff", "ratio"]), role="role_b")
    new = eng.client.requests[before:]
    assert res.status == "policy_denied" and res.side_status.get(1) == "policy_denied" and res.side_status.get(0) != "policy_denied"
    assert res.derived_metrics == {} and res.rows == [] and res.side_totals.get(1) in (None, {})
    assert not any("view_d" in json.dumps(r["body"]) for r in new)
    assert not any("stitched" in s or "snap_b" in s for s in gw_spy)
    ok = cv((eng, tenant), sides, combine(ops=["diff"]), role="role_b2")
    assert ok.status == "ok" and "diff" in ok.derived_metrics


# ================================================================ 14.3 #9 truncation
def _n_keys(dsn) -> int:
    return total(dsn, f"SELECT COUNT(*) FROM (SELECT entity_key {FLOWS} GROUP BY 1) q")


def test_14_3_9_a_side_cut_by_its_limit_is_detected_and_never_silently_stitched(beta, fixture_beta, gw_spy):
    """14.3 #9: side 0 limit 2 of 21 keys -> not_covered / cross_fact_truncated_v1_1, truncated_sides == [0], no
    rows, no stitched statement. The boundary: limit = key count is NOT truncated (ok, nothing flagged)."""
    n = _n_keys(fixture_beta)
    assert n > 3
    order = [(MD, "desc")]
    cut = cv(beta, [ir_b(dims=[EK_B], limit=2, order_by=order), ir_c(dims=[EK_C])], combine(shared=SHARED))
    assert (cut.status, cut.error_code, cut.truncated_sides) == ("not_covered", "cross_fact_truncated_v1_1", [0])
    assert cut.rows == [] and not any("stitched" in s for s in gw_spy)
    just = cv(beta, [ir_b(dims=[EK_B], limit=n - 1, order_by=order), ir_c(dims=[EK_C])], combine(shared=SHARED))
    assert just.truncated_sides == [0] and just.status == "not_covered"
    full = cv(beta, [ir_b(dims=[EK_B], limit=n, order_by=order), ir_c(dims=[EK_C])], combine(shared=SHARED))
    assert (full.status, full.truncated_sides) == ("ok", [])
    assert len(full.rows) == len({r[0] for r in full.rows}) >= n


def test_14_3_9_python_merge_with_a_truncated_side_is_refused():
    """14.3 #9 / 7A.5 step 4: a Python merge is allowed only when no side is truncated."""
    with pytest.raises(CrossViewRefusal) as exc:
        python_merge([[(1, 10), (2, 20)], [(1, 5)]], [False, True], 1)
    assert exc.value.code == "cross_fact_truncated_v1_1"
    with pytest.raises(CrossViewRefusal) as exc:
        python_merge([[(1, 10)], [(1, 5)]], [True, True], 1)
    assert exc.value.code == "cross_fact_truncated_v1_1"


def test_14_3_9_python_merge_without_a_truncated_side_equals_the_full_join(fixture_beta):
    """7A.5 step 4: no side truncated -> merged rows (keys, measures, in flags) = the NULL-flag FULL JOIN reference,
    NULL keys matched, a missing side None (not 0)."""
    ra, rb = [(1, 10), (2, 20), (None, 5)], [(2, 200), (3, 300), (None, 50)]
    got = python_merge([ra, rb], [False, False], 1)
    expected = full_ref(fixture_beta, [(lit(ra, ["k", "m"], ["int", "numeric"]), 1),
                                       (lit(rb, ["k", "m"], ["int", "numeric"]), 1)], 1)
    close(got, expected)
    assert {r[0]: r[1:] for r in got}[1] == (10, None, 1, 0)


# ================================================================ 14.3 #10
def test_14_3_10_three_views_equal_the_reference(beta, fixture_beta):
    """14.3 #10: view_b, view_c and view_d (clone: measure_h additive, so it is usable) by entity_key = reference."""
    eng, tenant, _ = clone_pack(beta, additive_h)
    sides = [ir_b(dims=[EK_B]), ir_c(dims=[EK_C]), ir_d(dims=[EK_D])]
    res = cv((eng, tenant), sides, combine(n=3, shared=SHARED))
    assert (res.status, res.case) == ("ok", 2)
    close(res.rows, full_ref(fixture_beta, [(f"SELECT entity_key, SUM(amount_b) {FLOWS} GROUP BY 1", 1),
                                            ("SELECT entity_key, SUM(value_c) FROM wh_b.ledger_b GROUP BY 1", 1),
                                            ("SELECT entity_key, SUM(balance_b) FROM wh_b.snap_b GROUP BY 1", 1)], 1))


def _segments(left, right, dims, ops=("diff",), **kw):
    fl = Filter(member="flows_b.channel_b", op="eq", values=[left])
    fr = Filter(member="flows_b.channel_b", op="eq", values=[right])
    cmp = Compare(kind="segments", filter_left=[fl], filter_right=[fr], ops=list(ops))
    return [ir_b(dims=dims, filters=[fl], compare=cmp, **kw), ir_b(dims=dims, filters=[fr], compare=cmp, **kw)]


def test_14_3_10_a_segment_compare_on_one_view_equals_the_reference(beta, fixture_beta):
    """14.3 #10 / 7A.4: view_b chan_1 vs chan_2 by entity_key (Compare kind=segments) = reference; the derived
    column(s) come after the in flags."""
    res = cv(beta, _segments("chan_1", "chan_2", [EK_B]), combine(ops=["diff"], shared=SHARED))
    assert (res.status, res.case) == ("ok", 2)
    side = "SELECT entity_key, SUM(amount_b) FROM wh_b.flows_b WHERE channel_b = '{}' GROUP BY 1"
    expected = full_ref(fixture_beta, [(side.format("chan_1"), 1), (side.format("chan_2"), 1)], 1)
    close([r[:5] for r in res.rows], expected)
    assert all(len(r) == 6 for r in res.rows)                                # exactly one derived column (diff)


def test_14_3_10_arbitrary_periods_equal_the_reference(beta, fixture_beta):
    """14.3 #10 / 7A.4: Compare(kind=arbitrary_periods): Q2 2023 vs Q2 2024 by entity_key = reference (end exclusive)."""
    pa = TimeRange(kind="absolute", start=dt.date(2023, 4, 1), end=dt.date(2023, 7, 1))
    pb = TimeRange(kind="absolute", start=dt.date(2024, 4, 1), end=dt.date(2024, 7, 1))
    cmp = Compare(kind="arbitrary_periods", period_a=pa, period_b=pb, ops=["diff"])
    sides = [ir_b(dims=[EK_B], time=pa, compare=cmp), ir_b(dims=[EK_B], time=pb, compare=cmp)]
    res = cv(beta, sides, combine(ops=["diff"], shared=SHARED))
    assert (res.status, res.case) == ("ok", 2)
    side = (f"SELECT entity_key, SUM(amount_b) {FLOWS} AND date_b >= '{{}}' AND date_b < '{{}}' GROUP BY 1")
    expected = full_ref(fixture_beta, [(side.format("2023-04-01", "2023-07-01"), 1),
                                       (side.format("2024-04-01", "2024-07-01"), 1)], 1)
    close([r[:5] for r in res.rows], expected)


# ================================================================ 14.3 #11 rank on derived ops
def _rank_ref(dsn, flows_sql, nk, n, partition_last=False):
    """pct_diff = (a - b) / NULLIF(b, 0) between two segment sides, ranked in SQL with RANK() OVER; {keys: rank}."""
    kc = [f"k{j}" for j in range(nk)]
    on = lambda s: " AND ".join(f"ks.{k} IS NOT DISTINCT FROM {s}.{k}" for k in kc)       # noqa: E731
    part = f"PARTITION BY {kc[-1]} " if partition_last else ""
    sql = (f"WITH a({', '.join(kc)}, m) AS ({flows_sql.format('chan_1')}), b({', '.join(kc)}, m) AS ({flows_sql.format('chan_2')}), "
           f"ks AS (SELECT {', '.join(kc)} FROM a UNION SELECT {', '.join(kc)} FROM b), "
           f"j AS (SELECT {', '.join('ks.' + k for k in kc)}, (a.m - b.m) / NULLIF(b.m, 0) AS pct FROM ks "
           f"LEFT JOIN a ON {on('a')} LEFT JOIN b ON {on('b')}), "
           f"r AS (SELECT {', '.join(kc)}, RANK() OVER ({part}ORDER BY pct DESC NULLS LAST) AS rk FROM j) "
           f"SELECT {', '.join(kc)}, rk FROM r WHERE rk <= {n}")
    return {tuple(r[:nk]): r[nk] for r in ref(dsn, sql)}


def test_14_3_11_rank_by_pct_diff_equals_the_reference_rank_over(beta, fixture_beta):
    """14.3 #11: same-view segment compare + Rank(by="pct_diff", n=5) = hand-written RANK() OVER (ORDER BY pct DESC);
    the rank is the last column."""
    rk = Rank(by="pct_diff", n=5)
    res = cv(beta, _segments("chan_1", "chan_2", [EK_B], ops=("pct_diff",), rank=rk),
             combine(ops=["pct_diff"], shared=SHARED))
    assert (res.status, res.case) == ("ok", 2)
    expected = _rank_ref(fixture_beta, "SELECT entity_key, SUM(amount_b) FROM wh_b.flows_b WHERE channel_b = '{}' GROUP BY 1", 1, 5)
    assert 5 <= len(expected) and {(r[0],): r[-1] for r in res.rows} == expected


def test_14_3_11_rank_partition_by_a_dimension_equals_the_reference(beta, fixture_beta):
    """14.3 #11: Rank(by="pct_diff", n=2, partition_by=[entity_kind]) over a 2-column key (entity_key, entity_kind,
    kind NULL for some entities) = RANK() OVER (PARTITION BY kind ORDER BY pct DESC), rank <= 2 per kind."""
    dims = [EK_B, "entities_b.entity_kind"]
    rk = Rank(by="pct_diff", n=2, partition_by=["entities_b.entity_kind"])
    res = cv(beta, _segments("chan_1", "chan_2", dims, ops=("pct_diff",), rank=rk),
             combine(ops=["pct_diff"], shared=SHARED))
    assert (res.status, res.case) == ("ok", 2)
    flows = ("SELECT f.entity_key, e.entity_kind, SUM(f.amount_b) FROM wh_b.flows_b f LEFT JOIN wh_b.entities_b e "
             "ON e.entity_key = f.entity_key WHERE f.channel_b = '{}' GROUP BY 1, 2")
    expected = _rank_ref(fixture_beta, flows, 2, 2, partition_last=True)
    assert len(expected) > 2 and {tuple(r[:2]): r[-1] for r in res.rows} == expected


# ================================================================ SEC-3 on the stitched SQL
def _tables_of(d, *views):
    members = {n for v in h.views(d) if v["name"] in views for n in v["datasets"]}
    return {k: v for k, v in tables(d).items() if k in members}


def _policies(d, usr, tenant, *views):
    out = {}
    for v in views:
        out.update(rls.view_policies(d, usr, v, tenant))
    return out


def _side_from(cq_sql, cq_params, cols, ir, dialect) -> SideSql:
    aliases = [s.alias_or_name for s in sqlglot.parse_one(blank(cq_sql, dialect), read=dialect).selects]
    pick = lambda mids: [aliases[cols.index(m)] for m in mids]                 # noqa: E731
    return SideSql(cq_sql, list(cq_params), pick(ir.dimensions), pick(ir.measures), ["numeric"] * len(ir.measures))


def _pg_side(eng, tenant, usr, ir) -> SideSql:
    cq = eng.compile(ir, usr, ctx(tenant))
    return _side_from(cq.cube_sql, cq.cube_params, list(cq.columns), ir, "postgres")


def _tsql_side(mssql_proc, d, tenant, usr, ir) -> SideSql:
    sc = rls.security_context(d, usr, [ir.view], tenant, 1)
    cs = CubeClient(mssql_proc).sql(translate.ir_to_cube_query(ir, d, dialect="tsql"), mssql_proc.token(sc))
    side = _side_from(cs.sql, cs.params, list(_columns(cs, "tsql", ir.view)), ir, "tsql")
    return SideSql(side.sql, side.params, side.key_columns, side.measure_columns, ["DECIMAL(18,2)"] * len(ir.measures))


def _policy_stitch_checks(dialect, side_b, side_c, side_c_unfiltered, policies, tbls):
    sql, params = form_c([side_b, side_c], dialect)
    check_policy_sql(sql, params, dialect, policies, tbls)                       # passes: every side CTE has its predicate
    assert "zone_3" in params
    tree = sqlglot.parse_one(blank(sql, dialect), read=dialect)
    cte = {c.alias: c.sql(dialect=dialect).lower() for c in tree.find_all(exp.CTE)}
    assert "zone_b" in cte["b"] and "zone_b" not in cte["a"]                      # the deny predicate sits in the view_c CTE
    bad_sql, bad_params = form_c([side_b, side_c_unfiltered], dialect)            # view_c side compiled without the deny rule
    with pytest.raises(SqlCheckRefusal) as exc:
        check_policy_sql(bad_sql, bad_params, dialect, policies, tbls)
    assert exc.value.code == "policy_predicate_missing"


def test_sec3_the_stitched_postgres_sql_has_the_deny_predicate_in_the_view_c_cte_and_a_side_without_it_is_refused(beta):
    """SEC-3 / 14.3 'compare query on a governed dataset': role_b (deny zone_3 on view_c) -> Form C text passes
    check_policy_sql; the same text with the view_c side compiled for role_b2 (no predicate) -> policy_predicate_missing."""
    eng, tenant = beta
    d = doc("beta")
    usr = user(tenant, "role_b")
    side_b = _pg_side(eng, tenant, usr, ir_b(dims=[EK_B]))
    side_c = _pg_side(eng, tenant, usr, ir_c(dims=[EK_C]))
    side_c_open = _pg_side(eng, tenant, user(tenant, "role_b2"), ir_c(dims=[EK_C]))
    _policy_stitch_checks("postgres", side_b, side_c, side_c_open, _policies(d, usr, tenant, "view_b", "view_c"),
                          _tables_of(d, "view_b", "view_c"))


def test_sec3_the_stitched_t_sql_text_has_the_deny_predicate_in_the_view_c_cte_and_a_side_without_it_is_refused(mssql_proc):
    """SEC-3, T-SQL (text only, mssql Cube compile): same check with @_n placeholders matched by exact position."""
    d, tenant = doc("beta"), new_tenant()
    mssql_proc.register_model(tenant, 1, translate.to_cube_model(d, "tsql"), "sun")
    usr = user(tenant, "role_b")
    side_b = _tsql_side(mssql_proc, d, tenant, usr, ir_b(dims=[EK_B]))
    side_c = _tsql_side(mssql_proc, d, tenant, usr, ir_c(dims=[EK_C]))
    side_c_open = _tsql_side(mssql_proc, d, tenant, user(tenant, "role_b2"), ir_c(dims=[EK_C]))
    _policy_stitch_checks("tsql", side_b, side_c, side_c_open, _policies(d, usr, tenant, "view_b", "view_c"),
                          _tables_of(d, "view_b", "view_c"))


def test_a_t_sql_side_with_a_limit_is_stitched_without_a_bare_order_by_inside_a_cte(mssql_proc):
    """T-SQL rejects ORDER BY in a CTE without TOP / OFFSET: whatever Cube emits for a limited side, no CTE of the
    stitched text may hold an ORDER BY without a limit / offset / fetch (the CTE still parses and the guard accepts it)."""
    d, tenant = doc("beta"), new_tenant()
    mssql_proc.register_model(tenant, 1, translate.to_cube_model(d, "tsql"), "sun")
    usr = user(tenant, "role_b2")
    a = _tsql_side(mssql_proc, d, tenant, usr, ir_b(dims=[EK_B], limit=5, order_by=[(MD, "desc")]))
    b = _tsql_side(mssql_proc, d, tenant, usr, ir_c(dims=[EK_C], limit=5, order_by=[(MG, "desc")]))
    sql, params = form_c([a, b], "tsql")
    tree = sqlglot.parse_one(blank(sql, "tsql"), read="tsql")
    for c in tree.find_all(exp.CTE):
        sel = c.this
        if isinstance(sel, exp.Select) and sel.args.get("order"):
            assert sel.args.get("limit") or sel.args.get("offset") or sel.args.get("fetch"), c.alias
    gsql, _ = gateway_form(sql, params, "tsql")
    guard.check(gsql, "tsql")


# ================================================================ semi-additive `last`
def test_semi_additive_last_by_month_is_the_value_at_the_last_snapshot_summed_over_entities(beta, fixture_beta):
    """Step 3c semi-additive: view_d measure_h with rule `last` (clone) by month = value at the last snap_date of each
    month per entity, summed over entities. 20 extra mid-month rows for Jan 2024 make `last` differ from SUM."""
    eng, tenant, _ = clone_pack(beta, last_rule)
    extra = [(e, dt.date(2024, 1, 15), Decimal("1.00")) for e in range(1, 21)]
    with psycopg.connect(admin_dsn_of(fixture_beta), autocommit=True) as conn:
        conn.cursor().executemany("INSERT INTO wh_b.snap_b (entity_key, snap_date, balance_b) VALUES (%s, %s, %s)", extra)
    try:
        ir = IRv1(view="view_d", measures=[MH], time_grain="month", time=ALL)
        res = RUN(eng.run(ir, user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant())))
        assert res.status == "ok", (res.status, res.error_code)
        got = {(r[0].date() if isinstance(r[0], dt.datetime) else r[0]): r[1] for r in res.rows}
        expected = dict(ref(fixture_beta,
                            "SELECT date_trunc('month', s.snap_date)::date, SUM(s.balance_b) FROM wh_b.snap_b s WHERE s.snap_date = "
                            "(SELECT MAX(x.snap_date) FROM wh_b.snap_b x WHERE x.entity_key = s.entity_key AND "
                            "date_trunc('month', x.snap_date) = date_trunc('month', s.snap_date)) GROUP BY 1"))
        plain = dict(ref(fixture_beta, "SELECT date_trunc('month', snap_date)::date, SUM(balance_b) FROM wh_b.snap_b GROUP BY 1"))
        assert expected[dt.date(2024, 1, 1)] != plain[dt.date(2024, 1, 1)]       # the fixture tells `last` from SUM
        assert got == expected
    finally:
        with psycopg.connect(admin_dsn_of(fixture_beta), autocommit=True) as conn:
            conn.execute("DELETE FROM wh_b.snap_b WHERE snap_date = %s AND balance_b = %s", (dt.date(2024, 1, 15), Decimal("1.00")))


# ================================================================ final-review fixes (Step 3c)
import dataclasses  # noqa: E402
from contextlib import contextmanager  # noqa: E402

from phase_b.config import LIMITS  # noqa: E402
from phase_b.engine import calc, crossview  # noqa: E402

_MISSING = object()


@contextmanager
def limits_set(**kw):
    """Set fields of the frozen LIMITS object for one test and restore (or remove) them afterwards."""
    old = {k: LIMITS.__dict__.get(k, _MISSING) for k in kw}
    for k, v in kw.items():
        object.__setattr__(LIMITS, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is _MISSING:
                LIMITS.__dict__.pop(k, None)
            else:
                object.__setattr__(LIMITS, k, v)


# ---------------------------------------------------------------- B1
@pytest.mark.parametrize("rule", ["latest_snapshot", "last"])
@pytest.mark.parametrize("snap_first", [False, True])
def test_review_b1_a_side_with_a_semi_additive_measure_is_joined_by_key_and_never_stitched(beta, gw_spy, fixture_beta,
                                                                                           rule, snap_first):
    """Review B1, changed by v1.1 MEA-5: case 2 (view_b by entity_key vs view_d measure_h by entity_key), rule
    latest_snapshot (fixture) and `last` (clone). A snapshot query cannot be stitched: each side is one statement and
    the joined rows equal hand-written SQL. Both side orders."""
    pack = beta if rule == "latest_snapshot" else clone_pack(beta, last_rule)[:2]
    sides = [ir_b(dims=[EK_B]), ir_d(dims=[EK_D])]
    if snap_first:
        sides.reverse()
    res = cv(pack, sides, combine(shared=SHARED, ops=["ratio"]))
    day = "SELECT MAX(x.snap_date) FROM wh_b.snap_b x" + (" WHERE x.entity_key = s.entity_key" if rule == "last" else "")
    parts = [dict(ref(fixture_beta, "SELECT entity_key, SUM(amount_b) FROM wh_b.flows_b WHERE channel_b IS NOT NULL GROUP BY 1")),
             dict(ref(fixture_beta, f"SELECT entity_key, SUM(balance_b) FROM wh_b.snap_b s WHERE snap_date = ({day}) GROUP BY 1"))]
    a, b = reversed(parts) if snap_first else parts
    assert (res.status, res.case, res.statements) == ("ok", 2, 2)
    assert {r[0]: r[1:5] for r in res.rows} == {k: (a.get(k), b.get(k), int(k in a), int(k in b)) for k in {*a, *b}}
    assert len(res.rows) == len({*a, *b}) and len(gw_spy) == 2 and not any("stitched" in s for s in gw_spy)


def test_review_b1_control_the_engine_totals_still_work_with_a_semi_additive_measure(beta):
    """Review B1 control (already green: case 1 uses the engine total; the refusal is for the stitched case only)."""
    res = cv(beta, [ir_b(), ir_d()], combine(ops=["ratio"]))
    assert (res.status, res.case) == ("ok", 1)


# ---------------------------------------------------------------- S2
def test_review_s2_a_rank_partition_by_a_member_that_is_not_a_stitched_key_is_an_error_result_not_an_exception(beta):
    """Review S2: Rank(partition_by=[entity_kind]) on a stitch whose keys are only entity_key: run_crossview returns
    status error with a stable error_code (lower_snake); today the ValueError from _rank escapes."""
    rk = Rank(by="pct_diff", n=2, partition_by=["entities_b.entity_kind"])
    res = cv(beta, _segments("chan_1", "chan_2", [EK_B], ops=("pct_diff",), rank=rk), combine(ops=["pct_diff"], shared=SHARED))
    assert res.status == "error"
    assert res.error_code and re.fullmatch(r"[a-z0-9_]+", res.error_code), res.error_code
    assert res.rows == []


@pytest.mark.parametrize("where", ["_side_sql", "form_c", "gateway_form", "_renumber"])
def test_review_s2_a_stitch_failure_inside_run_crossview_is_an_error_result_not_an_exception(beta, monkeypatch, where):
    """Review S2: a ValueError raised while building the stitch (side SQL read, Form C, placeholder renumbering, gateway
    form) is mapped to status error with a stable error_code; nothing escapes as an exception, no rows."""
    def boom(*a, **k):
        raise ValueError("synthetic stitch failure")

    monkeypatch.setattr(crossview, where, boom)
    res = cv(beta, [ir_b(dims=[EK_B]), ir_c(dims=[EK_C])], combine(shared=SHARED))
    assert res.status == "error" and res.rows == []
    assert res.error_code and re.fullmatch(r"[a-z0-9_]+", res.error_code), res.error_code


def test_review_s2_form_c_refuses_a_t_sql_side_with_its_own_with():
    """Review S2 (already green: form_c raises ValueError for a T-SQL side body that starts with WITH; run_crossview
    maps it, see the test above)."""
    a = SideSql("WITH x AS (SELECT 1 AS k, 2 AS m) SELECT k, m FROM x", [], ["k"], ["m"], ["DECIMAL(18,2)"])
    b = SideSql("SELECT 1 AS k, 2 AS m", [], ["k"], ["m"], ["DECIMAL(18,2)"])
    with pytest.raises(ValueError):
        form_c([a, b], "tsql")


# ---------------------------------------------------------------- S3
def test_review_s3_a_side_with_more_keys_than_cube_default_cap_is_never_silently_cut(beta, fixture_beta):
    """Review S3: gateway_row_limit raised to 20000 (so the old invariant 'gateway limit < Cube default limit 10000'
    no longer holds); view_c gets 10500 extra entity keys, so the side has more keys than Cube's default cap. The
    result is either refused (not_covered / cross_fact_truncated_v1_1) or complete (every key of the side present);
    a partial stitch with status ok is the bug."""
    n_extra = 10_500
    with psycopg.connect(admin_dsn_of(fixture_beta), autocommit=True) as conn:
        conn.execute("INSERT INTO wh_b.ledger_b (ledger_id, date_c, entity_key, zone_b, value_c) "
                     "SELECT 100000 + g, DATE '2024-01-01', 1000 + g, 'zone_1', 1 FROM generate_series(1, %s) g", (n_extra,))
    try:
        keys = total(fixture_beta, "SELECT COUNT(DISTINCT entity_key) FROM wh_b.ledger_b")
        assert keys > 10_000
        with limits_set(gateway_row_limit=20_000):
            res = cv(beta, [ir_b(dims=[EK_B]), ir_c(dims=[EK_C])], combine(shared=SHARED))
        if res.status == "ok":
            assert len({r[0] for r in res.rows if r[0] is not None}) >= keys, "ok with a cut side: silently stitched"
        else:
            assert (res.status, res.error_code) == ("not_covered", "cross_fact_truncated_v1_1"), (res.status, res.error_code)
            assert res.rows == []
    finally:
        with psycopg.connect(admin_dsn_of(fixture_beta), autocommit=True) as conn:
            conn.execute("DELETE FROM wh_b.ledger_b WHERE ledger_id > 100000")


# ---------------------------------------------------------------- S8a / S8b / S8d
def test_review_s8a_case_2_rows_carry_the_12_3_label_for_a_zero_baseline(beta):
    """Review S8a: CrossViewResult.row_labels = {row index: {op: label}}. view_c excludes keys 1..5, zero_fill makes
    their baseline 0, so pct_diff is None with 'new (baseline was 0)' on exactly those rows."""
    excl = Filter(member=EK_C, op="not_in", values=[1, 2, 3, 4, 5])
    res = cv(beta, [ir_b(dims=[EK_B]), ir_c(dims=[EK_C], filters=[excl])],
             combine(ops=["pct_diff"], shared=SHARED, missing_key_policy="zero_fill"))
    assert res.status == "ok"
    at = res.columns.index("pct_diff")
    zero = [i for i, r in enumerate(res.rows) if r[0] in (1, 2, 3, 4, 5)]
    assert len(zero) == 5
    for i in zero:
        assert res.rows[i][at] is None
        assert res.row_labels[i]["pct_diff"] == calc.NEW_BASELINE_ZERO
    assert all(res.row_labels.get(i, {}).get("pct_diff") != calc.NEW_BASELINE_ZERO for i in range(len(res.rows)) if i not in zero)


@pytest.mark.parametrize("grouped", [False, True])
def test_review_s8b_engine_notes_of_every_side_reach_the_cross_view_result(beta, grouped):
    """Review S8b: CrossViewResult.notes carries EngineResult.notes of each side. Case 1 (grouped=False) and case 3
    (view_d by entity_key vs view_b by channel: unaligned, totals only) with a latest_snapshot side: the snapshot
    date of the total appears (2024-12-31 over all time)."""
    sides = [ir_b(dims=["flows_b.channel_b"]), ir_d(dims=[EK_D])] if grouped else [ir_b(), ir_d()]
    res = cv(beta, sides, combine(ops=["ratio"]))
    assert res.status == "ok" and res.case == (3 if grouped else 1)
    assert any(MH in n and "2024-12-31" in n for n in res.notes), res.notes


def test_review_s8b_a_compare_without_a_semi_additive_side_has_empty_notes(beta):
    """Review S8b control: no semi-additive measure -> notes == [] (red today only because the field does not exist)."""
    res = cv(beta, [ir_b(), ir_c()], combine(ops=["ratio"]))
    assert res.notes == []


@pytest.mark.parametrize("direction", ["desc", "asc"])
def test_review_s8d_case_2_order_by_a_derived_op_sorts_the_stitched_rows_nulls_last(beta, direction):
    """Review S8d: IR order_by [("pct_diff", dir)] on a segment compare is applied to the complete stitched result: rows
    sorted by the pct_diff column, None values last; today it is not applied (or not accepted), never silently ignored."""
    res = cv(beta, _segments("chan_1", "chan_2", [EK_B], ops=("pct_diff",), order_by=[("pct_diff", direction)]),
             combine(ops=["pct_diff"], shared=SHARED))
    assert (res.status, res.case) == ("ok", 2), (res.status, res.error_code)
    at = res.columns.index("pct_diff")
    vals = [r[at] for r in res.rows]
    present = [v for v in vals if v is not None]
    assert len(present) > 3
    assert present == sorted(present, reverse=direction == "desc")
    assert vals == present + [None] * (len(vals) - len(present))


# ================================================================ re-review (Step 3c)
def _segments_ranked(rank0, rank1, dims=(EK_B,), ops=("pct_diff",)):
    s = _segments("chan_1", "chan_2", list(dims), ops=ops)
    return [s[0].model_copy(update={"rank": rank0}), s[1].model_copy(update={"rank": rank1})]


def test_rereview_r2_a_rank_on_side_1_only_is_applied_not_ignored(beta, fixture_beta):
    """Re-review R2: Rank(by="pct_diff", n=2) on side 1 and none on side 0: the stitched rows are the reference top 2 and
    the rank column is present; today only side 0's rank is read and side 1's is silently ignored."""
    sides = _segments_ranked(None, Rank(by="pct_diff", n=2))
    res = cv(beta, sides, combine(ops=["pct_diff"], shared=SHARED))
    assert (res.status, res.case) == ("ok", 2), (res.status, res.error_code)
    assert res.columns[-1] == "rank"
    expected = _rank_ref(fixture_beta, "SELECT entity_key, SUM(amount_b) FROM wh_b.flows_b WHERE channel_b = '{}' GROUP BY 1", 1, 2)
    assert expected and {(r[0],): r[-1] for r in res.rows} == expected


def test_rereview_r2_two_different_ranks_are_a_rank_conflict_error(beta):
    """Re-review R2: side 0 Rank(n=2), side 1 Rank(n=3): status error, error_code rank_conflict, no rows."""
    sides = _segments_ranked(Rank(by="pct_diff", n=2), Rank(by="pct_diff", n=3))
    res = cv(beta, sides, combine(ops=["pct_diff"], shared=SHARED))
    assert (res.status, res.error_code) == ("error", "rank_conflict")
    assert res.rows == []


def test_rereview_r4_row_labels_follow_their_rows_after_order_by_reorders_them(beta):
    """Re-review R4 (guards the permutation of S8a; may be already green): view_c excludes keys 1..5 with zero_fill, so
    pct_diff is None with a zero baseline on those rows; order_by pct_diff desc (nulls last) moves them to the end.
    row_labels[i] is set exactly for the rows i whose pct_diff is None with a zero baseline, at their NEW positions."""
    excl = Filter(member=EK_C, op="not_in", values=[1, 2, 3, 4, 5])
    ob = [("pct_diff", "desc")]
    res = cv(beta, [ir_b(dims=[EK_B], order_by=ob), ir_c(dims=[EK_C], filters=[excl], order_by=ob)],
             combine(ops=["pct_diff"], shared=SHARED, missing_key_policy="zero_fill"))
    assert res.status == "ok", (res.status, res.error_code)
    at = res.columns.index("pct_diff")
    zero = {i for i, r in enumerate(res.rows) if r[0] in (1, 2, 3, 4, 5)}
    assert len(zero) == 5 and zero != set(range(5)), "the order_by must have moved the zero-baseline rows"
    assert all(res.rows[i][at] is None for i in zero)
    labelled = {i for i, lab in res.row_labels.items() if lab.get("pct_diff") == calc.NEW_BASELINE_ZERO}
    assert labelled == zero


# ================================================================ owner must-fixes (Step 3c review)
from phase_b.contracts.ir import Having  # noqa: E402
from phase_b.engine.cube.engine import EngineRefusal  # noqa: E402

HAV_MEASURE = Having(measure="flows_b.measure_e", op="gt", values=[0])       # not a shown measure
HAV_DERIVED = Having(measure="pct_diff", op="gt", values=[0])


def _hav(h_) -> list[Having]:
    return [h_]


# ---------------------------------------------------------------- M1 having: never dropped. Built in v1.1 for a shown
# measure and, on joined rows, a calculated value (results: test_v11_having.py); these forms stay refused
HAV_CODE = {"flows_b.measure_e": "deferred_feature:having_not_selected", "pct_diff": "deferred_feature:having_derived"}


@pytest.mark.parametrize("hv", [HAV_MEASURE, HAV_DERIVED], ids=["measure", "derived"])
def test_must_m1_single_view_run_with_having_is_not_covered_and_touches_nothing(beta, gw_spy, hv):
    """Owner M1: a group filter that is not built is refused (status not_covered, its own code, no rows) before any Cube request or gateway statement."""
    eng, tenant = beta
    before = len(eng.client.requests)
    res = RUN(eng.run(ir_b(dims=[EK_B], having=_hav(hv)), user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant())))
    assert (res.status, res.error_code) == ("not_covered", HAV_CODE[hv.measure])
    assert res.rows == []
    assert len(eng.client.requests) == before and gw_spy == []


@pytest.mark.parametrize("hv", [HAV_MEASURE, HAV_DERIVED], ids=["measure", "derived"])
def test_must_m1_compile_with_having_raises_an_engine_refusal(beta, hv):
    """Owner M1: CubeEngine.compile raises EngineRefusal(status not_covered, with its own code)."""
    eng, tenant = beta
    with pytest.raises(EngineRefusal) as exc:
        eng.compile(ir_b(dims=[EK_B], having=_hav(hv)), user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant()))
    assert (exc.value.status, exc.value.code) == ("not_covered", HAV_CODE[hv.measure])


def test_must_m1_control_the_same_ir_without_having_still_runs_ok(beta):
    """Owner M1 control: no having -> status ok with rows."""
    eng, tenant = beta
    res = RUN(eng.run(ir_b(dims=[EK_B]), user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant())))
    assert res.status == "ok" and res.rows


@pytest.mark.parametrize("on_side", [0, 1])
@pytest.mark.parametrize("hv", [HAV_MEASURE], ids=["measure"])
def test_must_m1_cross_view_run_with_having_on_any_side_is_not_covered_and_nothing_runs(beta, gw_spy, hv, on_side):
    """Owner M1: a side with a group filter that is not built -> not_covered with its code, no rows, nothing
    compiled (0 Cube requests) and nothing run (0 gateway statements)."""
    eng, _ = beta
    sides = [ir_b(dims=[EK_B]), ir_c(dims=[EK_C])]
    sides[on_side] = sides[on_side].model_copy(update={"having": _hav(hv)})
    before = len(eng.client.requests)
    res = cv(beta, sides, combine(shared=SHARED, ops=["diff"]))
    assert (res.status, res.error_code) == ("not_covered", HAV_CODE[hv.measure])
    assert res.rows == [] and res.derived_metrics == {}
    assert len(eng.client.requests) == before and gw_spy == []


def test_must_m1_cross_view_control_without_having_runs_ok(beta):
    """Owner M1 control: the same two sides without having are case 2 ok."""
    res = cv(beta, [ir_b(dims=[EK_B]), ir_c(dims=[EK_C])], combine(shared=SHARED))
    assert (res.status, res.case) == ("ok", 2)


# ---------------------------------------------------------------- M2 rank by a measure reads the ranking side's column
def _side_vals(dsn, chan):
    return {r[0]: r[1] for r in ref(dsn, f"SELECT entity_key, SUM(amount_b) FROM wh_b.flows_b "
                                         f"WHERE channel_b = '{chan}' GROUP BY 1")}


def _rank_ref_own(dsn, chan, n):
    """{key: RANK() over the ranking side's own SUM, desc, NULLs last}, rank <= n."""
    sql = (f"WITH s AS (SELECT entity_key AS k, SUM(amount_b) AS m FROM wh_b.flows_b WHERE channel_b = '{chan}' GROUP BY 1) "
           f"SELECT k, rk FROM (SELECT k, RANK() OVER (ORDER BY m DESC NULLS LAST) AS rk FROM s) q WHERE rk <= {n}")
    return {(r[0],): r[1] for r in ref(dsn, sql)}


@pytest.mark.parametrize("rank_side", [0, 1])
def test_must_m2_rank_by_a_measure_reads_the_ranking_sides_own_column_not_side_0(beta, fixture_beta, rank_side):
    """Owner M2 (guards the side-own-column rule): segment compare on view_b, side 0 = chan_1, side 1 = chan_2, same
    measure id on both. Rank(by=measure, n=2) set only on side `rank_side` keeps the rows and the rank order of a
    reference RANK() over THAT side's values; the top 2 of the two sides differ (asserted), so reading side 0 for a
    side-1 rank (the old behaviour) cannot pass."""
    chans = ["chan_1", "chan_2"]
    top = [set(k[0] for k in _rank_ref_own(fixture_beta, c, 2)) for c in chans]
    assert top[0] != top[1], "the data must tell the two sides' top 2 apart"
    rk = Rank(by=MD, n=2)
    sides = _segments_ranked(rk if rank_side == 0 else None, rk if rank_side == 1 else None, ops=("diff",))
    res = cv(beta, sides, combine(ops=["diff"], shared=SHARED))
    assert (res.status, res.case) == ("ok", 2), (res.status, res.error_code)
    assert res.columns[-1] == "rank"
    expected = _rank_ref_own(fixture_beta, chans[rank_side], 2)
    got = {(r[0],): r[-1] for r in res.rows}
    assert expected and got == expected
    ranks = [r[-1] for r in res.rows]
    assert ranks == sorted(ranks)                                            # rows come in rank order


# ================================================================ fiscal buckets refused until built (owner decision b)
FISCAL_CODE = "deferred_feature:fiscal_buckets"


@pytest.fixture(scope="module")
def alpha_proc(fixture_alpha):
    p = CubeProcess(fixture_alpha, statement_log=True).start()
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture(scope="module")
def alpha_pack(alpha_proc, pb_db, fixture_alpha):
    eng, runner = engine_for(alpha_proc, fixture_alpha, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, doc("alpha"))
    try:
        yield eng, tenant
    finally:
        runner.close()


def _run_as(pack, ir, role="role_b2"):
    eng, tenant = pack
    return RUN(eng.run(ir, user(tenant, role), ctx(tenant, freshness=new_tenant())))


def _fiscal_start_1(d):
    d["nonportable_extensions"][0]["data"]["tenant"]["calendar"]["fiscal_year_start_month"] = 1


@pytest.mark.parametrize("grain", ["quarter", "year"])
def test_fiscalb_run_grouped_by_quarter_or_year_on_a_fiscal_tenant_is_not_covered_and_touches_nothing(beta, gw_spy, grain):
    """Owner decision 19 Dec 2026 (option b): grouping by quarter/year on a fiscal tenant (start month 4) ->
    not_covered / deferred_feature:fiscal_buckets, no rows, 0 Cube requests, 0 gateway statements."""
    eng, _ = beta
    before = len(eng.client.requests)
    res = _run_as(beta, ir_b(time_grain=grain))
    assert (res.status, res.error_code) == ("not_covered", FISCAL_CODE)
    assert res.rows == []
    assert len(eng.client.requests) == before and gw_spy == []


@pytest.mark.parametrize("grain", ["quarter", "year"])
def test_fiscalb_compile_grouped_by_quarter_or_year_on_a_fiscal_tenant_raises_an_engine_refusal(beta, grain):
    """Owner decision 19 Dec 2026 (option b): eng.compile raises EngineRefusal(not_covered, fiscal_buckets code)."""
    eng, tenant = beta
    with pytest.raises(EngineRefusal) as exc:
        eng.compile(ir_b(time_grain=grain), user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant()))
    assert (exc.value.status, exc.value.code) == ("not_covered", FISCAL_CODE)


def test_fiscalb_semi_additive_measure_grouped_by_quarter_on_a_fiscal_tenant_is_refused(beta, gw_spy):
    """Owner decision 19 Dec 2026 (option b): snap_b.measure_h (view_d, role_b2) by quarter -> the same refusal on run
    (nothing run) and on compile."""
    eng, tenant = beta
    before = len(eng.client.requests)
    res = _run_as(beta, ir_d(time_grain="quarter"))
    assert (res.status, res.error_code) == ("not_covered", FISCAL_CODE)
    assert res.rows == []
    assert len(eng.client.requests) == before and gw_spy == []
    with pytest.raises(EngineRefusal) as exc:
        eng.compile(ir_d(time_grain="quarter"), user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant()))
    assert (exc.value.status, exc.value.code) == ("not_covered", FISCAL_CODE)


def test_fiscalb_control_month_grain_on_a_fiscal_tenant_is_ok(beta):
    """Owner decision 19 Dec 2026 (option b) control: month grain is not affected."""
    res = _run_as(beta, ir_b(time_grain="month"))
    assert res.status == "ok" and res.rows


def test_fiscalb_control_a_fiscal_time_range_without_quarter_grouping_is_ok(beta):
    """Owner decision 19 Dec 2026 (option b) control: filtering by a fiscal TimeRange (relative quarter, calendar
    fiscal) with no time_grain is not affected."""
    rng = TimeRange(kind="relative", unit="quarter", n=1, anchor="completed", calendar="fiscal")
    res = _run_as(beta, ir_b(time=rng))
    assert res.status == "ok"


def test_fiscalb_control_a_gregorian_tenant_with_quarter_grain_is_ok(alpha_pack):
    """Owner decision 19 Dec 2026 (option b) control: alpha (gregorian) with quarter grain is not affected."""
    res = _run_as(alpha_pack, IRv1(view="view_a", measures=["events_a.measure_a"], time=ALL, time_grain="quarter"),
                  role="role_all")
    assert res.status == "ok" and res.rows


def test_fiscalb_control_a_fiscal_calendar_with_start_month_1_and_quarter_grain_is_ok(beta):
    """Owner decision 19 Dec 2026 (option b) control: a beta clone with fiscal_year_start_month 1 is not affected."""
    eng, tenant, _ = clone_pack(beta, _fiscal_start_1)
    res = RUN(eng.run(ir_b(time_grain="quarter"), user(tenant, "role_b2"), ctx(tenant, freshness=new_tenant())))
    assert res.status == "ok" and res.rows


def test_fiscalb_run_crossview_with_a_quarter_grain_on_a_fiscal_tenant_is_not_covered_and_nothing_runs(beta, gw_spy):
    """Owner decision 19 Dec 2026 (option b): run_crossview with time_grain quarter on both sides -> not_covered /
    fiscal_buckets code, no rows, 0 Cube requests, 0 gateway statements."""
    eng, _ = beta
    before = len(eng.client.requests)
    res = cv(beta, [ir_b(time_grain="quarter"), ir_c(time_grain="quarter")], combine(ops=["diff"]))
    assert (res.status, res.error_code) == ("not_covered", FISCAL_CODE)
    assert res.rows == []
    assert len(eng.client.requests) == before and gw_spy == []
