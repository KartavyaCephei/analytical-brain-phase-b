"""Step 3c: sql_checks.py reads Cube's T-SQL form (@_n by exact index), refuses a reversed `between`, and the
stitched Form C text (CTEs a, b, u, stitched) keeps SEC-3 in both dialects.

Pure text tests: hand-written Cube-style SQL, no Cube process, no database. Policies come from rls.view_policies
on clones of the alpha manifest (role_a), as in tests/test_step3b_sql_checks.py.

Decisions these tests fix (flagged for the coordinator):
  - a reversed `between` (low > high, compared by the column's datatype from the manifest) is refused at BOTH
    points: rls.view_policies raises RlsRefusal (any code), and check_policy_sql raises SqlCheckRefusal with code
    "between_reversed". The check_policy_sql tests use a date column, where ISO text order is date order. A numeric
    reversed case ("10", "9") can be tested only through view_policies, because check_policy_sql gets no manifest.
  - policy.Predicate keeps the declared order of a `between` grant in `ordered_values`.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from phase_b.contracts.user import UserContext
from phase_b.engine import rls
from phase_b.engine.cube import bind
from phase_b.engine.sql_checks import SqlCheckRefusal, check_policy_sql
from phase_b.index import policy
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h

T = "t_test"
USER = UserContext(tenant_id=T, user_id="u1", roles=["role_a"])
DIALECTS = ["postgres", "tsql"]
TABLES = {"events_a": "wh_a.events_a", "segments_a": "wh_a.segments_a", "sites_a": "wh_a.sites_a",
          "event_items_a": "wh_a.event_items_a"}
EV = ["wh_a", "events_a"]


# ---------------------------------------------------------------- policies
def _g(col, op, values):
    return {"role": "role_a", "dataset": {"parts": EV}, "column": col, "op": op,
            "value_source": "literal", "values": values}


def _doc(grants, denies=()):
    doc = h.clone(h.read_doc(FIXTURES / "alpha" / "model.yaml"))
    t = h.tenant(doc)
    t["row_grants"] = [_g(*x) for x in grants]
    t["roles"][0]["deny_rules"] = [_g(*x) for x in denies]
    return doc


def _policies(grants, denies=()):
    return rls.view_policies(_doc(grants, denies), USER, "view_a", T)


IN12 = ("region_code", "in", ["code_1", "code_2"])


# ---------------------------------------------------------------- SQL text helpers (Cube style)
def _q(dialect, name):
    return f'"{name}"' if dialect == "postgres" else f"[{name}]"


def _ph(dialect, n):
    return f"${n}" if dialect == "postgres" else f"@_{n}"


def _tbl(dialect):
    return "wh_a.events_a" if dialect == "postgres" else "[wh_a].[events_a]"


def _check(sql, params, dialect, pols):
    check_policy_sql(sql, params, dialect, pols, TABLES)


def _refused(sql, params, dialect, pols, code="policy_predicate_missing"):
    with pytest.raises(SqlCheckRefusal) as e:
        _check(sql, params, dialect, pols)
    assert e.value.code == code, e.value.detail
    return e.value


# ================================================================ T-SQL: @_n by exact index
TSQL_FABRIC = (
    "SELECT {top}[events_a].[region_code] AS [view_a__region_code], SUM([events_a].[amount]) AS [view_a__measure_a]\n"
    "FROM [wh_a].[events_a] AS [events_a]\n"
    "WHERE ([events_a].[region_code] IN (@_1, @_2))\n"
    "GROUP BY [events_a].[region_code]\n"
    "ORDER BY 2 DESC")


@pytest.mark.parametrize("top", ["TOP (10) ", "TOP 10 "])
def test_tsql_fabric_statement_passes(top):
    """RED now: sqlglot parses @_1 as a non-numeric Parameter, so every valid T-SQL statement is refused with
    sql_check_parse_failed / parameter errors. 7A / SEC-3: the T-SQL form must be checked, not refused."""
    sql = TSQL_FABRIC.format(top=top)
    _check(sql, ["code_1", "code_2"], "tsql", _policies([IN12]))


def test_tsql_fabric_statement_without_the_predicate_is_refused():
    """SEC-3 (T-SQL): the same statement without its WHERE is refused as policy_predicate_missing, not as a parse
    failure. RED now (the parse failure gives the wrong code)."""
    sql = re.sub(r"WHERE [^\n]+\n", "", TSQL_FABRIC.format(top="TOP (10) "))
    _refused(sql, [], "tsql", _policies([IN12]))


# Params with 10 entries: the grant values sit at indexes 1, 2, 4 and 10; fillers elsewhere. Placeholders appear in
# non-ascending order (@_2 before @_1, @_10 before @_4).
SPREAD_GRANTS = [IN12, ("site_id", "gte", ["5"])]
SPREAD_DENY = [("region_code", "eq", ["code_9"])]
SPREAD_PARAMS = ["code_1", "code_2", "f3", "code_9", "f5", "f6", "f7", "f8", "f9", "5"]
SPREAD_SQL = (
    "SELECT TOP (10) [events_a].[region_code] AS [k], SUM([events_a].[amount]) AS [m]\n"
    "FROM [wh_a].[events_a] AS [events_a]\n"
    "WHERE ([events_a].[event_id] IN (@_3, @_5, @_6, @_7, @_8, @_9)) "
    "AND ((([events_a].[region_code] IN (@_2, @_1)) OR ([events_a].[site_id] >= @_10))) "
    "AND ([events_a].[region_code] <> @_4 OR [events_a].[region_code] IS NULL)\n"
    "GROUP BY [events_a].[region_code]\nORDER BY 2 DESC")


def _spread_pols():
    return _policies(SPREAD_GRANTS, SPREAD_DENY)


def test_tsql_placeholders_are_read_by_exact_index_out_of_order_and_over_nine():
    """RED now (T-SQL refused). 7A / SEC-3: @_k takes params[k-1]: @_2 before @_1 and @_10 beside @_1 pass when
    each value is at its own index."""
    _check(SPREAD_SQL, SPREAD_PARAMS, "tsql", _spread_pols())


def test_tsql_values_at_the_wrong_index_are_refused():
    """SEC-3: same text, params swapped (grant value "5" at index 1, code_1 at index 10): the value of @_10 is
    wrong, so the predicate is missing. Proves @_10 is not read as @_1."""
    bad = list(SPREAD_PARAMS)
    bad[0], bad[9] = bad[9], bad[0]
    _refused(SPREAD_SQL, bad, "tsql", _spread_pols())


@pytest.mark.parametrize("index", [3, 4])
def test_tsql_deny_value_at_the_wrong_index_is_refused(index):
    """SEC-3: the deny value must be at index 4 (@_4); a changed value there, or code_9 at index 3 only, fails."""
    bad = list(SPREAD_PARAMS)
    bad[3] = "code_8"
    if index == 3:
        bad[3], bad[2] = "f4", "code_9"            # code_9 now at index 3, but the text reads @_4
    _refused(SPREAD_SQL, bad, "tsql", _spread_pols())


@pytest.mark.parametrize("bad", ["@_0", "@_99"])
def test_tsql_placeholder_out_of_range_is_refused(bad):
    """SEC-3: @_0 and @_99 (there are 10 params) are refused (policy_predicate_missing), never wrapped around."""
    _refused(SPREAD_SQL.replace("@_10", bad), SPREAD_PARAMS, "tsql", _spread_pols())


def test_tsql_same_placeholder_used_twice():
    """RED now (T-SQL refused). @_1 may be used twice: both uses read params[0]."""
    pols = _policies([("site_id", "gte", ["5"]), ("site_id", "lte", ["5"])])
    sql = ("SELECT TOP (10) [events_a].[site_id] AS [k]\nFROM [wh_a].[events_a] AS [events_a]\n"
           "WHERE (([events_a].[site_id] >= @_1) OR ([events_a].[site_id] <= @_1))\nGROUP BY [events_a].[site_id]")
    _check(sql, ["5"], "tsql", pols)
    _refused(sql, ["6"], "tsql", pols)


def test_bind_gateway_form_agrees_with_the_index_sql_checks_uses():
    """Already green on 3b code: bind.gateway_form already maps @_k to params[k-1], in text order. Pinned here so
    sql_checks and bind cannot drift: the expanded list equals params[k-1] for each @_k in text order."""
    order = [int(n) for n in re.findall(r"@_(\d+)", SPREAD_SQL)]
    text, expanded = bind.gateway_form(SPREAD_SQL, SPREAD_PARAMS, "tsql")
    assert text.count("?") == len(order) and "@_" not in text
    assert expanded == [SPREAD_PARAMS[k - 1] for k in order]
    assert order[:2] == [3, 5] and 10 in order and order.index(2) < order.index(1)


# ================================================================ reversed between fails closed
def _between_sql(dialect, op_pair, deny=False):
    """Cube text for one between grant (c >= a AND c <= b) or one between deny (c < a OR c > b OR c IS NULL)
    on events_a.date_a, params in declared order. The text is what Cube would write for these very values."""
    e, c = _q(dialect, "events_a"), _q(dialect, "date_a")
    if deny:
        where = (f"({e}.{_q(dialect, 'region_code')} IN ({_ph(dialect, 1)}, {_ph(dialect, 2)})) AND "
                 f"({e}.{c} < {_ph(dialect, 3)} OR {e}.{c} > {_ph(dialect, 4)} OR {e}.{c} IS NULL)")
        params = ["code_1", "code_2", *op_pair]
    else:
        where = f"({e}.{c} >= {_ph(dialect, 1)} AND {e}.{c} <= {_ph(dialect, 2)})"
        params = list(op_pair)
    top = "TOP (10) " if dialect == "tsql" else ""
    sql = (f"SELECT {top}{e}.{c} AS k, SUM({e}.{_q(dialect, 'amount')}) AS m FROM {_tbl(dialect)} AS {e} "
           f"WHERE {where} GROUP BY {e}.{c}")
    return sql, params


@pytest.mark.parametrize("dialect", DIALECTS)
def test_numeric_between_9_10_is_not_reversed_and_passes(dialect):
    """Numeric Integer column: ("9", "10") is in order numerically (string order would call it reversed).
    Postgres: already green on 3b code (no order check yet); T-SQL: RED now. Must stay green after the change."""
    pols = _policies([("site_id", "between", ["9", "10"])])
    e, c = _q(dialect, "events_a"), _q(dialect, "site_id")
    top = "TOP (10) " if dialect == "tsql" else ""
    sql = (f"SELECT {top}{e}.{c} AS k FROM {_tbl(dialect)} AS {e} "
           f"WHERE ({e}.{c} >= {_ph(dialect, 1)} AND {e}.{c} <= {_ph(dialect, 2)}) GROUP BY {e}.{c}")
    _check(sql, ["9", "10"], dialect, pols)


def test_numeric_between_reversed_10_9_is_refused_at_view_policies():
    """Integer column: ("10", "9") is reversed numerically (string order would call it ordered). Refused where
    the policy is built: rls.view_policies raises RlsRefusal (any code). RED now (no order check)."""
    with pytest.raises(rls.RlsRefusal):
        _policies([("site_id", "between", ["10", "9"])])


def test_numeric_between_in_order_9_10_is_accepted_by_view_policies():
    """Already green on 3b code: the in-order numeric pair builds a policy with (low, high) kept as declared.
    Guards against a string-order implementation (which would call "9","10" reversed)."""
    pols = _policies([("site_id", "between", ["9", "10"])])
    assert pols["events_a"].grants[0].values == ("9", "10")


@pytest.mark.parametrize("pair", [("2025-03-01", "2025-01-01")])
def test_date_between_reversed_is_refused_at_view_policies(pair):
    """Date column: low > high refused by rls.view_policies (RlsRefusal, any code). RED now."""
    with pytest.raises(rls.RlsRefusal):
        _policies([("date_a", "between", list(pair))])


def test_numeric_between_deny_reversed_is_refused_at_view_policies():
    """A reversed between DENY (10, 9 on Integer) is refused too, never dropped or inverted. RED now."""
    with pytest.raises(rls.RlsRefusal):
        _policies([IN12], [("site_id", "between", ["10", "9"])])


def test_date_between_deny_in_order_is_accepted():
    """Already green on 3b code: an in-order date between deny builds (regression guard for the new check)."""
    pols = _policies([IN12], [("date_a", "between", ["2025-01-01", "2025-03-01"])])
    assert pols["events_a"].denies[0].values == ("2025-01-01", "2025-03-01")


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("deny", [False, True])
def test_check_policy_sql_refuses_a_reversed_date_between(dialect, deny):
    """check_policy_sql refuses a handed-in policy with a reversed between (grant or deny) with code
    "between_reversed", even when the SQL text matches the policy value for value. RED now (it passes, or for
    T-SQL fails with a parse error). Date column: ISO text order = date order, so no manifest is needed here."""
    reversed_pair = ("2025-03-01", "2025-01-01")
    p = rls.RowPredicate("events_a", "date_a", "between", reversed_pair)
    if deny:
        pols = {"events_a": rls.DatasetPolicy("events_a", "GRANTS", _policies([IN12])["events_a"].grants, (p,))}
    else:
        pols = {"events_a": rls.DatasetPolicy("events_a", "GRANTS", (p,), ())}
    sql, params = _between_sql(dialect, reversed_pair, deny=deny)
    _refused(sql, params, dialect, pols, code="between_reversed")


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("deny", [False, True])
def test_check_policy_sql_accepts_an_ordered_date_between(dialect, deny):
    """Same text shapes with the ordered pair pass: Postgres already green on 3b code; T-SQL RED now. Proves the
    refusal above is the order, not the text."""
    ordered = ("2025-01-01", "2025-03-01")
    p = rls.RowPredicate("events_a", "date_a", "between", ordered)
    if deny:
        pols = {"events_a": rls.DatasetPolicy("events_a", "GRANTS", _policies([IN12])["events_a"].grants, (p,))}
    else:
        pols = {"events_a": rls.DatasetPolicy("events_a", "GRANTS", (p,), ())}
    sql, params = _between_sql(dialect, ordered, deny=deny)
    _check(sql, params, dialect, pols)


# ================================================================ policy keeps the between order
@pytest.mark.parametrize("declared", [["5", "10"], ["9", "10"], ["2", "30"]])
def test_policy_predicate_exposes_the_declared_between_order(declared):
    """policy.Predicate keeps `ordered_values` for a between grant: the declared (low, high) tuple (not the sorted
    or set order). RED now: Predicate has only the frozenset `values`."""
    info = policy.get_model(_doc([("site_id", "between", declared)]))
    acc = policy.resolve(info, USER, "view_a", "events_a")
    (pred,) = acc.predicates
    assert pred.op == "between"
    assert pred.ordered_values == tuple(declared)
    assert pred.values == frozenset(declared)


def test_rls_no_longer_rebuilds_the_between_order():
    """Source-text check (acceptable here): rls.py must not rebuild the order from the source grants any more.
    RED now: rls.py holds `_between_orders` and calls `policy._eligible`."""
    src = (Path(rls.__file__)).read_text(encoding="utf-8")
    assert "_between_orders" not in src
    assert "policy._eligible" not in src


def test_rls_between_grant_keeps_low_high_order():
    """Already green on 3b code (behaviour guard for the refactor): the RowPredicate of a between grant carries
    (low, high) as declared."""
    pols = _policies([("site_id", "between", ["5", "10"])])
    assert pols["events_a"].grants[0].values == ("5", "10")


# ================================================================ stitched SQL (Form C) SEC-3

def _pols():
    return _policies([IN12])


def _side(dialect, first, with_pred=True, nested=False):
    """One side CTE body reading events_a: its placeholders are first and first+1."""
    e = _q(dialect, "events_a")
    rc, amt = _q(dialect, "region_code"), _q(dialect, "amount")
    where = f" WHERE ({e}.{rc} IN ({_ph(dialect, first)}, {_ph(dialect, first + 1)}))" if with_pred else ""
    top = "TOP (1000) " if dialect == "tsql" else ""
    order = " ORDER BY 2 DESC" if dialect == "tsql" else ""
    if nested:
        inner = f"SELECT {e}.{rc} AS k, {e}.{amt} AS m FROM {_tbl(dialect)} AS {e}"
        return (f"SELECT {top}x.k AS k, SUM(x.m) AS m FROM ({inner}) AS x GROUP BY x.k{order}")
    return (f"SELECT {top}{e}.{rc} AS k, SUM({e}.{amt}) AS m FROM {_tbl(dialect)} AS {e}{where} "
            f"GROUP BY {e}.{rc}{order}")


def _stitched(dialect, b_pred=True, b_nested=False, u_direct=False, stitched_direct=False):
    e = _q(dialect, "events_a")
    a = _side(dialect, 1)
    b = _side(dialect, 3, with_pred=b_pred, nested=b_nested)
    second = (f"SELECT {e}.{_q(dialect, 'region_code')}, NULL, 1, 0, 1 FROM {_tbl(dialect)} AS {e}"
              if u_direct else "SELECT k, NULL, m, 0, 1 FROM b")
    extra = f" CROSS JOIN {_tbl(dialect)} AS {e}" if stitched_direct else ""
    dec = "CAST(NULL AS DECIMAL(18, 2))"
    sql = (f"WITH a AS ({a}), b AS ({b}), "
           f"u AS (SELECT k, m AS m_a, {dec} AS m_b, 1 AS in_a, 0 AS in_b FROM a UNION ALL {second}), "
           "stitched AS (SELECT u.k AS k, MAX(m_a) AS m_a, MAX(m_b) AS m_b, MAX(in_a) AS in_a, MAX(in_b) AS in_b "
           f"FROM u{extra} GROUP BY u.k) "
           "SELECT k, m_a, m_b, in_a, in_b FROM stitched")
    return sql, ["code_1", "code_2", "code_1", "code_2"]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_stitched_form_c_with_both_predicates_passes(dialect):
    """Form C SEC-3 (14.3 / SEC-3): a, b with the predicate, u and stitched over them: passes. Postgres: already
    green on 3b code (3b checks the same shape); T-SQL: RED now (@_n refused). The second side's placeholders are
    @_3, @_4."""
    _check(*_stitched(dialect), dialect, _pols())


@pytest.mark.parametrize("dialect", DIALECTS)
def test_stitched_predicate_missing_in_side_b_only_is_refused(dialect):
    """Form C SEC-3: b has no predicate: refused policy_predicate_missing, scope cte:b. Postgres: already green
    on 3b code; T-SQL: RED now (wrong code, parse failure)."""
    e = _refused(*_stitched(dialect, b_pred=False), dialect, _pols())
    assert "cte:b" in str(e.detail)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_stitched_governed_table_read_directly_in_u_is_refused(dialect):
    """Form C SEC-3: u (the UNION ALL stitch CTE) reads the governed table itself, no predicate: refused.
    Postgres already green on 3b code; T-SQL RED now."""
    _refused(*_stitched(dialect, u_direct=True), dialect, _pols())


@pytest.mark.parametrize("dialect", DIALECTS)
def test_stitched_governed_table_read_directly_in_stitched_is_refused(dialect):
    """Form C SEC-3: `stitched` joins the governed table directly, no predicate: refused. Postgres already green
    on 3b code; T-SQL RED now."""
    _refused(*_stitched(dialect, stitched_direct=True), dialect, _pols())


@pytest.mark.parametrize("dialect", DIALECTS)
def test_stitched_side_reading_through_a_nested_subquery_without_predicate_is_refused(dialect):
    """Form C SEC-3: side b reads the governed table in a nested subquery that has no predicate (the outer select
    reads only the derived table x): refused. Postgres already green on 3b code; T-SQL RED now."""
    _refused(*_stitched(dialect, b_nested=True), dialect, _pols())
