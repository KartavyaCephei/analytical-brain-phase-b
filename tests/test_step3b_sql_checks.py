"""Step 3b: sql_checks.py, the SEC-3 AST check (spec SEC-3, §16 amendment 7 condition 5).

The SQL is compiled by a real Cube 1.7.42 server (`POST /cubejs-api/v1/sql`, compile only: the server gets a
dummy DSN and never connects). The filters come from rls.security_context, so this file also proves that the
checker accepts exactly what Cube renders for rls.py's filters. The refusal cases mutate that real text.
"""
from __future__ import annotations

import re

import pytest
import yaml

from phase_b.contracts.user import UserContext
from phase_b.engine import rls
from phase_b.engine.sql_checks import SqlCheckRefusal, check_policy_sql
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h
from tests.gate_engine import cube_model
from tests.gate_engine import gate_common as gc

T = "t_test"
TABLES = {"events_a": "wh_a.events_a", "segments_a": "wh_a.segments_a", "sites_a": "wh_a.sites_a",
          "event_items_a": "wh_a.event_items_a"}
DUMMY_DSN = "host=127.0.0.1 port=1 dbname=none user=none password=none"


# ---------------------------------------------------------------- model, policy and Cube
def _doc() -> dict:
    """F-α with role_a: grants region_code IN (code_1, code_2) OR site_id >= 5; deny region_code = code_9."""
    doc = h.clone(h.read_doc(FIXTURES / "alpha" / "model.yaml"))
    t = h.tenant(doc)
    t["row_grants"].append({"role": "role_a", "dataset": {"parts": ["wh_a", "events_a"]}, "column": "site_id",
                            "op": "gte", "value_source": "literal", "values": ["5"]})
    t["roles"][0]["deny_rules"] = [{"role": "role_a", "dataset": {"parts": ["wh_a", "events_a"]},
                                    "column": "region_code", "op": "eq", "value_source": "literal",
                                    "values": ["code_9"]}]
    return doc


def _cube_yaml(doc: dict) -> str:
    """The gate translator plus one hidden rls__<dataset>__<column> dimension per governed column (the 3b layout)."""
    model = yaml.safe_load(cube_model.to_cube_yaml(doc)[0])
    t = h.tenant(doc)
    governed = {(g["dataset"]["parts"][-1], g["column"])
                for g in [*t["row_grants"], *(d for r in t["roles"] for d in r.get("deny_rules", []))]}
    for ds, col in sorted(governed):
        cube = next(c for c in model["cubes"] if c["name"] == ds)
        cube["dimensions"].append({"name": rls.rls_member_name(ds, col), "sql": "{CUBE}." + col,
                                   "type": "string", "public": False})
        for v in model["views"]:
            for inc in v["cubes"]:
                if inc["join_path"].split(".")[-1] == ds:
                    inc["includes"].append(rls.rls_member_name(ds, col))
    return yaml.safe_dump(model, sort_keys=False)


USER = UserContext(tenant_id=T, user_id="u1", roles=["role_a"])
QUERIES = {
    "plain": {"measures": ["view_a.measure_a"], "dimensions": ["view_a.region_code"], "limit": 10},
    "fanout": {"measures": ["view_a.measure_a", "view_a.measure_c"], "dimensions": ["view_a.seg_name"],
               "limit": 10},
    "time": {"measures": ["view_a.measure_c"], "timeDimensions": [{"dimension": "view_a.date_a",
             "granularity": "month", "dateRange": ["2024-01-01", "2024-12-31"]}], "limit": 10},
}


@pytest.fixture(scope="module")
def world():
    doc = _doc()
    policies = rls.view_policies(doc, USER, "view_a", T)
    filters = rls.security_context(doc, USER, ["view_a"], T, 1)["views"]["view_a"]["filters"]
    gc.LOG_DIR.mkdir(parents=True, exist_ok=True)
    srv = gc.CubeServer("step3b_sqlchecks", _cube_yaml(doc), DUMMY_DSN)
    try:
        tok = gc.jwt_hs256({"tenant_id": T, "model_version": "1"}, srv.secret)
        out = {}
        for name, q in QUERIES.items():
            r = srv.sql(tok, {**q, "filters": filters})
            assert r["ok"], r
            out[name] = (r["sql"], r["params"])
    finally:
        srv.stop()
    return {"policies": policies, "sql": out}


def _check(world, sql, params):
    check_policy_sql(sql, params, "postgres", world["policies"], TABLES)


def _refused(world, sql, params, code="policy_predicate_missing"):
    with pytest.raises(SqlCheckRefusal) as e:
        _check(world, sql, params)
    assert e.value.code == code, e.value.detail
    return e.value


