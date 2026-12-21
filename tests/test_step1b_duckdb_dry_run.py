"""Step 1b: the read-only DuckDB runner and the dry-run script (client-neutral).

A tiny synthetic DuckDB file is built in tmp_path (schema `wh`, tables `events`, `groups`). No
network, no real warehouse. The last block proves that the join check still refuses fan-out on
the "one" side when `accepted_repeated_grain_rows` is set (spec 16.8), on DuckDB and on a fake
runner for both dialects, and on the Postgres fixture."""
from __future__ import annotations

import json
import time

import duckdb
import pytest

from phase_b.s1.duckdb_runner import DuckDbReadOnlyRunner, category_of
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from phase_b.s1.loader import load
from phase_b.s1.runner import LoaderBudgetExceeded
from scripts import dry_run_loader
from tests.fixtures import helpers as h
from tests.test_step1b_loader_tsql import FakeRunner, _doc as alpha_doc, _refusal as fake_refusal

VENDOR = "CEPHEI"


# ---------- the synthetic warehouse and its model ----------
def make_db(path, *, dup_groups: bool = False, dup_events: bool = False) -> str:
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA wh")
    con.execute("CREATE TABLE wh.groups (group_id INTEGER, name VARCHAR)")
    con.execute("INSERT INTO wh.groups VALUES (1, 'g1'), (2, 'g2'), (3, 'g3')"
                + (", (1, 'g1b')" if dup_groups else ""))
    con.execute("CREATE TABLE wh.events (event_id INTEGER, group_id INTEGER, "
                "amount DECIMAL(10,2), label VARCHAR, ts DATE)")
    con.execute("INSERT INTO wh.events VALUES "
                "(1, 1, 10.5, 'x', DATE '2024-01-01'), (2, 1, 20.0, 'y', DATE '2024-01-02'), "
                "(3, 2, 5.25, 'x', DATE '2024-01-03'), (4, 3, 1.0, 'z', DATE '2024-01-04')"
                + (", (4, 3, 1.0, 'z', DATE '2024-01-04')" if dup_events else ""))
    con.close()
    return str(path)


def _ext(data: dict) -> list[dict]:
    return [{"vendor_name": VENDOR, "data": data}]


def _field(name: str, datatype: str, sql: str | None = None, **extra) -> dict:
    return {"name": name, "expression": {"sql": sql or name}, "datatype": datatype, **extra}


def model_doc() -> dict:
    events = {
        "name": "events", "source": {"kind": "table", "identifier": ["wh", "events"]},
        "primary_key": ["event_id"],
        "fields": [
            _field("event_id", "Integer"),
            _field("group_id", "Integer"),
            _field("amount", "Decimal"),
            _field("label", "String", dimension={}, nonportable_extensions=_ext({"dimension": {}})),
            _field("ts", "Date", dimension={"is_time": True},
                   nonportable_extensions=_ext({"time_dimension": {"grain": "day"}})),
        ],
        "metrics": [{"name": "total", "expression": {"sql": "SUM(amount)"}, "datatype": "Decimal",
                     "nonportable_extensions": _ext({"unit": "unit_a", "additivity": "additive"})}],
        "nonportable_extensions": _ext({"ident": {"parts": ["wh", "events"]},
                                        "grain_keys": ["event_id"]}),
    }
    groups = {
        "name": "groups", "source": {"kind": "table", "identifier": ["wh", "groups"]},
        "primary_key": ["group_id"],
        "fields": [
            _field("group_id", "Integer"),
            _field("name", "String", dimension={}, nonportable_extensions=_ext({"dimension": {}})),
        ],
        "nonportable_extensions": _ext({"ident": {"parts": ["wh", "groups"]}, "grain_keys": []}),
    }
    tenant = {
        "locale": {"babel_locale": "en_US", "decimal_places": 2},
        "calendar": {"type": "gregorian", "fiscal_year_start_month": 1,
                     "fiscal_year_label": "end_year", "week_start": "mon", "timezone": "UTC"},
        "warehouse_policy": {"loader_query_budget": 100, "loader_sampling": False},
        "min_group_size": 1, "default_view": "view_a", "stale_after_hours": 48,
        "roles": [{"name": "role_a", "access_scope": "grants", "allowed_views": ["view_a"]},
                  {"name": "role_all", "access_scope": "all_rows"}],
        "row_grants": [{"role": "role_a", "dataset": {"parts": ["wh", "events"]},
                        "column": "label", "op": "in", "value_source": "literal",
                        "values": ["x", "y"]}],
    }
    views = [{"name": "view_a", "datasets": ["events", "groups"],
              "measures": ["events.total"], "dimensions": ["groups.name", "events.label"],
              "time_dimensions": ["events.ts"],
              "ext": {"default_time_dim": "events.ts", "default_kpis": ["events.total"]}}]
    return {
        "version": "0.3.0.dev0", "name": "model_wh", "description": "Synthetic model",
        "datasets": [events, groups],
        "relationships": [{"name": "events_to_groups", "from": "events", "to": "groups",
                           "from_columns": ["group_id"], "to_columns": ["group_id"],
                           "cardinality": "ManyToOne"}],
        "nonportable_extensions": _ext({"tenant": tenant, "views": views}),
    }


