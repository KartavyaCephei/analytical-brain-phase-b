"""Two faults in phase_b.engine.cube.translate. Synthetic names only.

1. `_MARK` matches only \\w names, so a column name with a space gets no {CUBE}. prefix.
2. The primary key, the join text and the key part of the guard measure use the field NAME as the column name; the
   loader checks them with the field's EXPRESSION.
"""
from __future__ import annotations

import asyncio

import psycopg
import pytest
import yaml

from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.engine.cube import translate
from phase_b.engine.cube.process import CubeProcess
from phase_b.s1.loader import load
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures import helpers as h
from tests.step3b_common import admin_dsn_of, ctx, doc, engine_for, new_tenant, ref, sort_rows, user


def _cube(d: dict, dialect: str, name: str = "events_a") -> dict:
    model = yaml.safe_load(translate.to_cube_model(d, dialect))
    return next(c for c in model["cubes"] if c["name"] == name)


def _named(cube: dict, kind: str, name: str) -> dict:
    return next(x for x in cube[kind] if x["name"] == name)


def _rename(d: dict, ds: str, old: str, new: str, sql: str | None = None) -> None:
    """Give a field another name than its column (`sql`: the expression, default the old name), in every key and
    join that uses it."""
    f = h.field(d, ds, old)
    f["name"], f["expression"]["sql"] = new, sql or old

    def swap(cols):
        return [new if c == old else c for c in cols]

    data = h.dataset(d, ds)
    data["primary_key"] = swap(data["primary_key"])
    ext = h.ext_data(data)
    ext["grain_keys"] = swap(ext["grain_keys"])
    for r in d["relationships"]:
        for side, cols in (("from", "from_columns"), ("to", "to_columns")):
            if r[side] == ds:
                r[cols] = swap(r[cols])


# ---------------------------------------------------------------- fault 1: a column name with a space
@pytest.mark.parametrize("dialect, sql, expected", [
    ("postgres", '"order id"', '{CUBE}."order id"'),
    ("tsql", "[order id]", "{CUBE}.[order id]"),
    ("postgres", '"order id" + qty_a', '{CUBE}."order id" + {CUBE}."qty_a"'),
    ("tsql", "[order id] + qty_a", "{CUBE}.[order id] + {CUBE}.[qty_a]"),
])
def test_a_column_with_a_space_gets_the_table_prefix(dialect, sql, expected):
    """Fault 1."""
    assert translate._cubeify(sql, dialect) == expected


@pytest.mark.parametrize("dialect, sql, expected", [
    ("postgres", '"region code"', '{CUBE}."region code"'),
    ("tsql", "[region code]", "{CUBE}.[region code]"),
])
def test_a_dimension_on_a_column_with_a_space_gets_the_table_prefix(dialect, sql, expected):
    """Fault 1, through to_cube_model."""
    d = doc("alpha")
    h.field(d, "events_a", "region_code")["expression"]["sql"] = sql
    assert _named(_cube(d, dialect), "dimensions", "region_code")["sql"] == expected


# ---------------------------------------------------------------- fault 2: the primary key
@pytest.mark.parametrize("dialect, composite, expected", [
    ("postgres", False, '{CUBE}."event_id"'),
    ("tsql", False, "{CUBE}.[event_id]"),
    ("postgres", True, """CAST({CUBE}."event_id" AS TEXT) || '|' || CAST({CUBE}."site_id" AS TEXT)"""),
    ("tsql", True, "CAST({CUBE}.[event_id] AS NVARCHAR(4000)) + '|' + CAST({CUBE}.[site_id] AS NVARCHAR(4000))"),
])
def test_the_primary_key_uses_the_column_of_the_key_field(dialect, composite, expected):
    """Fault 2: `pk__`."""
    d = doc("alpha")
    _rename(d, "events_a", "event_id", "event_key")
    if composite:
        _rename(d, "events_a", "site_id", "site_ref")
        data = h.dataset(d, "events_a")
        data["primary_key"] = ["event_key", "site_ref"]
        h.ext_data(data)["grain_keys"] = ["event_key", "site_ref"]
    assert _named(_cube(d, dialect), "dimensions", "pk__")["sql"] == expected


