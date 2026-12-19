"""Step 3b: the Cube engine end to end on the synthetic fixtures (Postgres): RLS in the SQL, NULL rule, tenant
week start, Gate G conditions 1-3, O4(a) cross-user, SEC-9, schema_drift. One Cube process for this module.
Cube only compiles; every data statement is run by the gateway (SEC-12)."""
from __future__ import annotations

import asyncio
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import httpx
import psycopg
import pytest

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.engine import rls
from phase_b.engine.cube import translate
from phase_b.engine.cube.client import CubeCompileError
from phase_b.engine.cube.process import CubeProcess
from phase_b.engine.sql_checks import SqlCheckRefusal, check_policy_sql
from tests.fixtures import helpers as h
from tests.step3b_common import (admin_dsn_of, ctx, doc, engine_for, new_tenant, ref, sort_rows, tables, user)

MEASURE = "events_a.measure_b"            # SUM(qty_a), an integer: exact comparison
GRANT_CODES = ("code_1", "code_2")
RUN = asyncio.run


@pytest.fixture(scope="module")
def proc(fixture_alpha):
    p = CubeProcess(fixture_alpha, statement_log=True).start()
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture(scope="module")
def alpha(proc, pb_db, fixture_alpha):
    """(engine, tenant) for the plain alpha model."""
    eng, runner = engine_for(proc, fixture_alpha, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, doc("alpha"))
    try:
        yield eng, tenant
    finally:
        runner.close()


@pytest.fixture(scope="module")
def beta(proc, pb_db, fixture_beta):
    eng, runner = engine_for(proc, fixture_beta, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, doc("beta"))
    try:
        yield eng, tenant
    finally:
        runner.close()


def _ir(**kw) -> IRv1:
    base = {"view": "view_a", "measures": [MEASURE], "time": TimeRange(kind="all_time")}
    return IRv1(**{**base, **kw})


def _tables(d: dict, view: str) -> dict[str, str]:
    members = {n for n in next(v for v in h.views(d) if v["name"] == view)["datasets"]}
    return {k: v for k, v in tables(d).items() if k in members}


# ---------------------------------------------------------------- grants / deny end to end
def test_grants_rows_equal_the_reference_sql(alpha, fixture_alpha):
    eng, tenant = alpha
    ir = _ir(dimensions=["events_a.region_code"])
    res = RUN(eng.run(ir, user(tenant, "role_a"), ctx(tenant)))
    assert res.status == "ok" and res.columns == ["events_a.region_code", MEASURE]
    expected = ref(fixture_alpha, "SELECT region_code, SUM(qty_a) FROM wh_a.events_a "
                                  "WHERE region_code IN ('code_1','code_2') GROUP BY 1")
    assert sort_rows(res.rows) == sort_rows(expected) and len(expected) == 2


def test_all_rows_role_has_no_row_limit(alpha, fixture_alpha):
    eng, tenant = alpha
    res = RUN(eng.run(_ir(), user(tenant, "role_all"), ctx(tenant)))
    assert res.rows == ref(fixture_alpha, "SELECT SUM(qty_a) FROM wh_a.events_a")


def test_deny_rule_keeps_null_rows_and_removes_the_denied_value(beta, fixture_beta):
    eng, tenant = beta
    ir = IRv1(view="view_c", measures=["ledger_b.measure_g"], dimensions=["ledger_b.zone_b"],
              time=TimeRange(kind="all_time"))
    res = RUN(eng.run(ir, user(tenant, "role_b"), ctx(tenant)))
    assert res.status == "ok"
    expected = ref(fixture_beta, "SELECT zone_b, SUM(value_c) FROM wh_b.ledger_b "
                                 "WHERE zone_b <> 'zone_3' OR zone_b IS NULL GROUP BY 1")
    assert sort_rows(res.rows) == sort_rows(expected)
    assert "zone_3" not in {r[0] for r in res.rows} and None in {r[0] for r in res.rows}


def test_zero_roles_is_refused_and_nothing_runs(alpha, proc):
    eng, tenant = alpha
    before = len(eng.client.requests)
    res = RUN(eng.run(_ir(), user(tenant), ctx(tenant)))
    assert (res.status, res.error_code) == ("policy_denied", "zero_roles")
    assert len(eng.client.requests) == before and res.sql is None