def runner_for(db, budget=100, timeout=10) -> DuckDbReadOnlyRunner:
    return DuckDbReadOnlyRunner(db, budget=budget, timeout_seconds=timeout)


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path / "synthetic.duckdb")


# ---------- (a) a minimal model loads ----------
def test_a_model_loads_through_the_duckdb_runner(db):
    runner = runner_for(db)
    report = load(model_doc(), runner)
    names = {i.name for i in report.items}
    assert {"members:events", "grain:events", "join:events_to_groups", "measure:events.total"} <= names
    assert all(i.status == "ok" for i in report.items)
    assert runner.dialect == "tsql" and runner.statements > 0 and runner._conn is None  # closed


def test_the_runner_is_a_context_manager(db):
    with runner_for(db) as r:
        assert r.run("SELECT COUNT(*) FROM [wh].[events]") == [(4,)]
    assert r._conn is None


# ---------- (b) read-only ----------
def test_the_file_is_opened_read_only(db):
    r = runner_for(db)
    r.run("SELECT 1")
    with pytest.raises(duckdb.Error):
        r._conn.execute("CREATE TABLE wh.t (a INTEGER)")
    r.close()


@pytest.mark.parametrize("sql", [
    "INSERT INTO [wh].[events] (event_id) VALUES (9)",
    "DELETE FROM [wh].[events]",
    "DROP TABLE [wh].[events]",
    "SELECT * INTO [wh].[copy] FROM [wh].[events]",
    "SELECT 1; SELECT 2",
])
def test_a_non_select_is_refused_before_it_runs(db, sql):
    r = runner_for(db)
    with pytest.raises(ReadOnlyViolation):
        r.run(sql)
    assert r.statements == 0 and r._conn is None        # nothing ran, no file was opened
    r.close()
    with duckdb.connect(db, read_only=True) as con:
        assert con.execute("SELECT COUNT(*) FROM wh.events").fetchone() == (4,)


# ---------- (c) budget ----------
def test_budget_exceeded(db):
    r = runner_for(db, budget=2)
    r.run("SELECT 1")
    r.run("SELECT 2")
    with pytest.raises(LoaderBudgetExceeded):
        r.run("SELECT 3")
    assert r.statements == 2
    r.close()


def test_a_smaller_call_budget_wins(db):
    r = runner_for(db, budget=50)
    r.run("SELECT 1", budget=1)
    with pytest.raises(LoaderBudgetExceeded):
        r.run("SELECT 2", budget=1)
    r.close()


def test_the_loader_refuses_with_the_budget_code(db):
    with pytest.raises(LoaderBudgetExceeded) as exc:
        load(model_doc(), runner_for(db, budget=2))
    assert exc.value.code == "loader_budget_exceeded"


# ---------- (d) timeout ----------
def test_timeout_gives_the_statement_timeout_refusal(tmp_path):
    path = tmp_path / "big.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA wh")
    con.execute("CREATE TABLE wh.big AS SELECT i AS x FROM range(6000) t(i)")
    con.close()
    r = runner_for(path, timeout=30)
    slow = ("SELECT COUNT(*) FROM [wh].[big] a CROSS JOIN [wh].[big] b CROSS JOIN [wh].[big] c "
            "WHERE hash(a.x * 31 + b.x * 17 + c.x) % 1000 = c.x")
    start = time.monotonic()
    with pytest.raises(ReadOnlyViolation) as exc:
        r.run(slow, timeout_seconds=1)
    assert exc.value.code == "statement_timeout" and exc.value.detail == {"seconds": 1}
    assert time.monotonic() - start < 20
    assert r.run("SELECT 1") == [(1,)]                  # the connection is usable afterwards
    r.close()