# ---------------------------------------------------------------- fault 2: the join
@pytest.mark.parametrize("dialect, from_sql, to_sql, expected", [
    ("postgres", "seg_from", "seg_to", '{CUBE}."seg_from" = {segments_a}."seg_to"'),
    ("tsql", "seg_from", "seg_to", "{CUBE}.[seg_from] = {segments_a}.[seg_to]"),
    ("postgres", "CAST(seg_from AS BIGINT)", "seg_to",
     'CAST({CUBE}."seg_from" AS BIGINT) = {segments_a}."seg_to"'),
    ("tsql", "CAST(seg_from AS BIGINT)", "seg_to", "CAST({CUBE}.[seg_from] AS BIGINT) = {segments_a}.[seg_to]"),
    ("postgres", "seg_from", "CAST(seg_to AS BIGINT)",
     '{CUBE}."seg_from" = CAST({segments_a}."seg_to" AS BIGINT)'),
    ("tsql", "seg_from", "CAST(seg_to AS BIGINT)", "{CUBE}.[seg_from] = CAST({segments_a}.[seg_to] AS BIGINT)"),
])
def test_the_join_uses_the_columns_of_the_join_fields(dialect, from_sql, to_sql, expected):
    """Fault 2: join text; {CUBE}. on every column of the from side, {segments_a}. on every column of the to side."""
    d = doc("alpha")
    _rename(d, "events_a", "seg_id", "seg_ref", from_sql)
    _rename(d, "segments_a", "seg_id", "seg_key", to_sql)
    assert _named(_cube(d, dialect), "joins", "segments_a")["sql"] == expected


# ---------------------------------------------------------------- fault 2: the guard measure
GUARD = [
    ("postgres", """{CUBE}."event_id" IS NOT NULL AND NULLIF(UPPER(TRIM(CAST({CUBE}."region_code" AS TEXT))), '') """
                 "IS NULL"),
    ("tsql", "{CUBE}.[event_id] IS NOT NULL AND "
             "NULLIF(UPPER(LTRIM(RTRIM(CAST({CUBE}.[region_code] AS NVARCHAR(4000))))), '') IS NULL"),
]


def _guarded(column_field: str) -> dict:
    d = doc("alpha")
    h.ext_data(h.metric(d, "events_a", "measure_a"))[column_field] = "region_code"
    return d


@pytest.mark.parametrize("column_field", ["currency_column", "unit_column"])
@pytest.mark.parametrize("dialect, expected", GUARD)
def test_the_guard_measure_tests_the_column_of_the_key(dialect, expected, column_field):
    """Fault 2: `{CUBE}.<pk> IS NOT NULL` in the blank count."""
    d = _guarded(column_field)
    _rename(d, "events_a", "event_id", "event_key")
    blank = _named(_cube(d, dialect), "measures", "grd__region_code__blank")
    assert blank["filters"] == [{"sql": expected}]


# ---------------------------------------------------------------- controls: the unchanged model
@pytest.mark.parametrize("dialect, opening, closing", [("postgres", '"', '"'), ("tsql", "[", "]")])
def test_control_the_unchanged_model_keeps_its_text(dialect, opening, closing):
    """Passes before and after the correction."""
    def col(name):
        return f"{opening}{name}{closing}"

    cube = _cube(doc("alpha"), dialect)
    assert _named(cube, "dimensions", "pk__")["sql"] == "{CUBE}." + col("event_id")
    assert _named(cube, "dimensions", "region_code")["sql"] == "{CUBE}." + col("region_code")
    assert _named(cube, "joins", "segments_a")["sql"] == (
        "{CUBE}." + col("seg_id") + " = {segments_a}." + col("seg_id"))
    assert _named(cube, "joins", "event_items_a")["sql"] == (
        "{CUBE}." + col("event_id") + " = {event_items_a}." + col("event_id"))


@pytest.mark.parametrize("dialect, expected", GUARD)
def test_control_the_guard_measure_of_the_unchanged_model(dialect, expected):
    """Passes before and after the correction."""
    blank = _named(_cube(_guarded("currency_column"), dialect), "measures", "grd__region_code__blank")
    assert blank["filters"] == [{"sql": expected}]