def test_a_missing_tenant_is_refused_never_defaulted(alpha):
    eng, tenant = alpha
    for u, c in ((user("", "role_a"), ctx(tenant)), (user(tenant, "role_a"), ctx("")),
                 (user("other_tenant", "role_a"), ctx(tenant))):
        res = RUN(eng.run(_ir(), u, c))
        assert res.status == "policy_denied" and res.error_code in ("missing_tenant", "tenant_mismatch")


def test_a_query_that_reads_a_second_view_without_its_policy_is_refused_by_the_server(alpha, proc):
    _, tenant = alpha
    sc = {"tenant_id": tenant, "model_version": 1, "views": {"view_a": {"filters": []}}}
    q = {"measures": ["view_a.events_a__measure_b", "view_x.events_a__measure_a"]}
    with pytest.raises(CubeCompileError) as exc:
        from phase_b.engine.cube.client import CubeClient
        CubeClient(proc).sql(q, proc.token(sc))
    assert exc.value.code == "policy_denied" and "view_x" in exc.value.message


def test_a_token_without_a_view_entry_and_a_user_rls_member_are_refused_by_the_server(alpha, proc):
    from phase_b.engine.cube.client import CubeClient
    _, tenant = alpha
    c = CubeClient(proc)
    q = {"measures": ["view_a.events_a__measure_b"]}
    with pytest.raises(CubeCompileError) as exc:
        c.sql(q, proc.token({"tenant_id": tenant, "model_version": 1, "views": {}}))
    assert exc.value.code == "policy_denied"
    sc = {"tenant_id": tenant, "model_version": 1, "views": {"view_a": {"filters": []}}}
    with pytest.raises(CubeCompileError) as exc:
        c.sql({"dimensions": ["view_a.rls__events_a__region_code"]}, proc.token(sc))
    assert exc.value.code == "policy_denied"


# ---------------------------------------------------------------- SEC-3 in a compare wrapper
def _wrap(cq_a, cq_b) -> tuple[str, list]:
    """WITH a AS (...), b AS (...): the second side's $n are shifted."""
    import re

    shift = len(cq_a.cube_params)
    b_sql = re.sub(r"\$(\d+)", lambda m: f"${int(m.group(1)) + shift}", cq_b.cube_sql)
    sql = (f"WITH a AS ({cq_a.cube_sql}), b AS ({b_sql}) "
           f"SELECT a.k, a.m, b.m FROM a FULL OUTER JOIN b ON a.k = b.k")
    return sql, [*cq_a.cube_params, *cq_b.cube_params]


def _side(eng, tenant, usr, seg):
    ir = _ir(dimensions=["segments_a.seg_name"],
             filters=[Filter(member="segments_a.seg_name", op="eq", values=[seg])])
    return eng.compile(ir, usr, ctx(tenant))


def test_the_policy_predicate_is_in_both_ctes_of_a_compare_and_a_side_without_it_fails(alpha):
    eng, tenant = alpha
    d = doc("alpha")
    usr = user(tenant, "role_a")
    pols = rls.view_policies(d, usr, "view_a", tenant)
    a, b = _side(eng, tenant, usr, "segment_1"), _side(eng, tenant, usr, "segment_2")
    sql, params = _wrap(a, b)
    sql = sql.replace("a.k, a.m, b.m", "a.view_a__segments_a__seg_name, 1, 2").replace(
        "a.k = b.k", "a.view_a__segments_a__seg_name = b.view_a__segments_a__seg_name")
    check_policy_sql(sql, params, "postgres", pols, _tables(d, "view_a"))
    # side b compiled for an all_rows user: its CTE carries no policy predicate
    c = _side(eng, tenant, user(tenant, "role_all"), "segment_2")
    bad_sql, bad_params = _wrap(a, c)
    bad_sql = bad_sql.replace("a.k, a.m, b.m", "1, 1, 1").replace("a.k = b.k", "1 = 1")
    with pytest.raises(SqlCheckRefusal) as exc:
        check_policy_sql(bad_sql, bad_params, "postgres", pols, _tables(d, "view_a"))
    assert exc.value.code == "policy_predicate_missing"