def _where(sql: str) -> str:
    """The text of the (single) WHERE condition line of a plain Cube query."""
    m = re.search(r"\nWHERE (.+)\n", sql)
    assert m, sql
    return m.group(1)


# ---------------------------------------------------------------- what Cube emits (evidence for the report)
def test_cube_renders_the_policy_as_expected(world):
    sql, params = world["sql"]["plain"]
    assert _where(sql) == ('(("events_a".region_code IN ($1, $2)) OR ("events_a".site_id >= $3)) AND '
                           '("events_a".region_code <> $4 OR "events_a".region_code IS NULL)')
    assert params == ["code_1", "code_2", "5", "code_9"]


# ---------------------------------------------------------------- must pass
@pytest.mark.parametrize("name", list(QUERIES))
def test_real_cube_sql_passes(world, name):
    _check(world, *world["sql"][name])


def test_gateway_positional_form_passes(world):
    sql, params = world["sql"]["plain"]
    _check(world, re.sub(r"\$\d+", "%s", sql), params)


def _side(sql: str) -> str:
    return re.sub(r"\s*ORDER BY[^\n]*\n\s*LIMIT \d+\s*$", "", sql.strip())


def _compare(world, drop_where_in_b: bool = False) -> tuple[str, list]:
    """A Form C compare (Step 3c shape): side CTEs a and b, stitch CTEs u and stitched over them."""
    sql, params = world["sql"]["plain"]
    a = _side(sql)
    b = gc.shift_params(a, len(params))
    if drop_where_in_b:
        b = re.sub(r"\nWHERE [^\n]+", "", b)
    stitched = (
        f"WITH a AS ({a}),\nb AS ({b}),\n"
        "u AS (SELECT view_a__region_code AS k, view_a__measure_a AS m_a, CAST(NULL AS NUMERIC) AS m_b, "
        "1 AS in_a, 0 AS in_b FROM a UNION ALL SELECT view_a__region_code, CAST(NULL AS NUMERIC), "
        "view_a__measure_a, 0, 1 FROM b),\n"
        "stitched AS (SELECT k, MAX(m_a) AS m_a, MAX(m_b) AS m_b, MAX(in_a) AS in_a, MAX(in_b) AS in_b "
        "FROM u GROUP BY k)\nSELECT k, m_a, m_b, in_a, in_b FROM stitched")
    return stitched, params + params


def test_stitch_ctes_u_and_stitched_over_a_and_b_pass(world):
    _check(world, *_compare(world))


def test_no_policy_needs_no_predicate(world):
    sql, _ = world["sql"]["plain"]
    bare = sql.replace("\nWHERE " + _where(sql), "")
    pols = rls.view_policies(_doc(), UserContext(tenant_id=T, user_id="u2", roles=["role_all"]), "view_a", T)
    assert not pols["events_a"].grants and not pols["events_a"].denies
    check_policy_sql(bare, [], "postgres", pols, TABLES)


# ---------------------------------------------------------------- every grant and deny form, through real Cube
def _g(col, op, values):
    return {"role": "role_a", "dataset": {"parts": ["wh_a", "events_a"]}, "column": col, "op": op,
            "value_source": "literal", "values": values}


IN12 = ("region_code", "in", ["code_1", "code_2"])
VARIANTS = {
    "grant_neq": ([("region_code", "neq", ["code_1"])], []),
    "grant_not_in": ([("region_code", "not_in", ["code_1", "code_2"])], []),
    "grant_lte": ([("site_id", "lte", ["9"])], []),
    "grant_between": ([("site_id", "between", ["5", "10"])], []),
    "grant_between_or_in": ([("site_id", "between", ["5", "10"]), IN12], []),
    "grant_three_or": ([IN12, ("region_code", "neq", ["code_3"]), ("site_id", "gte", ["5"])], []),
    "deny_in": ([IN12], [("region_code", "in", ["code_8", "code_9"])]),
    "deny_neq": ([IN12], [("region_code", "neq", ["code_1"])]),
    "deny_not_in": ([IN12], [("region_code", "not_in", ["code_1", "code_2"])]),
    "deny_gte": ([IN12], [("site_id", "gte", ["5"])]),
    "deny_lte": ([IN12], [("site_id", "lte", ["5"])]),
    "deny_between": ([IN12], [("site_id", "between", ["5", "10"])]),
    "two_denies": ([IN12], [("site_id", "between", ["5", "10"]), ("region_code", "eq", ["code_9"])]),
}