# ---------------------------------------------------------------- the real engine
@pytest.fixture(scope="module")
def proc(fixture_alpha):
    p = CubeProcess(fixture_alpha, statement_log=True).start()
    try:
        yield p
    finally:
        p.stop()


BY_TIER = ("SELECT s.tier, SUM(e.amount_a) FROM wh_a.events_a e "
           "LEFT JOIN wh_a.segments_a s ON e.{} = s.seg_id GROUP BY 1")


def _by_tier(proc, dsn: str, pb_db: str, d: dict):
    """measure_a by segments_a.tier, on the model that the loader accepted."""
    model = load(d, ReadOnlyRunner(dsn, budget=500)).model
    eng, runner = engine_for(proc, dsn, pb_db)
    try:
        tenant = new_tenant()
        eng.register(tenant, 1, model)
        ir = IRv1(view="view_a", measures=["events_a.measure_a"], dimensions=["segments_a.tier"],
                  time=TimeRange(kind="all_time"))
        return asyncio.run(eng.run(ir, user(tenant, "role_all"), ctx(tenant)))
    finally:
        runner.close()


def test_real_engine_with_key_and_join_fields_renamed(proc, pb_db, fixture_alpha):
    """Fault 2: the field names are no columns."""
    d = doc("alpha")
    _rename(d, "events_a", "event_id", "event_key")
    _rename(d, "events_a", "seg_id", "seg_ref")
    _rename(d, "segments_a", "seg_id", "seg_key")
    h.field(d, "event_items_a", "event_id")["name"] = "parent_key"
    next(r for r in d["relationships"] if r["to"] == "event_items_a")["to_columns"] = ["parent_key"]
    res = _by_tier(proc, fixture_alpha, pb_db, d)
    assert res.status == "ok", (res.status, res.error_code)
    assert sort_rows(res.rows) == sort_rows(ref(fixture_alpha, BY_TIER.format("seg_id")))


@pytest.fixture
def spaced_column(fixture_alpha):
    """A second segment column `seg ref` on the fact, with other values than `seg_id`."""
    admin = admin_dsn_of(fixture_alpha)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute('ALTER TABLE wh_a.events_a ADD COLUMN "seg ref" int')
        conn.execute('UPDATE wh_a.events_a SET "seg ref" = seg_id % 6 + 1 WHERE seg_id IS NOT NULL')
    try:
        yield
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute('ALTER TABLE wh_a.events_a DROP COLUMN "seg ref"')


def test_real_engine_joins_on_the_column_of_the_field_not_on_its_name(proc, pb_db, fixture_alpha, spaced_column):
    """Fault 2: the field `seg_id` is the column "seg ref"; a column `seg_id` with other values exists, so the join
    on the field name runs and gives a wrong number."""
    d = doc("alpha")
    h.field(d, "events_a", "seg_id")["expression"]["sql"] = '"seg ref"'
    right = sort_rows(ref(fixture_alpha, BY_TIER.format('"seg ref"')))
    wrong = sort_rows(ref(fixture_alpha, BY_TIER.format("seg_id")))
    assert right != wrong
    res = _by_tier(proc, fixture_alpha, pb_db, d)
    assert res.status == "ok", (res.status, res.error_code)
    assert sort_rows(res.rows) == right, f"wrong={wrong}"


def test_a_key_that_is_a_calculation_keeps_its_own_order():
    """Fault 2: `a OR b IS NOT NULL` would not be the check of the whole key."""
    from types import SimpleNamespace

    from phase_b.engine.cube.translate import _field_sql

    fields = {"d.k": {"expression": {"sql": "a + b"}}, "d.p": {"expression": {"sql": '"key col"'}}}
    m = SimpleNamespace(fields=fields)
    assert _field_sql(m, "d", "k", "postgres") == '({CUBE}."a" + {CUBE}."b")'
    assert _field_sql(m, "d", "p", "postgres", "other") == '{other}."key col"'