def test_compiled_sql_that_lost_its_policy_is_never_run(alpha, monkeypatch):
    eng, tenant = alpha
    real = eng.client.sql

    def no_policy(query, token):                    # simulate a Cube rewrite that dropped the predicate
        import json

        payload = token.split(".")[1]
        import base64
        sc = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        for v in sc["views"].values():
            v["filters"] = []
        return real(query, eng._proc.token(sc))

    monkeypatch.setattr(eng.client, "sql", no_policy)
    res = RUN(eng.run(_ir(), user(tenant, "role_a"), ctx(tenant)))
    assert (res.status, res.error_code) == ("error", "sec3_check_failed")
    assert res.rows == [] and res.sql is None


# ---------------------------------------------------------------- NULL rule (Postgres here, T-SQL below)
def _not_in_counts(fixture_alpha):
    base = "SELECT SUM(qty_a) FROM wh_a.events_a WHERE "
    return (ref(fixture_alpha, base + "region_code IS NULL OR region_code <> 'code_1'")[0][0],
            ref(fixture_alpha, base + "region_code IS NOT NULL AND region_code <> 'code_1'")[0][0],
            ref(fixture_alpha, base + "region_code <> 'code_1'")[0][0])


def test_not_in_with_null_rows_keeps_them_and_exclude_removes_them(alpha, fixture_alpha):
    eng, tenant = alpha
    keep, drop, naive = _not_in_counts(fixture_alpha)
    assert keep != drop and drop == naive                        # the fixture has NULL region rows
    usr = user(tenant, "role_all")
    for op in ("not_in", "neq"):
        f = Filter(member="events_a.region_code", op=op, values=["code_1"])
        assert RUN(eng.run(_ir(filters=[f]), usr, ctx(tenant))).rows == [(keep,)]
        f = Filter(member="events_a.region_code", op=op, values=["code_1"], null_policy="exclude")
        assert RUN(eng.run(_ir(filters=[f]), usr, ctx(tenant))).rows == [(drop,)]


def test_null_is_stripped_from_the_sql_list(alpha, fixture_alpha):
    eng, tenant = alpha
    keep = _not_in_counts(fixture_alpha)[0]
    f = Filter.model_construct(member="events_a.region_code", op="not_in", values=["code_1", None], null_policy=None)
    cq = eng.compile(_ir(filters=[f]), user(tenant, "role_all"), ctx(tenant))
    assert None not in cq.params and cq.params == ["code_1"]
    assert "IS NULL" in cq.sql and "<> %s" in cq.sql
    assert RUN(eng.execute(cq, ctx(tenant))).rows == [(keep,)]


@pytest.fixture(scope="module")
def mssql_proc():
    p = CubeProcess(engine="mssql").start()
    try:
        yield p
    finally:
        p.stop()


def test_t_sql_text_keeps_is_null_and_exclude_adds_is_not_null(mssql_proc):
    """Cube's mssql dialect compiles without a live T-SQL connection (a no-data driver); only the text is checked."""
    from phase_b.engine.cube.client import CubeClient

    d, tenant = doc("alpha"), new_tenant()
    mssql_proc.register_model(tenant, 1, translate.to_cube_model(d, "tsql"))
    usr = user(tenant, "role_all")
    sc = rls.security_context(d, usr, ["view_a"], tenant, 1)
    c = CubeClient(mssql_proc)
    for policy_, needle in ((None, "IS NULL"), ("exclude", "IS NOT NULL")):
        f = Filter(member="events_a.region_code", op="not_in", values=["code_1"], null_policy=policy_)
        q = translate.ir_to_cube_query(_ir(filters=[f]), d, dialect="tsql")
        sql = c.sql(q, mssql_proc.token(sc)).sql
        assert needle in sql and "<> @_" in sql
    assert "IS NOT NULL" not in c.sql(translate.ir_to_cube_query(
        _ir(filters=[Filter(member="events_a.region_code", op="not_in", values=["code_1"])]), d, dialect="tsql"),
        mssql_proc.token(sc)).sql


# ---------------------------------------------------------------- tenant calendar: Sunday weeks (F-beta)
def _week_rows(res):
    return {(r[0].date() if isinstance(r[0], dt.datetime) else r[0]): r[1] for r in res.rows}