@pytest.fixture(scope="module")
def variants():
    """Each variant: role_a's grants and denies replaced; compiled by one Cube server (same rls dimensions)."""
    out = {}
    srv = gc.CubeServer("step3b_variants", _cube_yaml(_doc()), DUMMY_DSN)
    try:
        tok = gc.jwt_hs256({"tenant_id": T, "model_version": "1"}, srv.secret)
        for name, (grants, denies) in VARIANTS.items():
            doc = _doc()
            h.tenant(doc)["row_grants"] = [_g(*x) for x in grants]
            h.tenant(doc)["roles"][0]["deny_rules"] = [_g(*x) for x in denies]
            pols = rls.view_policies(doc, USER, "view_a", T)
            filters = rls.security_context(doc, USER, ["view_a"], T, 1)["views"]["view_a"]["filters"]
            r = srv.sql(tok, {**QUERIES["plain"], "filters": filters})
            assert r["ok"], (name, r)
            out[name] = (pols, r["sql"], r["params"])
    finally:
        srv.stop()
    return out


@pytest.mark.parametrize("name", list(VARIANTS))
def test_every_policy_form_compiled_by_cube_passes_and_a_changed_value_is_refused(variants, name):
    pols, sql, params = variants[name]
    check_policy_sql(sql, params, "postgres", pols, TABLES)
    for i in range(len(params)):
        bad = list(params)
        bad[i] = "zz_changed"
        with pytest.raises(SqlCheckRefusal) as e:
            check_policy_sql(sql, bad, "postgres", pols, TABLES)
        assert e.value.code == "policy_predicate_missing", (name, i, sql)


NEQ_GRANT = ('(("events_a".region_code <> $1 OR "events_a".region_code IS NULL) '
             'AND ("events_a".region_code IS NOT NULL))')


@pytest.mark.parametrize("name", ["grant_neq", "grant_not_in"])
def test_neq_grant_sql_excludes_null_rows(variants, name):
    """Cube's SQL for a neq / not_in grant: (c <> $1 OR c IS NULL) AND (c IS NOT NULL), so no NULL row."""
    _, sql, _ = variants[name]
    expect = NEQ_GRANT if name == "grant_neq" else NEQ_GRANT.replace("<> $1", "NOT IN ($1, $2)")
    assert _where(sql) == expect


def test_neq_grant_without_is_not_null_is_refused(variants):
    pols, sql, params = variants["grant_neq"]
    assert ' AND ("events_a".region_code IS NOT NULL)' in sql
    bad = sql.replace(' AND ("events_a".region_code IS NOT NULL)', "")
    with pytest.raises(SqlCheckRefusal):
        check_policy_sql(bad, params, "postgres", pols, TABLES)
    # inside an OR of grants: the neq AND-group must stay whole
    pols, sql, params = variants["grant_three_or"]
    assert ' AND ("events_a".region_code IS NOT NULL)' in sql
    with pytest.raises(SqlCheckRefusal):
        check_policy_sql(sql.replace(' AND ("events_a".region_code IS NOT NULL)', ""), params, "postgres",
                         pols, TABLES)


def test_is_not_null_never_stands_for_is_null(world):
    """sqlglot parses `c IS NOT NULL` as Is(negate=True): a deny's NULL branch must not accept it."""
    sql, params = world["sql"]["plain"]
    assert '"events_a".region_code IS NULL)' in sql
    _refused(world, sql.replace('"events_a".region_code IS NULL)', '"events_a".region_code IS NOT NULL)'),
             params)


def test_a_multi_value_range_filter_cannot_be_checked(world):
    sql, params = world["sql"]["plain"]
    pol = world["policies"]["events_a"]
    two = rls.DatasetPolicy("events_a", "GRANTS",
                            (rls.RowPredicate("events_a", "site_id", "gte", ("10", "9")),), ())
    with pytest.raises(SqlCheckRefusal) as e:
        check_policy_sql(sql, params, "postgres", {**world["policies"], "events_a": two}, TABLES)
    assert e.value.code == "policy_predicate_missing" and pol.grants


# ---------------------------------------------------------------- must refuse
def test_predicate_moved_into_on_is_refused(world):
    sql, params = world["sql"]["plain"]
    cond = _where(sql)
    moved = sql.replace('FROM  wh_a.events_a  AS "events_a"\nWHERE ' + cond,
                        'FROM wh_a.segments_a AS "segments_a"\nJOIN wh_a.events_a AS "events_a" '
                        'ON "events_a".seg_id = "segments_a".seg_id AND ' + cond)
    assert moved != sql
    _refused(world, moved, params)


def test_predicate_moved_into_having_is_refused(world):
    sql, params = world["sql"]["plain"]
    cond = _where(sql)
    moved = sql.replace("\nWHERE " + cond, "").replace("GROUP BY 1", "GROUP BY 1 HAVING " + cond)
    _refused(world, moved, params)


def test_wrong_alias_is_refused(world):
    sql, params = world["sql"]["plain"]
    _refused(world, sql.replace('AS "events_a"', 'AS "ev"'), params)


