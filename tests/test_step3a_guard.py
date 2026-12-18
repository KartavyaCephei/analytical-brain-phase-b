"""Step 3a: the gateway guard (SEC-1). Text only, no database. Synthetic names only."""
from __future__ import annotations

import pytest

from phase_b.gateway.guard import GatewayRefusal, add_row_limit, check
from phase_b.s1 import runner as r

N = 5


def _limited(sql: str, dialect: str) -> str:
    check(sql, dialect)
    return add_row_limit(sql, dialect, N)


def _refused(fn, code: str):
    with pytest.raises(GatewayRefusal) as exc:
        fn()
    assert exc.value.code == code
    return exc.value


# ---------- the limit is a text insertion ----------
def test_tsql_function_text_is_unchanged_only_top_is_inserted():
    sql = "SELECT APPROX_COUNT_DISTINCT(x) AS n FROM wh.t"
    assert _limited(sql, "tsql") == "SELECT TOP (5) APPROX_COUNT_DISTINCT(x) AS n FROM wh.t"


def test_tsql_distinct_gets_top_after_distinct():
    assert _limited("SELECT DISTINCT a FROM t", "tsql") == "SELECT DISTINCT TOP (5) a FROM t"


def test_tsql_cte_limit_is_on_the_final_select_only():
    sql = "WITH c AS (SELECT a FROM t) SELECT a FROM c"
    assert _limited(sql, "tsql") == "WITH c AS (SELECT a FROM t) SELECT TOP (5) a FROM c"


def test_postgres_cte_limit_is_appended_after_the_final_select():
    sql = "WITH c AS (SELECT a FROM t) SELECT a FROM c ORDER BY a"
    assert _limited(sql, "postgres") == sql + " LIMIT 5"


def test_postgres_trailing_semicolon_is_stripped_before_the_limit():
    assert _limited("SELECT a FROM t;  ", "postgres") == "SELECT a FROM t LIMIT 5"


def test_placeholders_are_kept():
    assert _limited("SELECT a FROM t WHERE b = %s", "postgres") == \
        "SELECT a FROM t WHERE b = %s LIMIT 5"
    assert _limited("SELECT a FROM t WHERE b = %(seg)s", "postgres") == \
        "SELECT a FROM t WHERE b = %(seg)s LIMIT 5"
    assert _limited("SELECT a FROM t WHERE b = ?", "tsql") == \
        "SELECT TOP (5) a FROM t WHERE b = ?"


def test_set_operation_without_order_by_is_limited():
    sql = "SELECT a FROM t UNION SELECT a FROM u"
    assert _limited(sql, "tsql") == f"SELECT TOP (5) * FROM ({sql}) AS _limited"
    assert _limited(sql, "postgres") == sql + " LIMIT 5"


@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
@pytest.mark.parametrize("op", ["UNION", "UNION ALL", "INTERSECT", "EXCEPT"])
def test_set_operation_with_order_by_is_refused(dialect, op):
    sql = f"SELECT a FROM t {op} SELECT a FROM u ORDER BY a"
    check(sql, dialect)
    _refused(lambda: add_row_limit(sql, dialect, N), "set_operation_order_by")


def test_existing_outer_limit_is_capped_by_a_wrapper():
    assert _limited("SELECT TOP (50) a FROM t", "tsql") == \
        "SELECT TOP (5) * FROM (SELECT TOP (50) a FROM t) AS _limited"
    assert _limited("SELECT a FROM t LIMIT 50", "postgres") == \
        "SELECT * FROM (SELECT a FROM t LIMIT 50) AS _limited LIMIT 5"
    assert _limited("SELECT a FROM t ORDER BY a OFFSET 2", "postgres") == \
        "SELECT * FROM (SELECT a FROM t ORDER BY a OFFSET 2) AS _limited LIMIT 5"
    assert _limited("SELECT a FROM t ORDER BY a OFFSET 2 ROWS FETCH NEXT 9 ROWS ONLY", "tsql") \
        .startswith("SELECT TOP (5) * FROM (SELECT a FROM t ORDER BY a OFFSET 2")


def test_set_operation_with_its_own_limit_is_wrapped():
    assert _limited("SELECT a FROM t UNION SELECT a FROM u LIMIT 3", "postgres") == \
        "SELECT * FROM (SELECT a FROM t UNION SELECT a FROM u LIMIT 3) AS _limited LIMIT 5"


def test_tsql_cte_with_an_existing_limit_cannot_be_wrapped():
    sql = "WITH c AS (SELECT a FROM t) SELECT TOP (50) a FROM c"
    _refused(lambda: add_row_limit(sql, "tsql", N), "limit_not_applicable")


def test_parenthesised_root_is_wrapped():
    assert _limited("(SELECT a FROM t)", "postgres") == \
        "SELECT * FROM ((SELECT a FROM t)) AS _limited LIMIT 5"