def test_weeks_start_on_sunday_for_the_beta_tenant_and_on_monday_for_alpha(beta, alpha, fixture_beta, fixture_alpha):
    eng, tenant = beta
    ir = IRv1(view="view_b", measures=["flows_b.measure_e"], time_grain="week", time=TimeRange(kind="all_time"),
              filters=[Filter(member="flows_b.channel_b", op="is_not_null")])
    res = RUN(eng.run(ir, user(tenant, "role_b2"), ctx(tenant)))
    got = _week_rows(res)
    expected = dict(ref(fixture_beta, "SELECT (date_trunc('week', date_b + 1)::date - 1), SUM(units_b) "
                                      "FROM wh_b.flows_b WHERE channel_b IS NOT NULL GROUP BY 1"))
    assert got == expected and got
    assert {d.isoweekday() for d in got} == {7}                    # every bucket starts on a Sunday
    cq = eng.compile(ir, user(tenant, "role_b2"), ctx(tenant))
    # Step 4c: a Date column is never shifted by a time zone (a west/east zone would move Date rows to the
    # neighbouring day); the Sunday shift stays and the data checks above prove the buckets
    assert "interval '1 day'" in cq.cube_sql and "Etc/GMT-3" not in cq.cube_sql
    eng_a, tenant_a = alpha
    mon = RUN(eng_a.run(_ir(measures=["events_a.measure_b"], time_grain="week"), user(tenant_a, "role_all"),
                        ctx(tenant_a)))
    assert {r[0].date().isoweekday() for r in mon.rows} == {1}
    assert dict(((r[0].date(), r[1]) for r in mon.rows)) == dict(
        ref(fixture_alpha, "SELECT date_trunc('week', date_a)::date, SUM(qty_a) FROM wh_a.events_a GROUP BY 1"))


def test_the_week_start_reaches_t_sql_too(mssql_proc):
    from phase_b.engine.cube.client import CubeClient

    d, tenant = doc("beta"), new_tenant()
    mssql_proc.register_model(tenant, 1, translate.to_cube_model(d, "tsql"), "sun")
    usr = user(tenant, "role_b2")
    sc = rls.security_context(d, usr, ["view_b"], tenant, 1)
    ir = IRv1(view="view_b", measures=["flows_b.measure_e"], time_grain="week", time=TimeRange(kind="all_time"))
    sql = CubeClient(mssql_proc).sql(translate.ir_to_cube_query(ir, d, dialect="tsql"), mssql_proc.token(sc)).sql
    assert "dateadd(day, -1, dateadd(week, DATEDIFF(week, 0, dateadd(day, 0," in sql


# ---------------------------------------------------------------- Gate G
def _insert(fixture_alpha, rows):
    with psycopg.connect(admin_dsn_of(fixture_alpha), autocommit=True) as conn:
        conn.cursor().executemany("INSERT INTO wh_a.events_a (event_id, date_a, seg_id, site_id, region_code, amount_a, qty_a)"
                         " VALUES (%s, %s, %s, %s, %s, %s, %s)", rows)


def _delete(fixture_alpha, ids):
    with psycopg.connect(admin_dsn_of(fixture_alpha), autocommit=True) as conn:
        conn.execute("DELETE FROM wh_a.events_a WHERE event_id = ANY(%s)", (list(ids),))


NEW = [(900001, dt.date(2024, 6, 1), 1, 1, "code_1", Decimal("1.00"), 1000),
       (900002, dt.date(2024, 6, 1), 1, 1, "code_4", Decimal("1.00"), 20000)]


def _load(proc, token, query, raw=False):
    """POST /load (Cube's own execution path; the product never uses it) following 'Continue wait'."""
    import time

    body = {"query": query} if raw else {"query": query}
    for _ in range(100):
        r = httpx.post(f"{proc.base_url}/cubejs-api/v1/load", json=body, headers={"Authorization": token}, timeout=60)
        j = r.json()
        if j.get("error") == "Continue wait":
            time.sleep(0.2)
            continue
        assert r.status_code == 200, j
        return j["data"]
    raise AssertionError("no result")


def _sum_b(data) -> int:
    return int(data[0]["view_a.events_a__measure_b"])