# ---------- (e) type categories ----------
def test_type_categories_map_to_the_shared_letters(tmp_path):
    path = tmp_path / "types.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA wh")
    con.execute("CREATE TABLE wh.t (i INTEGER, b8 BIGINT, d DECIMAL(10,2), f DOUBLE, s VARCHAR, "
                "dt DATE, ts TIMESTAMP, tm TIME, flag BOOLEAN, bl BLOB)")
    con.close()
    r = runner_for(path)
    cols = ["i", "b8", "d", "f", "s", "dt", "ts", "tm", "flag", "bl"]
    cats = r.type_categories([("[wh].[t]", c) for c in cols])
    assert cats == ["N", "N", "N", "N", "S", "D", "D", "D", "B", "U"]
    assert r.statements == 1                            # one statement, zero rows read
    r.close()


def test_category_of_unit():
    assert [category_of(t) for t in ("INTEGER", "DECIMAL(18,3)", "VARCHAR", "DATE",
                                     "TIMESTAMP WITH TIME ZONE", "BOOLEAN", "BLOB")] \
        == ["N", "N", "S", "D", "D", "B", "U"]


def test_a_join_type_mismatch_is_refused_on_duckdb(db):
    doc = model_doc()
    doc["relationships"][0]["from_columns"] = ["label"]          # string vs integer
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, runner_for(db))
    assert exc.value.code == "join_check_failed" and "type_mismatch" in exc.value.detail


# ---------- (f) a missing column ----------
def test_a_missing_column_is_member_not_found(db):
    doc = model_doc()
    doc["datasets"][0]["fields"][2]["expression"]["sql"] = "no_such_column"
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, runner_for(db))
    assert exc.value.code == "member_not_found"
    assert exc.value.detail["member"] == "events.amount"
    assert "message" in exc.value.detail                 # a binder error names objects only


def test_a_missing_table_is_refused_not_crashed(db):
    doc = model_doc()
    doc["datasets"][1]["source"]["identifier"] = ["wh", "nope"]
    doc["datasets"][1]["nonportable_extensions"][0]["data"]["ident"]["parts"] = ["wh", "nope"]
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, runner_for(db))
    assert exc.value.code == "member_not_found" and exc.value.detail["member"].startswith("groups.")


def test_a_failing_measure_is_measure_check_failed(db):
    doc = model_doc()
    doc["datasets"][0]["metrics"][0]["expression"]["sql"] = "SUM(no_such_column)"
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, runner_for(db))
    assert exc.value.code == "measure_check_failed"


def test_a_missing_file_is_a_connect_refusal(tmp_path):
    with pytest.raises(LoaderRefusal) as exc:
        runner_for(tmp_path / "absent.duckdb").run("SELECT 1")
    assert exc.value.code == "warehouse_connect_failed"


# ---------- item 5: DuckDB runner has run_described ----------
def test_duckdb_runner_has_run_described(tmp_path):
    """Item 5: the DuckDB runner (scratch launcher's runner) must expose run_described so
    scripts/run_proofs.py can use it without an AttributeError."""
    db = make_db(tmp_path / "d.duckdb")
    runner = runner_for(db)
    assert hasattr(runner, "run_described")
    rows, columns = runner.run_described("SELECT 1 AS a, 2 AS b")
    assert rows == [(1, 2)]
    assert columns == ["a", "b"]


# ---------- (h) accepted_repeated_grain_rows on DuckDB ----------
def test_a_matching_surplus_passes_on_duckdb(tmp_path):
    db = make_db(tmp_path / "d.duckdb", dup_events=True)
    doc = model_doc()
    h.ext_data(doc["datasets"][0])["accepted_repeated_grain_rows"] = 1
    report = load(doc, runner_for(db))
    item = next(i for i in report.items if i.name == "grain:events")
    assert item.status == "ok" and "1 accepted repeated grain rows" in item.evidence


@pytest.mark.parametrize("declared", [2, 3])
def test_a_surplus_that_does_not_match_is_refused_on_duckdb(tmp_path, declared):
    db = make_db(tmp_path / "d.duckdb", dup_events=True)
    doc = model_doc()
    h.ext_data(doc["datasets"][0])["accepted_repeated_grain_rows"] = declared
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, runner_for(db))
    assert exc.value.code == "accepted_repeated_rows_changed"
    assert exc.value.detail["declared"] == declared and exc.value.detail["measured"] == 1


def test_duplicates_without_the_field_are_refused_on_duckdb(tmp_path):
    db = make_db(tmp_path / "d.duckdb", dup_events=True)
    with pytest.raises(LoaderRefusal) as exc:
        load(model_doc(), runner_for(db))
    assert exc.value.code == "grain_keys_not_unique" and exc.value.detail["duplicates"] == 1