def test_select_word_inside_a_string_or_name_does_not_move_the_limit():
    sql = "SELECT 'x select y' AS s, [select] FROM t"
    assert _limited(sql, "tsql") == "SELECT TOP (5) 'x select y' AS s, [select] FROM t"


# ---------- refusals ----------
@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
@pytest.mark.parametrize("sql", ["", "   \n"])
def test_empty_sql_is_refused(dialect, sql):
    _refused(lambda: check(sql, dialect), "empty_sql")


@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
@pytest.mark.parametrize("sql", [
    "SELECT a FROM t -- note", "SELECT a FROM t /* note */", "SELECT a /* x */ FROM t",
])
def test_comments_are_refused(dialect, sql):
    _refused(lambda: check(sql, dialect), "comment_not_allowed")


@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
@pytest.mark.parametrize("sql", [
    "DELETE FROM t", "SELECT a INTO u FROM t", "SELECT 1; SELECT 2", "UPDATE t SET a = 1",
])
def test_non_select_is_refused(dialect, sql):
    assert _refused(lambda: check(sql, dialect), "not_read_only")


@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
def test_unparseable_sql_is_refused(dialect):
    _refused(lambda: check("SELECT FROM WHERE (", dialect), "sql_parse_failed")


def test_unknown_dialect_is_refused():
    with pytest.raises(ValueError):
        check("SELECT 1", "mysql")


def _names() -> list[str]:
    out = []
    for p in sorted(set(r._FORBIDDEN_PREFIXES) | set(r._TSQL_FORBIDDEN_PREFIXES)):
        out.append(p + "x" if p.endswith("_") else p)
    out += [f"x{s}" for s in r._FORBIDDEN_SUFFIXES]
    out += ["nextval", "setval", "pg_notify", "txid_current", "pg_logical_emit_message"]
    return out


@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
@pytest.mark.parametrize("name", _names())
def test_every_denylisted_function_is_refused_on_both_dialects(dialect, name):
    _refused(lambda: check(f"SELECT {name}(1) AS v", dialect), "forbidden_function")


def test_prefix_examples_are_in_the_list():
    names = _names()
    for n in ("pg_sleep", "sp_x", "lo_x", "xp_x", "openrowset", "pg_advisory"):
        assert n in names


def test_next_value_for_is_refused():
    _refused(lambda: check("SELECT NEXT VALUE FOR sch.seq_q AS v", "tsql"), "forbidden_function")


@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
def test_a_plain_aggregate_passes(dialect):
    check("SELECT count(*) AS n, current_setting('x') FROM t"
          if dialect == "postgres" else "SELECT count(*) AS n FROM t", dialect)


# ---------- review fixes R1-R4 ----------
@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
@pytest.mark.parametrize("fn", [
    "pg_stat_reset()", "pg_switch_wal()", "pg_create_restore_point('x')",
    "pg_current_xact_id()", "pg_ls_waldir()",
])
def test_any_pg_function_is_refused(dialect, fn):
    _refused(lambda: check(f"SELECT {fn} AS v", dialect), "forbidden_function")


@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
def test_pg_typeof_and_current_setting_stay_allowed(dialect):
    check("SELECT pg_typeof(1) AS v", dialect)
    check("SELECT current_setting('x') AS v", dialect)


@pytest.mark.parametrize("dialect", ["tsql", "postgres"])
@pytest.mark.parametrize("n", [0, -1, True, "5", 2.0])
def test_row_limit_must_be_a_positive_int(dialect, n):
    with pytest.raises(ValueError):
        add_row_limit("SELECT a FROM t", dialect, n)


def test_tsql_trailing_semicolon_is_stripped():
    assert _limited("SELECT a FROM t;", "tsql") == "SELECT TOP (5) a FROM t"
    assert _limited("SELECT TOP 5 a FROM t;", "tsql") == \
        "SELECT TOP (5) * FROM (SELECT TOP 5 a FROM t) AS _limited"


def test_tsql_wrap_refuses_an_unnamed_projection():
    e = _refused(lambda: add_row_limit("SELECT TOP 5 COUNT(*) FROM t", "tsql", N),
                 "limit_not_applicable")
    assert e.detail == {"reason": "unnamed column"}
    _refused(lambda: add_row_limit("SELECT a, COUNT(*) FROM t UNION SELECT b, c FROM u",
                                   "tsql", N), "limit_not_applicable")


def test_tsql_wrap_allows_named_projections():
    assert _limited("SELECT TOP 5 COUNT(*) AS n FROM t", "tsql") == \
        "SELECT TOP (5) * FROM (SELECT TOP 5 COUNT(*) AS n FROM t) AS _limited"
    assert _limited("SELECT TOP 5 * FROM t", "tsql").startswith("SELECT TOP (5) * FROM (")
    sql = "SELECT a FROM t UNION SELECT COUNT(*) FROM u"
    assert _limited(sql, "tsql") == f"SELECT TOP (5) * FROM ({sql}) AS _limited"