def test_g1_every_cube_request_carries_no_cache_and_data_is_fresh_after_a_load(alpha, proc, fixture_alpha):
    eng, tenant = alpha
    usr = user(tenant, "role_a")
    sc = rls.security_context(doc("alpha"), usr, ["view_a"], tenant, 1)
    tok = proc.token(sc)
    q = {"measures": ["view_a.events_a__measure_b"]}
    before = ref(fixture_alpha, "SELECT SUM(qty_a) FROM wh_a.events_a WHERE region_code IN ('code_1','code_2')")[0][0]
    # (a) through the adapter: no caller can leave the flag out; fresh after the load (S5 key changes with freshness)
    r1 = RUN(eng.run(_ir(), usr, ctx(tenant, freshness="f1")))
    assert r1.rows == [(before,)]
    try:
        # (b) Cube's own execution path WITHOUT the flag (a raw request that skips the adapter): the server forces it
        assert _sum_b(_load(proc, tok, q)) == before
        _insert(fixture_alpha, NEW)
        assert _sum_b(_load(proc, tok, q)) == before + 1000        # not the cached pre-load value
        r2 = RUN(eng.run(_ir(), usr, ctx(tenant, freshness="f2", policy_hash=None)))
        assert r2.from_cache is False and r2.rows == [(before + 1000,)]
    finally:
        _delete(fixture_alpha, [x[0] for x in NEW])
    bodies = [r["body"] for r in eng.client.requests]
    assert bodies and all(b["cache"] == "no-cache" for b in bodies)


def test_the_choke_point_overrides_a_caller_cache_value(alpha, proc):
    eng, tenant = alpha
    sc = {"tenant_id": tenant, "model_version": 1, "views": {"view_a": {"filters": []}}}
    status, _ = eng.client.post("/cubejs-api/v1/sql", {"query": {"measures": ["view_a.events_a__measure_b"]},
                                                       "cache": "must-revalidate"}, proc.token(sc))
    assert status == 200 and eng.client.requests[-1]["body"]["cache"] == "no-cache"


def test_cube_never_runs_a_data_statement_on_compile_or_through_the_engine(alpha, proc):
    eng, tenant = alpha
    n = len(proc.statements())
    RUN(eng.run(_ir(dimensions=["events_a.region_code"]), user(tenant, "role_a"), ctx(tenant)))
    assert len(proc.statements()) == n


def test_g2_identical_and_different_policy_requests_at_the_same_time(alpha, proc, fixture_alpha):
    eng, tenant = alpha
    ua, uall = user(tenant, "role_a", uid="u_a"), user(tenant, "role_all", uid="u_all")
    order = [ua, ua, uall, uall, ua, uall]

    async def burst(tag):
        return await asyncio.gather(*[eng.run(_ir(), u, ctx(tenant, uid=u.user_id, freshness=f"{tag}{i}"))
                                      for i, u in enumerate(order)])

    def expect():
        return (ref(fixture_alpha, "SELECT SUM(qty_a) FROM wh_a.events_a WHERE region_code IN ('code_1','code_2')")[0][0],
                ref(fixture_alpha, "SELECT SUM(qty_a) FROM wh_a.events_a")[0][0])

    def cube_burst(toks):
        q = {"measures": ["view_a.events_a__measure_b"]}
        with ThreadPoolExecutor(6) as pool:
            return list(pool.map(lambda k: _sum_b(_load(proc, toks[k], q)), ["a", "a", "all", "all", "a", "all"]))

    async def flow():                       # one event loop: the gateway semaphore belongs to it
        exp_a, exp_all = expect()
        out = await burst("b")
        assert [r.rows[0][0] for r in out] == [exp_a, exp_a, exp_all, exp_all, exp_a, exp_all]
        _insert(fixture_alpha, NEW)
        try:
            exp_a2, exp_all2 = expect()
            assert (exp_a2, exp_all2) == (exp_a + 1000, exp_all + 21000)
            out = await burst("c")
            assert [r.rows[0][0] for r in out] == [exp_a2, exp_a2, exp_all2, exp_all2, exp_a2, exp_all2]
            toks = {"a": proc.token(rls.security_context(doc("alpha"), ua, ["view_a"], tenant, 1)),
                    "all": proc.token(rls.security_context(doc("alpha"), uall, ["view_a"], tenant, 1))}
            # the same burst on Cube's own execution path (Cube joins identical queued queries)
            res = await asyncio.to_thread(cube_burst, toks)
            assert res == [exp_a2, exp_a2, exp_all2, exp_all2, exp_a2, exp_all2]
        finally:
            _delete(fixture_alpha, [x[0] for x in NEW])
        again = await eng.run(_ir(), ua, ctx(tenant, freshness="after"))
        assert again.rows == [(exp_a,)]

    RUN(flow())