# ---------- (g) the script ----------
def _run_script(tmp_path, doc, db, *extra) -> tuple[int, dict]:
    import yaml
    model = tmp_path / "model.yaml"
    model.write_text(yaml.safe_dump(doc), encoding="utf-8")
    out = tmp_path / "out.json"
    code = dry_run_loader.main(["--model", str(model), "--duckdb", str(db), "--budget", "100",
                                "--timeout", "10", "--sampling", "model", "--out", str(out),
                                *extra])
    return code, json.loads(out.read_text(encoding="utf-8"))


def test_the_script_runs_the_full_model_and_each_dataset(tmp_path, db, capsys):
    code, result = _run_script(tmp_path, model_doc(), db)
    assert code == 0
    runs = {r["run"]: r for r in result["runs"]}
    assert list(runs) == ["full", "dataset:events", "dataset:groups"]
    for r in runs.values():
        assert r["ok"] is True and r["refusal_code"] is None and r["statements"] > 0
        assert r["elapsed_seconds"] >= 0 and r["items"]
        assert {"name", "status", "evidence"} <= set(r["items"][0])
    assert {i["name"] for i in runs["dataset:groups"]["items"]} == {"members:groups"}      # no grain key, no one-side join
    assert not any(i["name"].startswith("join:") for i in runs["dataset:events"]["items"])
    out = capsys.readouterr().out
    assert "full" in out and "dataset:events" in out and "ok" in out
    assert "g1" not in out                              # no row value is printed


def test_the_script_gives_each_dataset_its_own_result(tmp_path, db):
    doc = model_doc()
    doc["datasets"][1]["fields"][1]["expression"]["sql"] = "no_such_column"     # groups.name
    code, result = _run_script(tmp_path, doc, db)
    runs = {r["run"]: r for r in result["runs"]}
    assert runs["full"]["ok"] is False and runs["full"]["refusal_code"] == "member_not_found"
    assert runs["dataset:groups"]["refusal_code"] == "member_not_found"
    assert runs["dataset:events"]["ok"] is True and runs["dataset:events"]["items"]
    assert runs["full"]["refusal_detail"]["member"] == "groups.name"


def test_the_script_overrides_in_memory_only(tmp_path, db):
    import yaml
    doc = model_doc()
    model = tmp_path / "model.yaml"
    model.write_text(yaml.safe_dump(doc), encoding="utf-8")
    before = model.read_bytes()
    out = tmp_path / "o.json"
    assert dry_run_loader.main(["--model", str(model), "--duckdb", db, "--budget", "3",
                                "--timeout", "7", "--sampling", "on", "--out", str(out)]) == 0
    assert model.read_bytes() == before
    runs = {r["run"]: r for r in json.loads(out.read_text())["runs"]}
    assert runs["full"]["refusal_code"] == "loader_budget_exceeded"      # budget 3 is too small
    code, ok = _run_script(tmp_path, model_doc(), db, "--sampling", "on")
    full = next(r for r in ok["runs"] if r["run"] == "full")
    assert any(i["status"] == "skipped_unverified" for i in full["items"])
    code, off = _run_script(tmp_path, model_doc(), db, "--sampling", "off")
    assert all(i["status"] == "ok" for r in off["runs"] for i in r["items"])


def test_the_reduced_model_keeps_only_what_belongs_to_one_dataset():
    doc = model_doc()
    reduced = dry_run_loader.reduce_model(doc, "events")
    assert [d["name"] for d in reduced["datasets"]] == ["events"]
    assert reduced.get("relationships", []) == []
    data = h.ext_data(reduced)
    assert data["views"] == [] and data["tenant"]["default_view"] is None
    roles = {r["name"]: r for r in data["tenant"]["roles"]}
    assert roles["role_a"]["allowed_views"] == []
    assert len(data["tenant"]["row_grants"]) == 1
    only_groups = h.ext_data(dry_run_loader.reduce_model(doc, "groups"))
    assert only_groups["tenant"]["row_grants"] == []
    assert len(doc["datasets"]) == 2 and len(h.ext_data(doc)["views"]) == 1    # input untouched


