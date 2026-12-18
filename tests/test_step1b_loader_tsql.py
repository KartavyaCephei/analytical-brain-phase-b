"""Step 1b: the loader's check SQL runs on both dialects (Postgres and T-SQL / Fabric).

No network and no warehouse: a fake runner records each statement and returns canned rows.
Every recorded statement must pass the guard of its dialect and, for T-SQL, parse with sqlglot.
Synthetic fixture names only."""
from __future__ import annotations

import re

import psycopg
import pytest
import sqlglot

from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.fabric_runner import FabricError, category_of, type_probe_sql
from phase_b.s1.loader import load
from phase_b.s1.runner import assert_single_select
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h

_PG_ONLY = [r"\bLIMIT\b", r"\bMATERIALIZED\b", r"\bFILTER\b", r"::", r"\bpg_\w*", r"\btypcategory\b"]


class FakeRunner:
    """Records statements; answers from canned values chosen by the statement's shape."""

    def __init__(self, dialect: str, **canned):
        self.dialect = dialect
        self.sql: list[str] = []
        self.probes: list[list[tuple[str, str]]] = []
        self.closed = False
        self.dup, self.dup_join, self.nulls = 0, 0, 0
        self.overlap = (10, 10)
        self.categories = None            # None: one category for every probe
        self.fail_on: tuple[str, Exception] | None = None
        self.__dict__.update(canned)

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        assert_single_select(sql, dialect=self.dialect)          # the runner's own guard
        self.sql.append(sql)
        if self.fail_on and self.fail_on[0] in sql:
            raise self.fail_on[1]
        if "GROUP BY" in sql:
            return [(self.dup_join if "IS NOT NULL" in sql else self.dup,)]
        if "EXISTS" in sql:
            return [self.overlap]
        if "IS NULL" in sql:
            return [(self.nulls,)]
        return []

    def type_categories(self, probes, *, budget=None, timeout_seconds=None):
        self.probes.append(list(probes))
        return list(self.categories) if self.categories else ["N"] * len(probes)

    def close(self):
        self.closed = True


def _doc() -> dict:
    return h.clone(h.read_doc(FIXTURES / "alpha" / "model.yaml"))


def _fabric_err(**over) -> FabricError:
    return FabricError("fabric_query_failed", {"error_class": "ProgrammingError",
                                               "sqlstate": "42S22", **over})


def _pg_err() -> psycopg.Error:
    return psycopg.errors.UndefinedColumn("no such column")


def _refusal(runner, doc=None) -> LoaderRefusal:
    with pytest.raises(LoaderRefusal) as exc:
        load(doc or _doc(), runner)
    return exc.value


# ---------- the statements ----------
def test_tsql_statements_parse_and_have_no_postgres_syntax():
    runner = FakeRunner("tsql")
    report = load(_doc(), runner)
    assert runner.closed and runner.sql
    assert {i.name.split(":")[0] for i in report.items} >= {"members", "grain", "join", "measure"}
    for sql in runner.sql:
        assert sqlglot.parse(sql, read="tsql")
        assert_single_select(sql, dialect="tsql")
        for bad in _PG_ONLY:
            assert not re.search(bad, sql, re.I), (bad, sql)
        assert '"' not in sql                      # T-SQL quoting only
    assert any(s.startswith("SELECT TOP 0 ") for s in runner.sql)      # member check
    assert any(" EXISTS " in s for s in runner.sql)                    # overlap check
    assert runner.probes                                               # joins use the type probe


def test_tsql_sampling_uses_top():
    doc = _doc()
    h.tenant(doc)["warehouse_policy"]["loader_sampling"] = True
    runner = FakeRunner("tsql")
    load(doc, runner)
    assert any(re.search(r"SELECT TOP \d+ ", s) and "GROUP BY" in s for s in runner.sql)
    for sql in runner.sql:
        sqlglot.parse(sql, read="tsql")
        assert not re.search(r"\bLIMIT\b", sql, re.I)


def test_postgres_statements_still_pass_the_postgres_guard():
    runner = FakeRunner("postgres")
    load(_doc(), runner)
    for sql in runner.sql:
        assert_single_select(sql, dialect="postgres")
        assert not re.search(r"\bFILTER\b", sql)
    assert any(s.rstrip().endswith("LIMIT 0") for s in runner.sql)


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_ok_load_gives_the_same_items(dialect):
    names = [i.name for i in load(_doc(), FakeRunner(dialect)).items]
    assert names == [i.name for i in load(_doc(), FakeRunner("tsql")).items]