def test_g3_two_tenants_and_two_model_versions_on_one_server_do_not_mix(proc, pb_db, fixture_alpha):
    eng, runner = engine_for(proc, fixture_alpha, pb_db)
    t1, t2 = new_tenant(), new_tenant()
    d1, d2, d3 = doc("alpha"), doc("alpha"), doc("alpha")
    h.tenant(d2)["row_grants"][0]["values"] = ["code_3"]                     # tenant 2: another grant
    h.metric(d3, "events_a", "measure_b")["expression"]["sql"] = "MAX(qty_a)"    # model version 2 of tenant 1
    # MAX is never additive (owner 19 Dec 2026: additivity_contradicts_aggregate is refused / skipped)
    h.ext_data(h.metric(d3, "events_a", "measure_b"))["additivity"] = "non_additive"
    eng.register(t1, 1, d1)
    eng.register(t2, 1, d2)
    eng.register(t1, 2, d3)
    try:
        r1 = RUN(eng.run(_ir(dimensions=["events_a.region_code"]), user(t1, "role_a"), ctx(t1)))
        r2 = RUN(eng.run(_ir(dimensions=["events_a.region_code"]), user(t2, "role_a"), ctx(t2)))
        v2 = RUN(eng.run(_ir(dimensions=["events_a.region_code"]), user(t1, "role_a"), ctx(t1, version=2)))
        assert {r[0] for r in r1.rows} == {"code_1", "code_2"} and {r[0] for r in r2.rows} == {"code_3"}
        assert sort_rows(v2.rows) == sort_rows(ref(fixture_alpha, "SELECT region_code, MAX(qty_a) FROM wh_a.events_a "
                                                   "WHERE region_code IN ('code_1','code_2') GROUP BY 1"))
        assert sort_rows(r1.rows) == sort_rows(ref(fixture_alpha, "SELECT region_code, SUM(qty_a) FROM wh_a.events_a "
                                                   "WHERE region_code IN ('code_1','code_2') GROUP BY 1"))
        # a model that is not registered for this (tenant, version) never answers
        assert RUN(eng.run(_ir(), user(t2, "role_a"), ctx(t2, version=2))).error_code == "model_not_registered"
    finally:
        runner.close()


def test_g3_the_server_refuses_a_token_without_tenant_or_model_version_and_never_uses_standalone(alpha, proc):
    from phase_b.engine.cube.client import CubeClient

    _, tenant = alpha
    c = CubeClient(proc)
    q = {"measures": ["view_a.events_a__measure_b"]}
    views = {"view_a": {"filters": []}}
    for payload in ({"model_version": 1, "views": views}, {"tenant_id": tenant, "views": views},
                    {"tenant_id": "", "model_version": 1, "views": views},
                    {"tenant_id": tenant, "model_version": 99, "views": views},
                    {"tenant_id": "../escape", "model_version": 1, "views": views}):
        with pytest.raises(CubeCompileError) as exc:
            c.sql(q, proc.token(payload))
        assert exc.value.code == "model_unavailable"
    assert "STANDALONE" not in proc.node_log()
    assert "cephei_<tenant_id>_<model_version>" in proc.node_log()
    assert httpx.get(f"{proc.base_url}/readyz").status_code == 200       # health check needs no claims


# ---------------------------------------------------------------- O4(a) cross-user
def test_o4a_user_two_never_gets_user_ones_rows(proc, pb_db, fixture_alpha):
    d = doc("alpha")
    t = h.tenant(d)
    t["row_grants"] = [{"role": "role_a", "dataset": {"parts": ["wh_a", "events_a"]}, "column": "seg_id", "op": "in",
                        "value_source": "user_attribute", "attribute": "segment"}]
    eng, runner = engine_for(proc, fixture_alpha, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, d)
    try:
        ir = _ir(measures=["events_a.measure_a"], dimensions=["segments_a.seg_name"])
        u1 = user(tenant, "role_a", attributes={"segment": ["1"]}, uid="u1")
        u2 = user(tenant, "role_a", attributes={"segment": ["2"]}, uid="u2")
        r1 = RUN(eng.run(ir, u1, ctx(tenant, uid="u1")))
        r2 = RUN(eng.run(ir, u2, ctx(tenant, uid="u2")))
        sql = ("SELECT s.seg_name, SUM(e.amount_a) FROM wh_a.events_a e LEFT JOIN wh_a.segments_a s USING (seg_id) "
               "WHERE e.seg_id = %s GROUP BY 1")
        assert sort_rows(r1.rows) == sort_rows(ref(fixture_alpha, sql, (1,)))
        assert sort_rows(r2.rows) == sort_rows(ref(fixture_alpha, sql, (2,)))
        assert [r[0] for r in r1.rows] == ["segment_1"] and [r[0] for r in r2.rows] == ["segment_2"]
    finally:
        runner.close()


