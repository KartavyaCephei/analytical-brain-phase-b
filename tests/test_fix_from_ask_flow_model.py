"""Faults that "ask-flow" corrected and our version may lack: model, engine and index. Synthetic names only."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager

import psycopg
import pytest

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.db import connect
from phase_b.engine.cube.process import CubeProcess
from phase_b.index import policy, s2
from phase_b.s1 import loader
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from phase_b.s1.runner import LoaderBudgetExceeded, ReadOnlyRunner
from tests.fixtures import gen_alpha
from tests.fixtures import helpers as h
from tests.step3b_common import admin_dsn_of, ctx, doc, engine_for, new_tenant, ref, user
from tests.test_step1b_loader_tsql import FakeRunner


def _load(d: dict, dsn: str) -> dict:
    return loader.load(d, ReadOnlyRunner(dsn, budget=500)).model


def _rows(rows) -> list[tuple]:
    return sorted((str(r[0])[:10], round(float(r[1]), 2)) for r in rows)


@pytest.fixture(scope="module")
def proc(fixture_alpha):
    p = CubeProcess(fixture_alpha, statement_log=True).start()
    try:
        yield p
    finally:
        p.stop()


def _run(proc, dsn: str, pb_db: str, model: dict, ir: IRv1):
    eng, runner = engine_for(proc, dsn, pb_db)
    try:
        tenant = new_tenant()
        eng.register(tenant, 1, model)
        return asyncio.run(eng.run(ir, user(tenant, "role_all"), ctx(tenant)))
    finally:
        runner.close()


# ---------------------------------------------------------------- C1: T-SQL names at question time
def _tsql_model(amount: str, tier: str) -> dict:
    d = doc("alpha")
    h.field(d, "events_a", "amount_a")["expression"]["sql"] = amount
    h.field(d, "segments_a", "tier")["expression"]["sql"] = tier
    h.metric(d, "events_a", "measure_a")["expression"]["sql"] = f"SUM({amount})"
    h.metric(d, "events_a", "ratio_a")["expression"]["sql"] = f"SUM({amount}) / NULLIF(SUM(qty_a), 0)"
    return loader.load(d, FakeRunner("tsql")).model


@pytest.mark.parametrize("amount, tier, member", [
    pytest.param("[amount_a]", "tier", "events_a.measure_a", id="control_measure"),
    pytest.param("[amount_a]", "[tier]", "segments_a.tier", id="control_dimension"),
    pytest.param("[net amount]", "tier", "events_a.measure_a", id="measure"),
    pytest.param("[net amount]", "tier", "events_a.ratio_a", id="ratio_that_reads_it"),
    pytest.param("[amount_a]", "[seg ref]", "segments_a.tier", id="dimension"),
])
def test_c1_a_tsql_name_with_a_space_is_visible_to_a_user(amount, tier, member):
    """C1. A T-SQL column name with a space hides the measure or dimension from every user, also from all-rows."""
    model = _tsql_model(amount, tier)
    assert member in policy.allowed_members(model, user(new_tenant(), "role_all"))


def _blocked(column: str, ratio: str = "SUM([net amount]) / NULLIF(SUM(qty_a), 0)") -> set[str]:
    """What a role with all rows sees when `column` is blocked. The field amount_a is the column [net amount]."""
    d = doc("alpha")
    h.field(d, "events_a", "amount_a")["expression"]["sql"] = "[net amount]"
    h.metric(d, "events_a", "measure_a")["expression"]["sql"] = "SUM([Net Amount])"
    ext = h.metric(d, "events_a", "ratio_a")
    ext["expression"]["sql"] = ratio
    h.ext_data(ext).pop("ratio")                       # only the SQL says what the ratio reads
    h.tenant(d)["roles"].append({"name": "role_blocked", "access_scope": "all_rows", "column_blocks": [column]})
    model = loader.load(d, FakeRunner("tsql")).model
    return policy.allowed_members(model, user(new_tenant(), "role_blocked")) & {
        "events_a.measure_a", "events_a.measure_b", "events_a.ratio_a"}


@pytest.mark.parametrize("ratio", ["SUM([net amount]) / NULLIF(SUM(qty_a), 0)",
                                   'SUM("net amount") / NULLIF(SUM(qty_a), 0)',
                                   "SUM( [NET AMOUNT] ) / NULLIF(SUM([qty_a]), 0)"])
@pytest.mark.parametrize("column", ["events_a.amount_a", "events_a.measure_a"])
def test_c1_a_blocked_column_with_a_space_stays_hidden(column, ratio):
    """C1. The rights do not get wider: what reads the blocked column is hidden, also inside a ratio, however the name
    is quoted; a measure on another column is seen (control)."""
    assert _blocked(column, ratio) == {"events_a.measure_b"}


def test_c1_a_block_on_another_member_hides_nothing_more():
    """C1 (control). With another column blocked, the names with a space are seen."""
    assert _blocked("event_items_a.measure_c") == {"events_a.measure_a", "events_a.measure_b", "events_a.ratio_a"}


def test_c1_an_expression_that_nobody_can_read_stays_hidden():
    """C1. Fail closed: text that is no SQL in either dialect is blocked for every role."""
    model = _tsql_model("[net amount]", "tier")
    h.metric(model, "events_a", "measure_a")["expression"]["sql"] = "SUM([net amount"
    seen = policy.allowed_members(model, user(new_tenant(), "role_all"))
    assert "events_a.measure_a" not in seen and "events_a.measure_b" in seen


@pytest.mark.parametrize("sql, dialect", [
    ("SUM([net amount])", "tsql"), ("[tier]", "tsql"), ("a + [b c]", "tsql"), ("'[x]' + [b]", "tsql"),
    ("SUM(amount_a)", "postgres"), ('SUM("net amount")', "postgres"), ("'[x y]'", "postgres"), ('"[x y]"', "postgres"),
    ("ARRAY[a, b]", "postgres"), ("ARRAY [a, b]", "postgres"), ("tags[1]", "postgres"), ("tags[idx]", "postgres"),
    ('"tags"[idx]', "postgres"), ("(f(x))[1]", "postgres"), ("ARRAY[[1, 2], [3, 4]]", "postgres"),
    ("x::int[]", "postgres")])
def test_c1_the_dialect_is_read_from_the_names_in_the_model(sql, dialect):
    """C1. A published version has no field for its dialect: only a name in brackets says T-SQL."""
    d = doc("alpha")
    h.field(d, "segments_a", "tier")["expression"]["sql"] = sql
    assert loader._Model(d).dialect == dialect
    assert loader._Model(d, "tsql").dialect == "tsql" and loader._Model(d, "postgres").dialect == "postgres"


# ---------------------------------------------------------------- C4: a Date column and the server's time zone
@contextmanager
def _database_zone(dsn: str, zone: str):
    admin = admin_dsn_of(dsn)
    name = psycopg.conninfo.conninfo_to_dict(dsn)["dbname"]
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f"ALTER DATABASE \"{name}\" SET timezone TO '{zone}'")
    try:
        yield
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f'ALTER DATABASE "{name}" RESET timezone')


ZONES = ["UTC", "Asia/Kolkata", "America/New_York"]
DATE_A, AT_A = "events_a.date_a", "events_a.at_a"
# date_a::timestamp has no zone; at_a is an instant, and the zone of the question says its day
MARCH = {DATE_A: ("SELECT date_trunc('{grain}', date_a::timestamp)::date, SUM(amount_a) FROM wh_a.events_a "
                  "WHERE date_a >= DATE '2025-03-01' AND date_a < DATE '2025-04-01' GROUP BY 1"),
         AT_A: ("SELECT date_trunc('{grain}', at_a AT TIME ZONE '{zone}')::date, SUM(amount_a) FROM wh_a.events_a "
                "WHERE at_a AT TIME ZONE '{zone}' >= '2025-03-01' AND at_a AT TIME ZONE '{zone}' < '2025-04-01' "
                "GROUP BY 1")}


@pytest.fixture(scope="module")
def exact_time(fixture_alpha):
    """A column with an exact time, at all hours of the day."""
    admin = admin_dsn_of(fixture_alpha)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute("ALTER TABLE wh_a.events_a ADD COLUMN at_a timestamptz")
        conn.execute("UPDATE wh_a.events_a SET at_a = (date_a::timestamp AT TIME ZONE 'UTC') "
                     "+ (event_id % 24) * INTERVAL '1 hour' + INTERVAL '7 minutes'")
    try:
        yield
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute("ALTER TABLE wh_a.events_a DROP COLUMN at_a")


def _two_times(dsn: str, tenant_zone: str = "UTC") -> dict:
    d = doc("alpha")
    h.dataset(d, "events_a")["fields"].append({
        "name": "at_a", "expression": {"sql": "at_a"}, "datatype": "DateTimeTz", "dimension": {"is_time": True},
        "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"time_dimension": {"grain": "day"}}}]})
    view = h.views(d)[0]
    view["time_dimensions"].append(AT_A)
    view["ext"]["alternate_time_dims"] = [AT_A]
    h.tenant(d)["calendar"]["timezone"] = tenant_zone
    return _load(d, dsn)


def _march(time_dim: str, grain: str, **kw) -> IRv1:
    return IRv1(view="view_a", measures=["events_a.measure_a"], time_grain=grain, time=TimeRange(
        kind="absolute", start="2025-03-01", end="2025-04-01", time_dim=time_dim), **kw)        # the end is exclusive


@pytest.mark.parametrize("grain", ["day", "week", "month"])
@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize("time_dim", [DATE_A, AT_A])
def test_c4_a_date_never_moves_and_an_exact_time_keeps_its_zone(proc, pb_db, fixture_alpha, exact_time, time_dim, zone,
                                                                grain):
    """C4. On a server whose time zone is not UTC, a user gets the sums of a date column on the wrong days. A column with
    an exact time is right today and must stay so."""
    model = _two_times(fixture_alpha)
    with _database_zone(fixture_alpha, zone):
        assert ref(fixture_alpha, "SHOW timezone") == [(zone,)]
        right = _rows(ref(fixture_alpha, MARCH[time_dim].format(grain=grain, zone="UTC")))
        res = _run(proc, fixture_alpha, pb_db, model, _march(time_dim, grain))
    assert res.status == "ok", (res.status, res.error_code)
    got = _rows(res.rows)
    total = (round(sum(v for _, v in got), 2), round(sum(v for _, v in right), 2))
    assert got == right, f"{zone}/{grain}: wrong={got[:4]} right={right[:4]} totals(wrong, right)={total}"


@pytest.mark.parametrize("server", ZONES)
@pytest.mark.parametrize("tenant", ["Asia/Kolkata", "America/New_York"])
def test_c4_a_client_with_a_zone_of_its_own(proc, pb_db, fixture_alpha, exact_time, tenant, server):
    """C4. The zone of the client moves the exact time only: also when one question uses both columns."""
    model = _two_times(fixture_alpha, tenant)
    both = _march(DATE_A, "day", filters=[Filter(member=AT_A, op="gte", values=["2025-03-10"])])
    with _database_zone(fixture_alpha, server):
        for time_dim in (DATE_A, AT_A):
            res = _run(proc, fixture_alpha, pb_db, model, _march(time_dim, "day"))
            assert _rows(res.rows) == _rows(ref(fixture_alpha, MARCH[time_dim].format(grain="day", zone=tenant)))
        right = ref(fixture_alpha, "SELECT date_a, SUM(amount_a) FROM wh_a.events_a WHERE date_a >= DATE '2025-03-01' "
                                   f"AND date_a < DATE '2025-04-01' AND at_a AT TIME ZONE '{tenant}' >= '2025-03-10' "
                                   "GROUP BY 1")
        assert _rows(_run(proc, fixture_alpha, pb_db, model, both).rows) == _rows(right)


# ---------------------------------------------------------------- C5: a sampled join check
@pytest.fixture
def repeated_key(fixture_alpha):
    """A segment table whose key 1 repeats only after more rows than the sample holds."""
    admin = admin_dsn_of(fixture_alpha)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute("CREATE TABLE wh_a.segments_long (seg_id int NOT NULL, seg_name text NOT NULL, tier text)")
        conn.execute("INSERT INTO wh_a.segments_long SELECT * FROM wh_a.segments_a ORDER BY seg_id")
        conn.execute("INSERT INTO wh_a.segments_long SELECT g, 'filler', 'tier_x' FROM generate_series(1001, %s) g",
                     (1000 + loader.LIMITS.loader_sample_rows,))
        conn.execute("INSERT INTO wh_a.segments_long VALUES (1, 'segment_1', 'tier_2')")
        conn.execute(f'GRANT SELECT ON wh_a.segments_long TO "{gen_alpha.READER}"')
    try:
        yield
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute("DROP TABLE wh_a.segments_long")


@pytest.mark.parametrize("sampling", [False, True], ids=["control_full_check", "sampled"])
def test_c5_a_key_that_repeats_beyond_the_sample_is_refused(fixture_alpha, repeated_key, sampling):
    """C5. With sampling on, the loader accepts a join that multiplies rows, so a user sees totals that are too high."""
    total = ref(fixture_alpha, "SELECT SUM(amount_a) FROM wh_a.events_a")[0][0]
    joined = ref(fixture_alpha, "SELECT SUM(e.amount_a) FROM wh_a.events_a e "
                                "LEFT JOIN wh_a.segments_long s ON e.seg_id = s.seg_id")[0][0]
    assert joined > total
    d = doc("alpha")
    data = h.dataset(d, "segments_a")
    data["source"]["identifier"] = ["wh_a", "segments_long"]
    h.ext_data(data)["ident"]["parts"] = ["wh_a", "segments_long"]
    h.tenant(d)["warehouse_policy"]["loader_sampling"] = sampling
    try:
        _load(d, fixture_alpha)
    except LoaderRefusal as e:
        assert e.code == "join_check_failed", (e.code, e.detail)
        return
    pytest.fail(f"model accepted; joined total {joined} instead of {total}")


class SlowKeyCheckRunner(ReadOnlyRunner):
    """The "key does not repeat" statement of a join runs out of time."""

    def run(self, sql, params=None, **kw):
        if "GROUP BY" in sql and "IS NOT NULL" in sql:
            raise ReadOnlyViolation("statement_timeout", {"seconds": 10})
        return super().run(sql, params, **kw)


def test_c5_a_time_out_of_the_key_check_refuses_the_model_and_names_the_relationship(fixture_alpha):
    """C5. A key check that could not finish never accepts the model."""
    d = doc("alpha")
    with pytest.raises(LoaderRefusal) as exc:
        loader.load(d, SlowKeyCheckRunner(fixture_alpha, budget=500))
    assert exc.value.code == "join_key_check_timeout"
    assert exc.value.detail["relationship"] == d["relationships"][0]["name"]


# ---------------------------------------------------------------- C6: field names against column names
def _amount_field_renamed(measure_sql: str) -> dict:
    """The field `amount_x` is the column `amount_a`; measure_a and ratio_a use `measure_sql`."""
    d = doc("alpha")
    f = h.field(d, "events_a", "amount_a")
    f["name"] = "amount_x"
    h.metric(d, "events_a", "measure_a")["expression"]["sql"] = measure_sql
    h.metric(d, "events_a", "ratio_a")["expression"]["sql"] = f"{measure_sql} / NULLIF(SUM(qty_a), 0)"
    return d


def test_c6_control_the_unchanged_model_loads_and_answers(proc, pb_db, fixture_alpha):
    """C6 (control). The unchanged model loads and gives the right total."""
    ir = IRv1(view="view_a", measures=["events_a.measure_a"], time=TimeRange(kind="all_time"))
    res = _run(proc, fixture_alpha, pb_db, _load(doc("alpha"), fixture_alpha), ir)
    assert res.status == "ok", (res.status, res.error_code)
    assert float(res.rows[0][0]) == float(ref(fixture_alpha, "SELECT SUM(amount_a) FROM wh_a.events_a")[0][0])


def test_c6a_a_measure_on_the_column_name_loads(fixture_alpha):
    """C6. A correct measure on the column of a renamed field is refused, so the owner cannot publish the model."""
    assert _load(_amount_field_renamed("SUM(amount_a)"), fixture_alpha)


def test_c6b_a_measure_that_loads_also_answers(proc, pb_db, fixture_alpha):
    """C6. A measure on a field name passes the loader, and then every question about it fails for the user."""
    try:
        model = _load(_amount_field_renamed("SUM(amount_x)"), fixture_alpha)
    except LoaderRefusal:
        return                                     # refused at load: the user never meets the broken measure
    ir = IRv1(view="view_a", measures=["events_a.measure_a"], time=TimeRange(kind="all_time"))
    res = _run(proc, fixture_alpha, pb_db, model, ir)
    assert res.status == "ok", (res.status, res.error_code)
    assert float(res.rows[0][0]) == float(ref(fixture_alpha, "SELECT SUM(amount_a) FROM wh_a.events_a")[0][0])


def test_c6c_a_name_the_engine_reads_differently_is_refused(fixture_alpha):
    """C6. The engine quotes a column name, so on Postgres `Amount_a` is not the column `amount_a`."""
    with pytest.raises(LoaderRefusal) as exc:
        _load(_amount_field_renamed("SUM(Amount_a)"), fixture_alpha)
    assert exc.value.code == "measure_check_failed"


# ---------------------------------------------------------------- C7: one dimension that cannot be listed
class RefusingRunner(ReadOnlyRunner):
    """Refuses every statement that reads the column `tier`."""

    def __init__(self, dsn: str, error: Exception):
        super().__init__(dsn, budget=500)
        self.error = error

    def run(self, sql, params=None, **kw):
        if "tier" in sql:
            raise self.error
        return super().run(sql, params, **kw)


def _build(pb_db: str, model: dict, runner):
    conn = connect.connect_app(pb_db)
    tenant = new_tenant()
    try:
        report = s2.build_value_index(conn, tenant, 1, model, runner)
        with s2.scoped(conn, tenant):
            stored = conn.execute("SELECT DISTINCT dimension_id FROM phase_b.value_index WHERE tenant_id = %s",
                                  (tenant,)).fetchall()
        return report, {r[0] for r in stored}, s2.route(model, "segments_a.tier", conn=conn, tenant_id=tenant,
                                                        version=1)
    finally:
        conn.close()
        runner.close()


def test_c7_control_every_dimension_is_indexed_and_a_budget_refusal_stops(pb_db, fixture_alpha):
    """C7 (control). A normal runner indexes the dimension; an exhausted query budget still stops the build."""
    model = _load(doc("alpha"), fixture_alpha)
    report, stored, route = _build(pb_db, model, ReadOnlyRunner(fixture_alpha, budget=500))
    assert report.rows["segments_a.tier"] > 0 and "segments_a.tier" in stored and route == "indexed"
    with pytest.raises(LoaderBudgetExceeded):
        _build(pb_db, model, RefusingRunner(fixture_alpha, LoaderBudgetExceeded({"budget": 1})))


def test_c7_one_slow_dimension_does_not_stop_the_value_index(pb_db, fixture_alpha):
    """C7. One dimension that cannot be listed in time leaves every dimension without values for the user."""
    model = _load(doc("alpha"), fixture_alpha)
    slow = ReadOnlyViolation("statement_timeout", {"seconds": 10})
    report, stored, route = _build(pb_db, model, RefusingRunner(fixture_alpha, slow))
    assert "segments_a.tier" in report.live and route == "live"
    assert "segments_a.seg_name" in stored and "segments_a.tier" not in stored


@pytest.mark.parametrize("error", [ReadOnlyViolation("read_only_violation", {"reason": "refused"}),
                                   ReadOnlyViolation("not_read_only", {"reason": "refused"}),
                                   psycopg.errors.UndefinedColumn("no such column")],
                         ids=["write_refused", "not_read_only", "database_error"])
def test_c7_every_other_error_stops_the_build(pb_db, fixture_alpha, error):
    """C7. Only a time-out sends a dimension to "live"."""
    model = _load(doc("alpha"), fixture_alpha)
    with pytest.raises(type(error)):
        _build(pb_db, model, RefusingRunner(fixture_alpha, error))