# ---------- the refusals behave the same on both dialects ----------
@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_non_unique_grain_key_is_refused_with_count(dialect):
    e = _refusal(FakeRunner(dialect, dup=3))
    assert e.code == "grain_keys_not_unique" and e.detail["duplicates"] == 3


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_null_grain_key_is_refused(dialect):
    e = _refusal(FakeRunner(dialect, nulls=2))
    assert e.code == "grain_key_null" and e.detail["null_rows"] == 2


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_low_join_overlap_is_refused(dialect):
    e = _refusal(FakeRunner(dialect, overlap=(10, 5)))
    assert e.code == "join_check_failed" and e.detail["overlap"] == 0.5


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_fan_out_on_the_one_side_is_refused(dialect):
    e = _refusal(FakeRunner(dialect, dup_join=4))
    assert e.code == "join_check_failed" and e.detail["duplicates"] == 4


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_join_type_mismatch_is_refused(dialect):
    e = _refusal(FakeRunner(dialect, categories=["N", "S"]))
    assert e.code == "join_check_failed" and "type_mismatch" in e.detail


@pytest.mark.parametrize("dialect,err", [("postgres", _pg_err()), ("tsql", _fabric_err())])
def test_failing_measure_gives_measure_check_failed(dialect, err):
    runner = FakeRunner(dialect)
    doc = _doc()
    met = next(m for d in doc["datasets"] for m in d.get("metrics", []))
    marker = "marker_col_xyz"
    met["expression"]["sql"] = f"sum({marker})"
    runner.fail_on = (marker, err)
    e = _refusal(runner, doc)
    assert e.code == "measure_check_failed"
    assert "error_class" in e.detail and e.detail["member"].endswith(met["name"])


def test_fabric_and_psycopg_errors_give_the_same_refusal_code():
    codes = []
    for dialect, err in (("postgres", _pg_err()), ("tsql", _fabric_err())):
        doc = _doc()
        met = next(m for d in doc["datasets"] for m in d.get("metrics", []))
        met["expression"]["sql"] = "sum(marker_col_xyz)"
        r = FakeRunner(dialect, fail_on=("marker_col_xyz", err))
        codes.append(_refusal(r, doc).code)
    assert codes[0] == codes[1] == "measure_check_failed"


def test_fabric_error_in_the_member_check_is_member_not_found():
    doc = _doc()
    d = next(d for d in doc["datasets"] if d.get("fields"))
    d["fields"][0]["expression"]["sql"] = "marker_col_xyz"
    r = FakeRunner("tsql", fail_on=("marker_col_xyz", _fabric_err()))
    e = _refusal(r, doc)
    assert e.code == "member_not_found" and e.detail["member"].endswith(d["fields"][0]["name"])


def test_fabric_connect_failure_is_not_turned_into_a_model_refusal():
    doc = _doc()
    met = next(m for d in doc["datasets"] for m in d.get("metrics", []))
    met["expression"]["sql"] = "sum(marker_col_xyz)"
    r = FakeRunner("tsql", fail_on=("marker_col_xyz",
                                    FabricError("fabric_connect_failed", {"sqlstate": "08001"})))
    assert _refusal(r, doc).code == "fabric_connect_failed"


def test_fabric_message_is_shown_only_for_schema_errors():
    doc = _doc()
    met = next(m for d in doc["datasets"] for m in d.get("metrics", []))
    met["expression"]["sql"] = "sum(marker_col_xyz)"
    for state, shown in (("42S22", True), ("22018", False)):
        r = FakeRunner("tsql", fail_on=("marker_col_xyz", _fabric_err(
            sqlstate=state, message="Invalid column name 'c'")))
        e = _refusal(r, doc)
        assert ("message" in e.detail) is shown and e.detail["sqlstate"] == state


# ---------- the T-SQL type probe (Fabric runner) ----------
def test_type_probe_sql_is_one_tsql_select_without_postgres_syntax():
    sql = type_probe_sql([("[dbo].[t1]", "(\nk\n)"), ("[dbo].[t2]", "(\nk2\n)")])
    assert sqlglot.parse(sql, read="tsql")
    assert_single_select(sql, dialect="tsql")
    assert sql.count("TOP 0") == 2
    for bad in _PG_ONLY:
        assert not re.search(bad, sql, re.I)


def test_pyodbc_type_codes_map_to_the_postgres_categories():
    import datetime
    import decimal

    assert [category_of(t) for t in (int, float, decimal.Decimal)] == ["N", "N", "N"]
    assert category_of(str) == "S" and category_of(bool) == "B"
    assert {category_of(t) for t in (datetime.datetime, datetime.date, datetime.time)} == {"D"}
    assert category_of(bytes) == "U"