# ---------------------------------------------------------------- SEC-9
def test_sec9_an_unfiltered_share_keeps_rls_time_and_the_view_filter_and_drops_only_the_slice(proc, pb_db, fixture_alpha):
    d = doc("alpha")
    h.views(d)[0]["ext"]["default_filters"] = [
        {"filter": {"member": "events_a.region_code", "op": "is_not_null"}, "overridable": False}]
    eng, runner = engine_for(proc, fixture_alpha, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, d)
    try:
        slice_ = Filter(member="segments_a.seg_name", op="eq", values=["segment_1"])
        ir = _ir(measures=["events_a.measure_a"], filters=[slice_],
                 time=TimeRange(kind="absolute", start=dt.date(2024, 3, 1), end=dt.date(2024, 6, 1)))
        usr = user(tenant, "role_a")
        part = eng.compile(ir, usr, ctx(tenant))
        whole = eng.compile(ir, usr, ctx(tenant), slice_filters=False)
        assert "segment_1" in part.cube_params and "segment_1" not in whole.cube_params
        for cq in (part, whole):
            assert {"code_1", "code_2"} <= set(cq.cube_params)                      # RLS predicate
            assert any(str(p).startswith("2024-03-01") for p in cq.cube_params)    # time range
            assert any(str(p).startswith("2024-05-31") for p in cq.cube_params)
            assert '"events_a"."region_code" IS NOT NULL' in cq.cube_sql             # non-overridable view filter
        assert "seg_name" in part.cube_sql and "seg_name" not in whole.cube_sql
        got = RUN(eng.execute(whole, ctx(tenant)))
        expected = ref(fixture_alpha, "SELECT SUM(amount_a) FROM wh_a.events_a WHERE region_code IN ('code_1','code_2') "
                                      "AND date_a >= '2024-03-01' AND date_a < '2024-06-01'")
        assert got.rows == expected
    finally:
        runner.close()


# ---------------------------------------------------------------- schema_drift, unsupported
def test_schema_drift_status(alpha):
    eng, tenant = alpha
    usr = user(tenant, "role_all")
    for ir in (_ir(measures=["events_a.removed_measure"]), _ir(dimensions=["sites_a.removed_dim"]),
               _ir(view="removed_view")):
        res = RUN(eng.run(ir, usr, ctx(tenant)))
        assert (res.status, res.error_code) == ("schema_drift", "schema_drift") and res.rows == []


def test_a_member_cube_does_not_know_is_schema_drift_from_the_compile_error(alpha):
    eng, tenant = alpha
    from phase_b.engine.base import CompiledQuery  # noqa: F401
    from phase_b.engine.cube.engine import EngineRefusal

    with pytest.raises(EngineRefusal) as exc:
        eng.compile_query({"measures": ["view_a.events_a__gone"]}, "view_a", user(tenant, "role_all"), ctx(tenant))
    assert exc.value.status == "schema_drift"


def test_a_latest_snapshot_measure_runs_and_returns_a_value(beta):
    eng, tenant = beta
    ir = IRv1(view="view_d", measures=["snap_b.measure_h"], time=TimeRange(kind="all_time"))
    res = RUN(eng.run(ir, user(tenant, "role_b2"), ctx(tenant)))
    assert res.status == "ok" and res.error_code is None
    assert res.rows and res.rows[0][-1] is not None


def test_an_empty_result_has_status_empty(alpha):
    eng, tenant = alpha
    f = Filter(member="events_a.region_code", op="eq", values=["no_such_code"])
    res = RUN(eng.run(_ir(filters=[f]), user(tenant, "role_all"), ctx(tenant)))
    assert res.status == "empty" or res.rows == [(None,)]