def test_second_unfiltered_alias_of_the_governed_table_is_refused(world):
    sql, params = world["sql"]["plain"]
    _refused(world, sql.replace('AS "events_a"', 'AS "events_a" CROSS JOIN wh_a.events_a AS "ev2"'), params)


def test_unqualified_governed_table_is_still_governed(world):
    sql, params = world["sql"]["plain"]
    _refused(world, sql.replace('AS "events_a"', 'AS "events_a" CROSS JOIN events_a AS "ev2"'), params)


@pytest.mark.parametrize("i, value", [(0, "code_3"), (2, "4"), (3, "code_8")])
def test_wrong_bound_value_is_refused(world, i, value):
    sql, params = world["sql"]["plain"]
    bad = list(params)
    bad[i] = value
    _refused(world, sql, bad)


def test_extra_value_in_the_grant_list_is_refused(world):
    sql, params = world["sql"]["plain"]
    _refused(world, sql.replace("IN ($1, $2)", "IN ($1, $2, $5)"), params + ["code_7"])


def test_params_in_the_wrong_order_are_refused_in_the_positional_form(world):
    sql, params = world["sql"]["plain"]
    _refused(world, re.sub(r"\$\d+", "%s", sql), [params[3], *params[1:3], params[0]])


def test_parameter_number_out_of_range_is_refused(world):
    sql, params = world["sql"]["plain"]
    _refused(world, sql, params[:3])


@pytest.mark.parametrize("col", ["x_region_code", "region_code_x"])
def test_substring_look_alike_column_is_refused(world, col):
    sql, params = world["sql"]["plain"]
    _refused(world, sql.replace('"events_a".region_code IN', f'"events_a".{col} IN'), params)


def test_constant_comparison_does_not_satisfy_a_predicate(world):
    sql, params = world["sql"]["plain"]
    _refused(world, sql.replace('"events_a".region_code IN ($1, $2)', "$1 IN ($1, $2)"), params)
    _refused(world, sql.replace('"events_a".site_id >= $3', "'5' >= $3"), params)


def test_predicate_inside_an_or_with_a_tautology_is_refused(world):
    sql, params = world["sql"]["plain"]
    cond = _where(sql)
    _refused(world, sql.replace(cond, f"({cond}) OR ('a' = 'a')"), params)
    grants = '(("events_a".region_code IN ($1, $2)) OR ("events_a".site_id >= $3))'
    _refused(world, sql.replace(grants, grants[:-1] + " OR ('a' = 'a'))"), params)
    deny = '("events_a".region_code <> $4 OR "events_a".region_code IS NULL)'
    _refused(world, sql.replace(deny, deny[:-1] + " OR 1 = 1)"), params)


def test_deny_without_the_null_branch_or_negated_is_refused(world):
    sql, params = world["sql"]["plain"]
    _refused(world, sql.replace(' OR "events_a".region_code IS NULL', ""), params)
    _refused(world, sql.replace("WHERE ", "WHERE NOT "), params)


def test_missing_predicate_in_one_of_two_compare_ctes_is_refused(world):
    e = _refused(world, *_compare(world, drop_where_in_b=True))
    assert "b" in str(e.detail)


def test_missing_predicate_in_one_cube_cte_is_refused(world):
    sql, params = world["sql"]["fanout"]
    parts = sql.split("cte_1 AS (")
    assert len(parts) == 2
    _refused(world, parts[0] + "cte_1 AS (" + re.sub(r"\n\s*WHERE [^\n]+", "", parts[1], count=1), params)


def test_governed_subquery_without_the_predicate_is_refused(world):
    sql, params = world["sql"]["plain"]
    cond = _where(sql)
    _refused(world, sql.replace(cond, cond + ' AND "events_a".event_id IN (SELECT event_id FROM wh_a.events_a)'),
             params)


def test_governed_derived_table_without_the_predicate_is_refused(world):
    sql, params = world["sql"]["plain"]
    _refused(world, sql.replace('wh_a.events_a  AS "events_a"', '(SELECT * FROM wh_a.events_a) AS "events_a"'),
             params)


def test_a_dataset_without_a_policy_entry_is_refused(world):
    sql, params = world["sql"]["plain"]
    pols = {k: v for k, v in world["policies"].items() if k != "events_a"}
    with pytest.raises(SqlCheckRefusal) as e:
        check_policy_sql(sql, params, "postgres", pols, TABLES)
    assert e.value.code == "policy_predicate_missing"


@pytest.mark.parametrize("sql", ["SELECT FROM WHERE (", "SELECT 1; SELECT 2", ""])
def test_parse_failure_is_refused(world, sql):
    _refused(world, sql, [], code="sql_check_parse_failed")


def test_mixed_parameter_styles_are_refused(world):
    sql, params = world["sql"]["plain"]
    _refused(world, sql.replace("$1", "%s", 1), params, code="sql_check_parse_failed")