# ---------- fan-out on the "one" side stays refused with accepted rows set ----------
def test_duckdb_fan_out_is_refused_even_with_accepted_rows_on_both_sides(tmp_path):
    db = make_db(tmp_path / "f.duckdb", dup_groups=True, dup_events=True)
    doc = model_doc()
    h.ext_data(doc["datasets"][0])["accepted_repeated_grain_rows"] = 1       # many side: true surplus
    one = doc["datasets"][1]
    h.ext_data(one)["grain_keys"] = ["group_id"]
    h.ext_data(one)["accepted_repeated_grain_rows"] = 1                      # one side: true surplus
    runner = runner_for(db)
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, runner)
    assert exc.value.code == "join_check_failed"
    assert exc.value.detail["duplicates"] == 1 and exc.value.detail["one_side"] == "groups"


def test_duckdb_fan_out_one_side_only_is_refused_too(tmp_path):
    db = make_db(tmp_path / "f.duckdb", dup_groups=True)
    doc = model_doc()
    one = doc["datasets"][1]
    h.ext_data(one)["grain_keys"] = ["group_id"]
    h.ext_data(one)["accepted_repeated_grain_rows"] = 1
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, runner_for(db))
    assert exc.value.code == "join_check_failed" and exc.value.detail["duplicates"] == 1


def test_duckdb_the_grain_check_itself_passes_before_the_join_refuses(tmp_path):
    """The accepted surplus is real: dropping the relationship makes the load pass, so the
    refusal above comes from the join check and not from the grain check."""
    db = make_db(tmp_path / "f.duckdb", dup_groups=True)
    doc = model_doc()
    h.ext_data(doc["datasets"][1])["grain_keys"] = ["group_id"]
    h.ext_data(doc["datasets"][1])["accepted_repeated_grain_rows"] = 1
    doc["relationships"] = []
    # Keep the view on its root dataset. The grain checks still cover
    # both datasets, without a view that promises an unavailable join.
    view = h.ext_data(doc)["views"][0]
    view["datasets"] = ["events"]
    view["dimensions"] = ["events.label"]
    report = load(doc, runner_for(db))
    assert any(i.name == "grain:groups" and i.status == "ok" for i in report.items)


def _one_relationship_doc(accepted: int) -> dict:
    """Alpha model, only the OneToMany relationship (the "one" side is `events_a`), the true
    surplus declared on both sides."""
    doc = alpha_doc()
    doc["relationships"] = [r for r in doc["relationships"] if r["name"] == "events_to_items"]
    view = h.ext_data(doc)["views"][0]
    view["datasets"] = ["events_a", "event_items_a"]
    view["dimensions"] = []
    for d in doc["datasets"]:
        if h.ext_data(d).get("grain_keys"):
            h.ext_data(d)["accepted_repeated_grain_rows"] = accepted
    return doc


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_fake_runner_fan_out_is_refused_with_accepted_rows_on_both_sides(dialect):
    runner = FakeRunner(dialect, dup=2, dup_join=4)      # grain surplus 2 matches; join sees 4
    e = fake_refusal(runner, _one_relationship_doc(2))
    assert e.code == "join_check_failed"
    assert e.detail["duplicates"] == 4 and e.detail["one_side"] == "events_a"
    # the grain check ran and passed first (a grain refusal would have a different code)
    assert any("GROUP BY" in s and "IS NOT NULL" not in s for s in runner.sql)


# ---------- the same on the Postgres fixture ----------
def test_postgres_fan_out_is_refused_with_accepted_rows_on_the_one_side(fx):
    import psycopg
    from phase_b.s1.runner import ReadOnlyRunner
    f_ds, f_col, t_ds, t_col, t_table = fx.meta["fan_out"]
    with psycopg.connect(fx.dsn) as conn:
        surplus = int(conn.execute(
            f"SELECT COALESCE(SUM(c - 1), 0) FROM (SELECT COUNT(*) AS c FROM {t_table} "
            f"GROUP BY {t_col}) g").fetchone()[0])
        nulls = conn.execute(f"SELECT COUNT(*) FROM {t_table} WHERE {t_col} IS NULL").fetchone()[0]
    assert surplus > 0 and nulls == 0
    doc = h.clone(h.read_doc(fx.model))
    doc["relationships"].append({
        "name": "fan_out_rel", "from": f_ds, "to": t_ds, "from_columns": [f_col],
        "to_columns": [t_col], "cardinality": "ManyToOne"})
    one = h.dataset(doc, t_ds)
    one.pop("primary_key", None)
    h.ext_data(one)["grain_keys"] = [t_col]
    h.ext_data(one)["accepted_repeated_grain_rows"] = surplus
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, ReadOnlyRunner(fx.dsn, budget=500))
    assert exc.value.code == "join_check_failed"
    assert exc.value.detail["duplicates"] == surplus and exc.value.detail["one_side"] == t_ds