# ---------------------------------------------------------------- open point: a grant on a dataset the query does not read
def test_a_grant_on_a_joined_dataset_the_query_does_not_read_still_limits_the_rows(proc, pb_db, fixture_alpha):
    """Observed (reported to the manager): the rls filter on segments_a makes Cube join segments_a although the
    query reads only events_a. The join is LEFT JOIN + WHERE on the segment column, so fact rows with no segment
    (NULL seg_id) or in another tier are dropped: the user sees only facts whose segment is granted. The SEC-3
    check passes (the predicate is on the segments_a alias)."""
    d = doc("alpha")
    h.tenant(d)["row_grants"] = [{"role": "role_a", "dataset": {"parts": ["wh_a", "segments_a"]}, "column": "tier",
                                  "op": "eq", "value_source": "literal", "values": ["tier_1"]}]
    eng, runner = engine_for(proc, fixture_alpha, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, d)
    try:
        cq = eng.compile(_ir(), user(tenant, "role_a"), ctx(tenant))
        assert "JOIN" in cq.cube_sql and '"segments_a"."tier"' in cq.cube_sql
        got = RUN(eng.execute(cq, ctx(tenant))).rows
        expected = ref(fixture_alpha, "SELECT SUM(e.qty_a) FROM wh_a.events_a e JOIN wh_a.segments_a s USING (seg_id) "
                                      "WHERE s.tier = 'tier_1'")
        total = ref(fixture_alpha, "SELECT SUM(qty_a) FROM wh_a.events_a")
        assert got == expected and got != total
    finally:
        runner.close()


def test_decision1_an_all_rows_role_sees_every_fact_row_also_those_without_a_lookup_row(proc, pb_db, fixture_alpha):
    """A grant on the lookup (dimension) dataset limits the role that holds it (test above). A role with
    access_scope all_rows and no deny rule gets no predicate at all: fact rows with a blank key (NULL seg_id) and
    fact rows whose key has no lookup row are all counted, with the measure alone and joined to the lookup."""
    d = doc("alpha")
    h.tenant(d)["row_grants"] = [{"role": "role_a", "dataset": {"parts": ["wh_a", "segments_a"]}, "column": "tier",
                                  "op": "eq", "value_source": "literal", "values": ["tier_1"]}]
    NO_LOOKUP = [(900101, dt.date(2024, 6, 2), 999, 1, "code_1", Decimal("1.00"), 7),     # key 999: no lookup row
                 (900102, dt.date(2024, 6, 2), None, 1, "code_1", Decimal("1.00"), 11)]   # blank key
    eng, runner = engine_for(proc, fixture_alpha, pb_db)
    tenant = new_tenant()
    eng.register(tenant, 1, d)
    _insert(fixture_alpha, NO_LOOKUP)
    try:
        usr = user(tenant, "role_all")
        orphan = ref(fixture_alpha, "SELECT COUNT(*), COALESCE(SUM(qty_a), 0) FROM wh_a.events_a e WHERE NOT EXISTS "
                                    "(SELECT 1 FROM wh_a.segments_a s WHERE s.seg_id = e.seg_id)")[0]
        assert orphan[0] >= 2 and orphan[1] >= 18                                  # the fixture has such rows
        total = ref(fixture_alpha, "SELECT SUM(qty_a) FROM wh_a.events_a")
        # 1) the measure alone
        assert RUN(eng.run(_ir(), usr, ctx(tenant))).rows == total
        # 2) joined to the lookup: group by a lookup column; nothing is dropped, orphans fall in the NULL group
        by_seg = RUN(eng.run(_ir(dimensions=["segments_a.seg_name"]), usr, ctx(tenant)))
        expected = ref(fixture_alpha, "SELECT s.seg_name, SUM(e.qty_a) FROM wh_a.events_a e "
                                      "LEFT JOIN wh_a.segments_a s USING (seg_id) GROUP BY 1")
        assert sort_rows(by_seg.rows) == sort_rows(expected)
        assert sum(r[1] for r in by_seg.rows) == total[0][0]
        assert dict(by_seg.rows)[None] >= orphan[1]
        # 3) the compiled SQL has no predicate and no join (the group rows above equal the reference group rows)
        cq = eng.compile(_ir(), usr, ctx(tenant))
        assert "WHERE" not in cq.cube_sql.upper().split("FROM", 1)[1] and "JOIN" not in cq.cube_sql
    finally:
        _delete(fixture_alpha, [x[0] for x in NO_LOOKUP])
        runner.close()
