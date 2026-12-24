"""Onboarding items, block D, step 8: value meanings (VAL-1 to VAL-26, spec block D.2). Hand-written rows in throw-away
copies of the made-up company "shop"; expected numbers are those of the spec or are counted by hand from the rows.
Postgres proves the numbers; T-SQL is text only (D.7). Fake planner, no live model, no client data."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace

import psycopg
import pytest
import yaml

from phase_b import config
from phase_b.contracts.beside import ConfirmedNumber, DataProblem, Event, Place
from phase_b.contracts.ir import Compare, Filter, IRv1, RuleUse, TimeRange
from phase_b.contracts.plan import CrossFactCombine
from phase_b.db import connect
from phase_b.engine import period_sides
from phase_b.engine import capabilities as cap
from phase_b.engine.cube import translate
from phase_b.engine.cube.live_lookup import CubeLiveLookup
from phase_b.engine.crossview import run_crossview
from phase_b.engine.cube.process import CubeProcess
from phase_b.engine.hidden import Fewer
from phase_b.flow import b6_resolve, problems, routes
from phase_b.gateway.guard import add_row_limit, check
from phase_b.index import policy, s2, s3
from phase_b.index.distinct import GatewayDistinctSource
from phase_b.index.s2 import StubLiveLookup
from phase_b.llm.fake_adapter import RecordedLLM
from phase_b.offline import confirmed, data_problems
from phase_b.offline.engine_runner import EngineRunner
from phase_b.s1 import beside, item_checks, loader
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.companies import load_company, warehouse
from tests.fixtures.fake_embed import fake_embed
from tests.step3b_common import admin_dsn_of, ctx, engine_for, gateway, new_tenant, ref, user
from tests.test_items_honest import NEUTRAL
from tests.test_step4c_turn_e2e import Harness, sq

pytest_plugins = ("tests.test_step4c_turn_e2e",)          # keys, _auth_env

VIEW, TABLE = "shopping", "shop_orders2"
STATUS, REGION = f"{TABLE}.status_code", f"{TABLE}.region"
ORDERS = f"{TABLE}.order_count"
CUSTOMER, ORDER_NO = f"{TABLE}.customer_ref", f"{TABLE}.order_no"
MEANINGS = {"Cancelled": ["C", "CANC"], "Delivered": ["D"]}
# D.2, the eight rows, in order
SPEC_ROWS = ["C", "CANC", " c ", "Cancelled", "D", "P", None, ""]
BY_STATUS = {"Cancelled": 4, "Delivered": 1, "P": 1, None: 1, "": 1}


def vm():
    """The new module, imported where it is used: without it, the other tests of this file still run."""
    from phase_b.s1 import value_meaning
    return value_meaning


def flat(text: str) -> str:
    return " ".join(text.split())


class Recorder:
    """Takes the place of a runner (and of the loader's `run`): keeps the SQL, answers nothing."""

    def __init__(self, dialect: str = "postgres"):
        self.dialect, self.sent = dialect, []

    def run(self, sql: str, *a, **k):
        self.sent.append(sql)
        return [(1,)] if sql.startswith("SELECT COUNT") else []

    __call__ = run


# ================================================================ the warehouse and the models
@contextmanager
def shop(statuses: list, customers: list | None = None):
    """A throw-away shop whose table of orders holds one row for each given stored status."""
    with warehouse("shop", config.ADMIN_DSN) as dsn:
        with psycopg.connect(admin_dsn_of(dsn), autocommit=True) as conn:
            conn.execute("ALTER TABLE wh_shop.shop_orders2 ALTER COLUMN status_code DROP NOT NULL")
            conn.execute("TRUNCATE wh_shop.shop_orders2")
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO wh_shop.shop_orders2 VALUES (%s, %s, %s, %s, 'North', %s, 10.00)",
                    [(n, customers[n - 1] if customers else f"K{n}", date(2025, 3, n), date(2025, 3, n), s)
                     for n, s in enumerate(statuses, 1)])
        yield dsn


def items_doc() -> dict:
    return load_company("shop", None, items=True).model


def meanings(doc: dict, member: str, value: dict) -> dict:
    """Value meanings on one column (and a dimension entry, where the column has none)."""
    f = h.field(doc, *member.split("."))
    f.setdefault("dimension", {})
    if not f.get("nonportable_extensions"):
        f["nonportable_extensions"] = [{"vendor_name": "CEPHEI", "data": {}}]
    h.ext_data(f).setdefault("dimension", {})["dirty_value_map"] = value
    return doc


def main_doc(value: dict | None = MEANINGS) -> dict:
    """The shop with its value meanings, without the other items (their gates are not the subject here), and with two
    users whose right is one stored status."""
    doc = items_doc()
    for met in h.dataset(doc, TABLE)["metrics"]:
        data = h.ext_data(met)
        data.pop("date", None)
        data.pop("benchmarks", None)
    h.ext_data(doc).pop("calculated_rules")
    h.ext_data(h.field(doc, TABLE, "status_code"))["field"] = {"row_filterable": True}
    if value is None:
        h.ext_data(h.field(doc, TABLE, "status_code"))["dimension"].pop("dirty_value_map")
    else:
        meanings(doc, STATUS, value)
    tenant = h.tenant(doc)
    tenant["calendar"].update(fiscal_year_label="end_year", week_start="mon")     # a whole turn needs both keys
    for code in ("C", "D"):
        tenant["roles"].append({"name": f"status_{code}", "access_scope": "grants", "allowed_views": [VIEW]})
        tenant["row_grants"].append({"role": f"status_{code}", "dataset": {"parts": ["wh_shop", TABLE]},
                                     "column": "status_code", "op": "eq", "value_source": "literal",
                                     "values": [code]})
    return doc


def shopping(doc: dict) -> dict:
    return next(v for v in h.views(doc) if v["name"] == VIEW)


@pytest.fixture(scope="module")
def dsn():
    with shop(SPEC_ROWS) as found:
        yield found


@pytest.fixture(scope="module")
def proc(dsn):
    p = CubeProcess(dsn).start()
    try:
        yield p
    finally:
        p.stop()


@contextmanager
def engine_of(proc, dsn, pb_db, doc: dict):
    engine, runner = engine_for(proc, dsn, pb_db)
    tenant = new_tenant()
    engine.register(tenant, 1, doc)
    try:
        yield SimpleNamespace(engine=engine, tenant=tenant)
    finally:
        runner.close()


@pytest.fixture(scope="module")
def main(proc, dsn, pb_db):
    with engine_of(proc, dsn, pb_db, main_doc()) as e:
        yield e


def plan(*filters: Filter, measure: str = ORDERS, dims=(), **kw) -> IRv1:
    return IRv1(view=VIEW, measures=[measure], dimensions=list(dims), filters=list(filters),
                time=TimeRange(kind="all_time"), **kw)


def on_status(op: str, *values: str, **kw) -> Filter:
    return Filter(member=STATUS, op=op, values=list(values), **kw)


def run(e, ir: IRv1, role: str = "store_owner"):
    return asyncio.run(e.engine.run(ir, user(e.tenant, role), ctx(e.tenant)))


def rows(e, ir: IRv1, role: str = "store_owner") -> list[tuple]:
    res = run(e, ir, role)
    assert res.status == "ok", res
    return [tuple(r) for r in res.rows]


def count(e, *filters: Filter, role: str = "store_owner") -> int:
    return int(rows(e, plan(*filters), role)[0][0])


def by(e, member: str = STATUS, measure: str = ORDERS, role: str = "store_owner", **kw) -> dict:
    res = run(e, plan(measure=measure, dims=[member], **kw), role)
    assert res.status == "ok", res
    at, value = res.columns.index(member), res.columns.index(measure)
    return {r[at]: int(r[value]) for r in res.rows}


# ================================================================ the data itself (guards: hand-written SQL only)
POSTGRES_TEXT = """CASE WHEN LOWER(TRIM(CAST(status_code AS TEXT))) IN ('cancelled', 'c', 'canc') THEN 'Cancelled'
     WHEN LOWER(TRIM(CAST(status_code AS TEXT))) IN ('delivered', 'd') THEN 'Delivered'
     ELSE CAST(status_code AS TEXT) END"""
TSQL_TEXT = """CASE WHEN LOWER(LTRIM(RTRIM(CAST(status_code AS NVARCHAR(4000))))) IN (N'cancelled', N'c', N'canc') THEN N'Cancelled'
     WHEN LOWER(LTRIM(RTRIM(CAST(status_code AS NVARCHAR(4000))))) IN (N'delivered', N'd') THEN N'Delivered'
     ELSE CAST(status_code AS NVARCHAR(4000)) END"""
TEXTS = {"postgres": POSTGRES_TEXT, "tsql": TSQL_TEXT}


NO_TRIM = ("CASE WHEN status_code IN ('Cancelled', 'C', 'CANC') THEN 'Cancelled' "
           "WHEN status_code IN ('Delivered', 'D') THEN 'Delivered' ELSE status_code END")


def test_the_expected_numbers_and_the_wrong_builds_differ(dsn):
    """VAL-1, VAL-2, VAL-9, VAL-12: the table of the spec on its eight rows, with the SQL of the spec; each wrong build
    that the spec names gives another number."""
    def grouped(expression: str) -> dict:
        return dict(ref(dsn, f"SELECT {expression}, COUNT(*) FROM wh_shop.shop_orders2 GROUP BY 1"))

    def counted(condition: str) -> int:
        return ref(dsn, f"SELECT COUNT(*) FROM wh_shop.shop_orders2 WHERE {condition}")[0][0]

    word = f"({POSTGRES_TEXT})"
    assert grouped(word) == BY_STATUS
    assert (grouped(NO_TRIM)["Cancelled"], grouped(NO_TRIM)[" c "]) == (3, 1)          # no trim, no lower case
    assert len([k for k in grouped("status_code") if k]) >= 6                           # codes shown raw
    assert grouped(f"COALESCE({word}, '')")[""] == 2                                    # NULL and empty joined
    assert counted("status_code = 'Cancelled'") == 1                                    # filter on the raw column
    assert counted(f"{word} = 'CANC'") == 0                                             # without to_word
    assert counted(f"{word} <> 'Cancelled'") == 3                                       # NULL lost
    assert counted(f"{word} <> 'Cancelled' OR status_code IS NULL") == 4
    assert len(ref(dsn, "SELECT DISTINCT status_code FROM wh_shop.shop_orders2 WHERE status_code IS NOT NULL")) == 7
    assert counted(f"{word} = 'Cancelled'") == 4 and counted("status_code = 'C'") == 1  # a right on the word: 4


# ================================================================ the one expression
@pytest.mark.parametrize("text, form", [
    ("  CaNc  ", "canc"), ("In  Transit", "in  transit"), ("\tC\t", "\tc\t"), ("É1", "é1"), ("", ""),
])
def test_the_match_form(text, form):
    """VAL-3, VAL-6: only spaces at the ends go; inner spaces and other characters stay."""
    assert vm().match_form(text) == form


@pytest.mark.parametrize("value, word", [
    ("C", "Cancelled"), (" canc ", "Cancelled"), ("CANCELLED", "Cancelled"), ("Cancelled", "Cancelled"),
    ("d", "Delivered"), ("P", "P"), (" P ", " P "), ("", ""), ("in  transit", "in  transit"),
])
def test_to_word(value, word):
    """VAL-2, VAL-3, VAL-12: a value without a meaning is unchanged; doing it twice gives the same."""
    assert vm().to_word(MEANINGS, value) == word == vm().to_word(MEANINGS, vm().to_word(MEANINGS, value))


@pytest.mark.parametrize("dialect", TEXTS)
def test_the_expression_of_the_spec(dialect):
    """VAL-1, VAL-4: one WHEN for each word in the order of the model; literals, no parameter."""
    assert flat(vm().business_sql("status_code", MEANINGS, dialect)) == flat(TEXTS[dialect])


@pytest.mark.parametrize("dialect, text", [("postgres", "'Won' || CHR(39) || 't ship'"),
                                           ("tsql", "N'Won' + NCHAR(39) + N't ship'")])
def test_the_word_with_a_quote(dialect, text):
    """VAL-5: the example of the spec."""
    assert text in vm().business_sql("status_code", {"Won't ship": ["W"]}, dialect)


# ---------------------------------------------------------------- the compiled text
@pytest.mark.parametrize("warehouse_kind, dialect", [("postgres", "postgres"), ("mssql", "tsql")])
def test_cube_compiles_the_expression(warehouse_kind, dialect):
    """VAL-1, VAL-4, VAL-7, D.7: what a T-SQL test proves is the text only (compile, SEC-3, gateway guard, the text of
    our own part). No T-SQL result is calculated."""
    from phase_b.engine.cube.engine import CubeEngine
    address = "host=127.0.0.1 port=1 dbname=x user=x password=x" if warehouse_kind == "postgres" else None
    with CubeProcess(address, engine=warehouse_kind) as process:
        engine = CubeEngine(process, lambda: None)
        engine.register("t1", 1, main_doc())
        cq = engine.compile(plan(dims=[STATUS]), user("t1", "status_C"), ctx("t1"))    # SEC-3 runs inside
    check(cq.sql, dialect)
    add_row_limit(cq.sql, dialect, 10)
    bare = re.sub(r'[\["]?\w+[\]"]?\.[\["]status_code[\]"]', "status_code", flat(cq.sql))
    assert flat(TEXTS[dialect]) in bare
    condition = bare.split(" WHERE ", 1)[1]                          # VAL-9: the right is on the raw column
    assert re.search(r"status_code (= |IN \()(\$1|\?|@_1|%s)", condition), condition
    assert list(cq.params) == ["C"]


# ---------------------------------------------------------------- the SQL that we write ourselves, in T-SQL
def bare(sql: str) -> str:
    """One line, without the brackets that the loaded model puts around the expression of a column."""
    return re.sub(r"\(\s*status_code\s*\)", "status_code", flat(sql))


def test_the_value_list_writes_tsql():
    """VAL-8, VAL-9, VAL-12, D.7: text only. The word in SELECT and in the user's filter, the right on the raw
    column."""
    doc = main_doc()
    who_ = user("t1", "status_C")
    source = GatewayDistinctSource(None, ctx("t1"), doc, dialect="tsql")
    sql, params = source._query(user=who_, view=VIEW, dimension=STATUS, filters=[on_status("eq", "CANC")],
                                predicates=policy.value_predicates(doc, who_, STATUS), limit=10)
    assert bare(sql).count(flat(TSQL_TEXT)) >= 2, sql
    assert "status_code IN (?)" in bare(sql) and params == ["Cancelled", "C"]
    check(sql, "tsql")


def test_the_value_index_writes_tsql(pb_db, app_conn):
    """VAL-8, D.7: text only. Count, values and tags of the word, in the dialect of the runner."""
    recorder = Recorder("tsql")
    s2.build_value_index(app_conn, new_tenant(), 1, main_doc(), recorder)
    app_conn.rollback()
    worded = [bare(q) for q in recorder.sent if "CASE" in q]
    assert len(worded) >= 3 and all(flat(TSQL_TEXT) in q for q in worded), recorder.sent
    assert not any("AS TEXT" in q for q in recorder.sent)


def test_the_load_report_asks_in_tsql():
    """VAL-22 (CHK-11), D.7: text only."""
    run_ = Recorder("tsql")
    item_checks.check_values(loader._Model(main_doc(), "tsql"), run_, False, loader.LoadItem, loader._rows)
    assert any(flat(TSQL_TEXT) in bare(q) for q in run_.sent), run_.sent


# ================================================================ VAL-7: split, sort, filters on the eight rows
def test_rows_by_status(main):
    """VAL-1, VAL-2, VAL-3, VAL-7: blank and empty text are not joined."""
    assert by(main) == BY_STATUS


def test_the_split_is_sorted_by_the_word(main):
    """VAL-7."""
    found = rows(main, plan(dims=[STATUS], order_by=[(STATUS, "asc")]))
    assert [r[0] for r in found] == ["", "Cancelled", "Delivered", "P", None]


@pytest.mark.parametrize("filter_, expected", [
    (on_status("eq", "Cancelled"), 4), (on_status("eq", "CANC"), 4), (on_status("eq", " canc "), 4),
    (on_status("in", "C", "d"), 5), (on_status("neq", "Cancelled"), 4), (on_status("neq", "c"), 4),
    (on_status("neq", "Cancelled", null_policy="exclude"), 3), (on_status("not_in", "CANC", "D"), 3),
    (on_status("contains", "ancel"), 4), (on_status("contains", "canc"), 4),
], ids=["word", "stored_code", "spaces_and_case", "in", "not_word", "not_code", "not_without_blank", "not_in",
        "contains_part_of_word", "contains_searches_the_word"])
def test_filters_on_a_column_with_meanings(main, filter_, expected):
    """VAL-7, VAL-12, VAL-14, VAL-16."""
    assert count(main, filter_) == expected


@pytest.mark.parametrize("op, expected", [("is_null", 1), ("is_not_null", 7)])
def test_the_blank_filters_stay(main, op, expected):
    """VAL-2, VAL-16. Guard: passes today."""
    assert count(main, on_status(op)) == expected


ORDERING = [("gt", ["C"]), ("gte", ["C"]), ("lt", ["C"]), ("lte", ["C"]), ("between", ["C", "D"])]


@pytest.mark.parametrize("op, values", ORDERING, ids=[o for o, _ in ORDERING])
def test_the_translator_refuses_an_order_of_words(main, op, values):
    """VAL-16."""
    res = run(main, plan(on_status(op, *values)))
    assert (res.error_code, res.rows) == ("value_meaning_order", [])


def test_an_order_filter_on_a_column_without_meanings_runs(main):
    """VAL-16, the nearest allowed case. Guard."""
    assert count(main, Filter(member=REGION, op="gt", values=["A"])) == 8


def test_an_area_filter_with_a_stored_code(proc, dsn, pb_db):
    """VAL-12, VAL-13: the fixed filter of a published version goes through to_word; the model is not rewritten."""
    doc = main_doc()
    shopping(doc)["ext"]["default_filters"] = [
        {"filter": {"member": STATUS, "op": "eq", "values": ["CANC"]}, "overridable": False}]
    with engine_of(proc, dsn, pb_db, doc) as e:
        assert count(e) == 4
    assert shopping(doc)["ext"]["default_filters"][0]["filter"]["values"] == ["CANC"]


def test_a_formula_reads_the_stored_values(proc, dsn, pb_db):
    """VAL-11: COUNT(DISTINCT column) counts stored values (7; over words it would be 4)."""
    codes = f"{TABLE}.codes"
    doc = main_doc()
    h.dataset(doc, TABLE)["metrics"].append(
        {"name": "codes", "expression": {"sql": "COUNT(DISTINCT status_code)"}, "datatype": "Integer",
         "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"additivity": "non_additive"}}]})
    shopping(doc)["measures"].append(codes)
    with engine_of(proc, dsn, pb_db, doc) as e:
        assert int(rows(e, plan(measure=codes))[0][0]) == 7
        assert by(e, measure=codes) == {"Cancelled": 4, "Delivered": 1, "P": 1, None: 0, "": 1}


def test_an_integer_column_with_meanings_is_a_text(proc, dsn, pb_db):
    """VAL-1, VAL-7, VAL-20: the word is shown; a value without a meaning is the stored value as text."""
    doc = meanings(main_doc(), ORDER_NO, {"First": ["1"]})
    shopping(doc)["dimensions"].append(ORDER_NO)
    with engine_of(proc, dsn, pb_db, doc) as e:
        assert by(e, ORDER_NO) == {"First": 1, **{str(n): 1 for n in range(2, 9)}}


# ---------------------------------------------------------------- VAL-7 to VAL-11: only the dimension changes
def _cubes(doc: dict) -> dict:
    return next(c for c in yaml.safe_load(translate.to_cube_model(doc))["cubes"] if c["name"] == TABLE)


def test_only_the_dimension_holds_the_word():
    """VAL-7, VAL-9, VAL-10, VAL-11: rights, keys, joins and formulas keep the stored value."""
    def doc(with_meanings: bool) -> dict:
        d = main_doc(MEANINGS if with_meanings else None)
        meanings(d, ORDER_NO, {"First": ["1"]} if with_meanings else {})
        shopping(d)["dimensions"].append(ORDER_NO)
        d["relationships"].append({"name": "shop_order_to_order", "from": TABLE, "to": "orders",
                                   "from_columns": ["order_no"], "to_columns": ["order_no"],
                                   "cardinality": "ManyToOne"})
        h.ext_data(h.metric(d, TABLE, "order_value_total"))["currency_column"] = "status_code"
        h.ext_data(h.field(d, TABLE, "order_no"))["field"] = {"row_filterable": True}
        h.tenant(d)["row_grants"].append(
            {"role": "status_C", "dataset": {"parts": ["wh_shop", TABLE]}, "column": "order_no", "op": "eq",
             "value_source": "literal", "values": ["1"]})
        return d

    plain, worded = _cubes(doc(False)), _cubes(doc(True))
    assert plain["joins"] and any("status_code" in str(m) for m in plain["measures"])      # a join and a guard
    assert {k: v for k, v in plain.items() if k != "dimensions"} == \
        {k: v for k, v in worded.items() if k != "dimensions"}
    before, after = ({d["name"]: d for d in c["dimensions"]} for c in (plain, worded))
    assert before.keys() == after.keys()
    assert {n for n in before if before[n] != after[n]} == {"status_code", "order_no"}
    assert after["order_no"]["type"] == after["status_code"]["type"] == "string"
    assert after["status_code"]["sql"].startswith("CASE ")
    assert after[f"rls__{TABLE}__order_no"]["type"] == "number"


# ================================================================ VAL-9: rights on the stored value
@pytest.mark.parametrize("role, expected", [("status_C", {"Cancelled": 1}), ("status_D", {"Delivered": 1})])
def test_a_right_is_on_the_stored_value(main, role, expected):
    """VAL-9: a right on the word would give 4 rows for the right C, a leak."""
    assert by(main, role=role) == expected


# ================================================================ VAL-5, VAL-6: special characters
SPECIAL = {"quote": "'", "two_dashes": "--", "comment_open": "/*", "brace_open": "{", "brace_close": "}",
           "percent": "%", "question_mark": "?", "dollar": "$1", "at": "@_1", "backslash": "\\", "backtick": "`"}
ODD_MEANINGS = {f"Word {c} {key}": [f"v{c}{key}"] for key, c in SPECIAL.items()}
ODD_MEANINGS["Made"] = ["é1"]
ODD_STORED = [v[0] for k, v in ODD_MEANINGS.items() if k != "Made"] + ["É1"]


@pytest.fixture(scope="module")
def odd(pb_db):
    """One warehouse with one row per special stored value: the split once, and one filter on each word."""
    with shop(ODD_STORED) as found:
        process = CubeProcess(found).start()
        try:
            with engine_of(process, found, pb_db, main_doc(ODD_MEANINGS)) as e:
                split = by(e)
                filtered = {word: run(e, plan(on_status("eq", word))) for word in ODD_MEANINGS}
        finally:
            process.stop()
    return SimpleNamespace(split=split, filtered=filtered)


@pytest.mark.parametrize("key", SPECIAL)
def test_a_question_runs_with_a_special_character(odd, key):
    """VAL-5: as a word and as a stored value, the question runs and the word is shown exactly."""
    word = f"Word {SPECIAL[key]} {key}"
    assert odd.split.get(word) == 1
    assert (odd.filtered[word].status, [int(r[0]) for r in odd.filtered[word].rows]) == ("ok", [1])


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
@pytest.mark.parametrize("key", SPECIAL)
def test_a_special_character_never_stands_in_the_sql(key, dialect):
    """VAL-5: inside a literal stand only letters, digits, space and underscore."""
    c = SPECIAL[key]
    text = vm().business_sql("status_code", {f"Word {c} end": [f"v{c}end"]}, dialect)
    literals = re.findall(r"'([^']*)'", text)
    assert literals and all(re.fullmatch(r"[\w ]*", x) for x in literals), text
    assert not any(bad in text for bad in ("--", "/*", "{", "}", "%", "?", "$", "@", "\\", "`"))


@pytest.mark.parametrize("stored", ["é1", "É1", " É1 "])
@pytest.mark.parametrize("collation", ['COLLATE "default"', 'COLLATE "C"'], ids=["full_lower", "lower_a_to_z_only"])
def test_letters_outside_a_to_z(dsn, stored, collation):
    """VAL-6: also in a database whose LOWER changes only A to Z (collation C)."""
    expression = vm().business_sql(f"v {collation}", {"Made": ["é1"]}, "postgres")
    with psycopg.connect(dsn) as conn:
        assert conn.execute(f"SELECT {expression} FROM (SELECT CAST(%s AS text) AS v) t", (stored,)).fetchone() \
            == ("Made",)


def test_a_stored_value_with_a_capital_accent_through_the_engine(odd):
    """VAL-6."""
    assert odd.split.get("Made") == 1


# ================================================================ VAL-3, VAL-22: inner spaces and CHK-11
SPACED_STORED = ["in transit", "in  transit", "Cancelled", "Delivered", "C", "P"]
SPACED_MEANINGS = {"Moving": ["IN TRANSIT"], "Cancelled": ["C"], "Delivered": ["D"]}


@pytest.fixture(scope="module")
def spaced():
    with shop(SPACED_STORED) as found:
        yield found


def test_two_inner_spaces_are_not_matched(spaced, pb_db):
    """VAL-3."""
    process = CubeProcess(spaced).start()
    try:
        with engine_of(process, spaced, pb_db, main_doc(SPACED_MEANINGS)) as e:
            assert by(e) == {"Moving": 1, "in  transit": 1, "Cancelled": 2, "Delivered": 1, "P": 1}
    finally:
        process.stop()


def test_the_load_report_counts_what_the_sql_does_not_cover(spaced):
    """VAL-22 (CHK-11), VAL-3: the two results that are no business word are 'in  transit' and 'P'. A stored value that
    is itself the word is covered."""
    report = load(main_doc(SPACED_MEANINGS), ReadOnlyRunner(spaced, budget=500))
    lines = [i for i in report.items if i.name.startswith("value_without_meaning:")]
    assert [i.name for i in lines] == [f"value_without_meaning:{STATUS}"]
    assert re.search(r"\b2\b", lines[0].evidence) and "transit" not in lines[0].evidence, lines[0].evidence


# ================================================================ VAL-8, VAL-9, VAL-14: value index and value list
@pytest.fixture(scope="module")
def indexed(dsn, pb_db):
    return w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, main_doc(), index=True)


def who(pub, role: str = "store_owner"):
    return user(pub.tenant, role)


def look(app_conn, pub, term: str, role: str = "store_owner", live=None, member: str = STATUS) -> list[str]:
    return s2.lookup_values(member, term, pub.manifest, who(pub, role), live or StubLiveLookup(), conn=app_conn,
                            tenant_id=pub.tenant, version=pub.version)


def scan(app_conn, pub, text: str, role: str = "store_owner") -> list[tuple]:
    hits = s2.scan(app_conn, pub.tenant, pub.version, text, [], pub.manifest, who(pub, role))
    return [(x.dimension_id, x.value, text[x.start:x.end]) for x in hits if x.dimension_id == STATUS]


def test_the_index_holds_words_with_the_tags_of_all_their_stored_values(indexed, app_conn):
    """VAL-8, VAL-9: a user sees a word when one row of it is visible; the tags are stored values."""
    with connect.tenant_scope(app_conn, indexed.tenant):
        found = dict(app_conn.execute(
            "SELECT value, policy_tags FROM phase_b.value_index WHERE tenant_id = %s AND model_version = %s "
            "AND dimension_id = %s", (indexed.tenant, indexed.version, STATUS)).fetchall())
    assert {word: sorted(tags[STATUS]) for word, tags in found.items()} == {
        "Cancelled": sorted(["C", "CANC", " c ", "Cancelled"]), "Delivered": ["D"], "P": ["P"]}


@pytest.mark.parametrize("term, asked", [("CANC", "CANC"), ("canc", "canc"), ("cancelled", "cancelled")])
def test_a_code_in_the_question_finds_the_word(indexed, app_conn, term, asked):
    """VAL-8, VAL-14."""
    assert scan(app_conn, indexed, f"orders with status {term}") == [(STATUS, "Cancelled", asked)]


@pytest.mark.parametrize("term", ["Cancelled", "CANC", " c ", "C"])
def test_the_value_lookup_gives_the_word(indexed, app_conn, term):
    """VAL-8, VAL-14: no stored code is named."""
    assert look(app_conn, indexed, term) == ["Cancelled"]


def _resolve(app_conn, pub, given: str, role: str = "store_owner"):
    loaded = SimpleNamespace(manifest=pub.manifest, user=who(pub, role), tenant_id=pub.tenant,
                             model_version=pub.version, settings={})
    result, = b6_resolve.resolve_values(plan(on_status("eq", given)), loaded, conn=app_conn, live=StubLiveLookup())
    return result


@pytest.mark.parametrize("given", ["CANC", "c", "Cancelled"])
def test_b6_resolves_a_code_to_the_word(indexed, app_conn, given):
    """VAL-14."""
    result = _resolve(app_conn, indexed, given)
    assert (result.status, list(result.items[0].candidates or [])) == ("ok", []), result
    assert result.items[0].value == "Cancelled"


def test_a_user_with_the_right_on_a_stored_code_finds_the_word(indexed, app_conn):
    """VAL-9."""
    assert look(app_conn, indexed, "Cancelled", "status_C") == ["Cancelled"]
    assert scan(app_conn, indexed, "cancelled orders", "status_C") == [(STATUS, "Cancelled", "cancelled")]


@pytest.mark.parametrize("term", ["Cancelled", "CANC", "xyz"])
def test_a_code_the_user_may_not_see_looks_unknown(indexed, app_conn, term):
    """VAL-23: the right is D. Guard: passes today."""
    assert look(app_conn, indexed, term, "status_D") == []
    assert scan(app_conn, indexed, f"orders with status {term}", "status_D") == []
    result = _resolve(app_conn, indexed, term, "status_D")
    assert (result.status, result.items[0].value) == ("no_match", term)


def test_a_live_dimension_is_searched_with_the_word(dsn, pb_db, app_conn):
    """VAL-14: lookup_values turns the code into the word before the live lookup."""
    doc = main_doc()
    h.ext_data(h.field(doc, TABLE, "status_code"))["dimension"]["lookup_mode"] = "live"
    pub = w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, doc, index=True)
    live = StubLiveLookup({STATUS: ["Cancelled"]})
    assert look(app_conn, pub, "CANC", live=live) == ["Cancelled"]
    assert [term for _, term, _ in live.calls] == ["Cancelled"]


def test_the_live_search_finds_the_word(main):
    """VAL-7: no stored row holds the letters "deliv"."""
    live = CubeLiveLookup(main.engine, ctx(main.tenant))
    assert live.lookup(STATUS, "deliv", user(main.tenant, "store_owner")) == ["Delivered"]


def test_the_number_of_words_decides_the_route(dsn, pb_db, app_conn):
    """VAL-8: 4 words (with the empty text) against 7 stored texts, with a cap of 4."""
    doc = main_doc()
    h.ext_data(h.field(doc, TABLE, "status_code"))["dimension"]["cardinality_cap"] = 4
    pub = w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, doc, index=True)
    assert s2.route(pub.manifest, STATUS, conn=app_conn, tenant_id=pub.tenant, version=pub.version) == "indexed"


def value_list(dsn, pb_db, doc: dict, role: str = "store_owner", dimension: str = STATUS, filters=()) -> list:
    tenant = new_tenant()
    who_ = user(tenant, role)
    runner = ReadOnlyRunner(dsn, budget=100)
    try:
        source = GatewayDistinctSource(gateway(runner, pb_db), ctx(tenant), doc)
        return list(source.fetch(user=who_, view=VIEW, dimension=dimension, filters=list(filters),
                                 predicates=policy.value_predicates(doc, who_, dimension), limit=50))
    finally:
        runner.close()


@pytest.mark.parametrize("role, expected", [
    ("store_owner", ["", "Cancelled", "Delivered", "P"]), ("status_C", ["Cancelled"]), ("status_D", ["Delivered"]),
])
def test_the_value_list(dsn, pb_db, role, expected):
    """VAL-8, VAL-9. The SQL of the list also gives the blank row (None) today; it is left aside here."""
    assert sorted(v for v in value_list(dsn, pb_db, main_doc(), role) if v is not None) == expected


@pytest.mark.parametrize("filter_, expected", [
    (on_status("eq", "CANC"), ["K1", "K2", "K3", "K4"]), (on_status("in", "d", "P"), ["K5", "K6"]),
    (on_status("neq", "Cancelled"), ["K5", "K6", "K7", "K8"]),
], ids=["code", "in", "not_word"])
def test_the_user_filters_of_the_value_list(dsn, pb_db, filter_, expected):
    """VAL-8, VAL-12."""
    assert value_list(dsn, pb_db, main_doc(), dimension=CUSTOMER, filters=[filter_]) == expected


@pytest.mark.parametrize("op, values", ORDERING, ids=[o for o, _ in ORDERING])
def test_the_value_list_refuses_an_order_of_words(dsn, pb_db, op, values):
    """VAL-16."""
    with pytest.raises(Exception, match="value_meaning_order"):
        value_list(dsn, pb_db, main_doc(), dimension=CUSTOMER, filters=[on_status(op, *values)])


# ================================================================ VAL-15: approved examples
EXAMPLE = "how many cancelled orders"


@pytest.fixture(scope="module")
def approved(indexed, pb_db):
    """One approved example of before, with the stored code in its filter."""
    conn = connect.connect_app(pb_db)
    try:
        payload = {"view": VIEW, "members": [ORDERS, STATUS], "filters": [{"member": STATUS, "values": ["C"]}]}
        s3.add_candidate(conn, indexed.tenant, "q_code", EXAMPLE, payload, fake_embed)
        s3.approve(conn, indexed.tenant, "q_code")
        conn.commit()
    finally:
        conn.close()
    return indexed


@pytest.mark.parametrize("role, found", [("store_owner", True), ("status_C", True), ("status_D", False)])
def test_an_approved_example_with_a_stored_code(approved, app_conn, role, found):
    """VAL-15: looked up by its word; the example given to the AI holds the word."""
    got = s3.search(app_conn, approved.tenant, approved.version, fake_embed([EXAMPLE])[0], approved.manifest,
                    who(approved, role))
    assert [x["payload"]["filters"] for x in got] == \
        ([[{"member": STATUS, "values": ["Cancelled"]}]] if found else [])


# ================================================================ a whole turn
@pytest.fixture(scope="module")
def turn_world(indexed, proc, dsn, pb_db):
    engine, runner = engine_for(proc, dsn, pb_db)
    engine.register(indexed.tenant, indexed.version, indexed.manifest)
    try:
        yield SimpleNamespace(name="shop", tenant=indexed.tenant, role="store_owner", eng=engine,
                              w=SimpleNamespace(view=VIEW, measure=ORDERS))
    finally:
        runner.close()


@pytest.fixture
def ask(turn_world, monkeypatch, pb_db, keys):
    harness = Harness(turn_world, monkeypatch, pb_db, keys)

    def one(ir: IRv1, question: str):
        card, = harness.run(sq(1, plans=[ir], span=question), question=question).answers
        return harness, card

    return one


@pytest.mark.parametrize("filter_, question", [
    (on_status("eq", "CANC"), "how many orders with status CANC"),
    (on_status("contains", "ancel"), "how many orders with a status like ancel"),
], ids=["stored_code", "contains_is_allowed"])
def test_a_turn_with_a_column_with_meanings_answers(ask, filter_, question):
    """VAL-14, VAL-16, VAL-25: the number is given."""
    harness, card = ask(plan(filter_), question)
    assert card.status == "ok", (card.status, card.narrative_notice)
    assert [int(r[0]) for r in harness.rows_of("sq_1")] == [4]


def test_a_turn_about_a_hidden_code_reads_like_an_unknown_one(turn_world, monkeypatch, pb_db, keys):
    """VAL-23: the right is D. The card for CANC and the card for xyz differ only in the term of the user."""
    def one(term: str):
        harness = Harness(turn_world, monkeypatch, pb_db, keys)
        question = f"how many orders with status {term}"
        card, = harness.run(sq(1, plans=[plan(on_status("eq", term))], span=question), question=question,
                            role="status_D").answers
        shown = [card.status, card.not_covered_reason, card.narrative, card.narrative_notice, card.clarify_question]
        return [str(x).replace(term, "<term>") for x in shown], [c[1] for c in harness.shape.of("sq_1")]

    hidden, unknown = one("CANC"), one("xyz")
    assert hidden == unknown
    assert "Cancelled" not in str(hidden) and "business words" not in str(hidden), hidden


def test_a_turn_with_an_order_of_words_is_refused_with_its_text(ask):
    """VAL-16: the full text for the user."""
    _, card = ask(plan(on_status("gt", "C")), "how many orders with a status above C")
    assert (card.status, card.narrative_notice) == (
        "not_covered",
        'This field holds words, so "more than", "less than" and "between" cannot be used on it.')


# ================================================================ VAL-13, VAL-17 to VAL-21: the load checks
def check_load(dsn, doc: dict):
    return load(doc, ReadOnlyRunner(dsn, budget=500))


def refused(dsn, doc: dict, code: str) -> None:
    with pytest.raises(LoaderRefusal) as found:
        check_load(dsn, doc)
    assert found.value.code == code, found.value.detail


@pytest.mark.parametrize("values", [["CANC", "D"], ["Cancelled", "Delivered"]], ids=["stored_codes", "words"])
def test_the_loader_takes_words_and_codes_in_filters(dsn, values):
    """VAL-13: an area filter and a benchmark filter. The model document is not rewritten. Guard: passes today."""
    doc = items_doc()
    shopping(doc)["ext"]["default_filters"] = [
        {"filter": {"member": STATUS, "op": "in", "values": values}, "overridable": True}]
    h.ext_data(h.metric(doc, TABLE, "order_value_total"))["benchmarks"][0]["filters"] = [
        {"member": STATUS, "op": "in", "values": values}]
    report = check_load(dsn, doc)
    assert shopping(report.model)["ext"]["default_filters"][0]["filter"]["values"] == values


@pytest.mark.parametrize("value", ["Cancelled", "CANC"], ids=["word", "stored_code"])
def test_records_beside_the_model_take_words_and_codes(value):
    """VAL-13: a confirmed number and an event place. Guard: passes today."""
    number = ConfirmedNumber(measure=ORDERS, start=date(2025, 3, 1), end=date(2025, 4, 1),
                             filters=[on_status("eq", value)], value=4, tolerance_pct=0,
                             data_cutoff=date(2025, 3, 31), source="owner", confirmed_by="owner")
    event = Event(name="e", kind="other", start=date(2025, 3, 1), end=date(2025, 3, 2),
                  place=Place(member=STATUS, value=value), source="owner", approved=True)
    beside.check(main_doc(), [number, event])


@pytest.mark.parametrize("value", [
    {"Cancelled": ["C"], "Delivered": [" c "]},
    {"Cancelled": ["annulé"], "Delivered": ["annule"]},
], ids=["same_match_form", "same_without_accents"])
def test_two_values_that_a_database_may_join_are_refused(dsn, value):
    """VAL-17."""
    refused(dsn, main_doc(value), "value_meaning_repeated")


def test_values_that_differ_inside_load(dsn):
    """VAL-17, the nearest allowed case: inner spaces matter."""
    check_load(dsn, main_doc({"One": ["in transit"], "Two": ["in  transit"]}))


@pytest.mark.parametrize("value", [{"": ["C"]}, {"Cancelled": [""]}, {"Cancelled": []}],
                         ids=["empty_word", "empty_value", "word_without_values"])
def test_an_empty_meaning_is_refused(dsn, value):
    """VAL-18."""
    refused(dsn, main_doc(value), "value_meaning_empty")


@pytest.mark.parametrize("value", [
    {"Can\tcelled": ["C"]}, {"Cancelled": ["C\n"]}, {"Cancelled": ["C\x01"]}, {"Done \U0001F600": ["C"]},
    {"Cancelled": ["C\U0001F600"]},
], ids=["tab_in_word", "line_break_in_value", "control_in_value", "high_in_word", "high_in_value"])
def test_a_character_that_cannot_be_written_is_refused(dsn, value):
    """VAL-19."""
    refused(dsn, main_doc(value), "value_meaning_character")


def test_every_other_character_loads(dsn):
    """VAL-19, VAL-5, the nearest allowed case: quotes, braces and letters with accents are written safely. Guard."""
    check_load(dsn, main_doc(ODD_MEANINGS))


@pytest.mark.parametrize("member", [f"{TABLE}.order_value", f"{TABLE}.order_date"], ids=["decimal", "time_column"])
def test_meanings_on_a_wrong_column_type_are_refused(dsn, member):
    """VAL-20. Allowed cases: a text column (every other test) and an Integer column (below)."""
    refused(dsn, meanings(main_doc(), member, {"First": ["1"]}), "value_meaning_wrong_type")


def test_meanings_on_an_integer_column_load(dsn):
    """VAL-20, the nearest allowed case. Guard."""
    check_load(dsn, meanings(main_doc(), ORDER_NO, {"First": ["1"]}))


def _rule_entity(doc: dict) -> None:
    h.ext_data(doc)["calculated_rules"] = [
        {"name": "active customers", "description": "d", "kind": "classification", "entity": CUSTOMER,
         "measure": ORDERS, "op": "gte", "value": 2, "per": "month"}]


def _person_key(doc: dict) -> None:
    h.ext_data(h.field(doc, TABLE, "region"))["dimension"]["person_key"] = "customer_ref"


@pytest.mark.parametrize("use", [_rule_entity, _person_key], ids=["rule_entity", "person_key"])
def test_meanings_on_a_key_of_people_are_refused(dsn, use):
    """VAL-21."""
    doc = main_doc()
    use(doc)
    check_load(dsn, h.clone(doc))                                   # without meanings on the key it loads
    refused(dsn, meanings(doc, CUSTOMER, {"Someone": ["K1"]}), "value_meaning_on_key")


@pytest.mark.parametrize("rule", ["last", "first"])
def test_meanings_on_the_key_of_a_stock_measure_are_refused(fixture_beta, rule):
    """VAL-21: the key of a `last` or `first` measure."""
    doc = h.clone(h.read_doc(h.FIXTURES_DIR / "beta" / "model.yaml"))
    h.ext_data(h.metric(doc, "snap_b", "measure_h"))["semi_additive_rule"] = rule
    check_load(fixture_beta, h.clone(doc))
    for member in ("flows_b.entity_key", "ledger_b.entity_key", "snap_b.entity_key"):
        meanings(doc, member, {"One": ["1"]})
    refused(fixture_beta, doc, "value_meaning_on_key")


# ================================================================ VAL-24, VAL-25: without meanings nothing changes
def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


# sha256 of [Cube models (both dialects), value-index SQL, value-list SQL] of the shop without items, before step 8;
# renewed for C4: a date column of the Postgres model is written "(...)::date"
BEFORE = "2ccb7b951fb8f571c0f5042b9cf18466d39d46d9bb3b448d1d3ecd0dc00bdf5a"


def test_a_model_without_meanings_gives_the_same_texts(dsn, pb_db, app_conn):
    """VAL-24. Guard: passes today."""
    doc = load_company("shop", None).model
    recorder = Recorder()
    s2.build_value_index(app_conn, new_tenant(), 1, doc, recorder)
    app_conn.rollback()
    tenant = new_tenant()
    queries = []
    for dialect in ("postgres", "tsql"):
        source = GatewayDistinctSource(None, ctx(tenant), doc, dialect=dialect)
        queries.append(source._query(
            user=user(tenant, "store_owner"), view="sales", dimension="orders.sales_channel",
            filters=[Filter(member="orders.sales_channel", op="in", values=["web", "app"])],
            predicates=[("orders.sales_channel", frozenset({"web"}))], limit=10))
    models = [translate.to_cube_model(doc, d) for d in ("postgres", "tsql")]
    assert _digest([models, recorder.sent, queries]) == BEFORE


def test_the_declaration_is_built():
    """VAL-25."""
    assert cap.DECLARATIONS["dimension.dirty_value_map"] is None


def test_a_published_version_works_after_a_new_index(dsn, pb_db, proc, app_conn):
    """VAL-26: the stored manifest is enough for a new Cube model and a new value index. No stored row holds the word
    "Delivered"."""
    pub = w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, main_doc())
    s2.build_value_index(app_conn, pub.tenant, pub.version, pub.manifest, ReadOnlyRunner(dsn, budget=500))
    app_conn.commit()
    assert look(app_conn, pub, "delivered") == ["Delivered"]
    with engine_of(proc, dsn, pb_db, pub.manifest) as e:
        assert by(e) == BY_STATUS


# ================================================================ with personal data, rules, two sides (items 3, 5, 10)
# one row each: Cancelled has 3 people and 4 orders (Ann stands under two codes), Delivered 2 people and 3 orders
PEOPLE = [("Ann", "C"), ("Ann", "CANC"), ("Bob", "CANC"), ("Cid", " c "), ("Dee", "D"), ("Dee", "D"), ("Eve", "D")]
CUSTOMERS = f"{TABLE}.customer_count"
FEW = "fewer than 3"


def people_doc(pii: str | None = "allow_aggregate_only") -> dict:
    """The shop with value meanings, the rule "active customers" (2 orders in a month) and, with `pii`, a protected
    customer whose groups must hold 3 people."""
    doc = main_doc()
    h.ext_data(doc)["calculated_rules"] = h.ext_data(items_doc())["calculated_rules"]
    if pii:
        h.dim_ext(doc, TABLE, "customer_ref").update(pii=pii, person_key="customer_ref")
        if pii == "mask":
            h.dim_ext(doc, TABLE, "customer_ref")["mask_form"] = "first_letter"
        h.tenant(doc)["min_group_size"] = 3
    return doc


@pytest.fixture(scope="module")
def people(pb_db):
    with shop([s for _, s in PEOPLE], [c for c, _ in PEOPLE]) as found, CubeProcess(found) as process:
        engine, runner = engine_for(process, found, pb_db)
        tenants: dict = {}

        def of(pii: str | None = "allow_aggregate_only"):
            if pii not in tenants:
                tenants[pii] = new_tenant()
                engine.register(tenants[pii], 1, people_doc(pii))
            return SimpleNamespace(engine=engine, tenant=tenants[pii])

        try:
            yield of
        finally:
            runner.close()


def shown(e, ir: IRv1, role: str = "store_owner", measure: str = CUSTOMERS) -> dict:
    res = run(e, ir, role)
    assert res.status in ("ok", "empty"), res
    if not res.rows:
        return {}
    key = res.columns.index(STATUS) if STATUS in res.columns else None
    at = res.columns.index(measure)
    return {None if key is None else r[key]: str(r[at]) if isinstance(r[at], Fewer) else int(r[at]) for r in res.rows}


def test_counts_of_people_split_by_the_word(people):
    """PRV-15 VAL-7: by code every group would be small; added over the codes Cancelled would be 4."""
    assert shown(people(), plan(measure=CUSTOMERS, dims=[STATUS])) == {"Cancelled": 3, "Delivered": FEW}


@pytest.mark.parametrize("value, expected", [("Cancelled", 3), ("CANC", 3), ("c", 3), ("Delivered", FEW), ("D", FEW)])
def test_counts_of_people_filtered_by_a_word_or_a_code(people, value, expected):
    """PRV-15 VAL-12: the group of the word is what is counted and what must be large enough."""
    assert shown(people(), plan(on_status("eq", value), measure=CUSTOMERS)) == {None: expected}


def test_a_right_on_one_code_keeps_a_small_group_hidden(people):
    """VAL-9 PRV-15: with the right on the stored code C one person is left of the three of the word."""
    assert shown(people(), plan(measure=CUSTOMERS, dims=[STATUS]), "status_C") == {"Cancelled": FEW}


def test_a_masked_list_filtered_by_a_code(people):
    """PRV-6 PRV-7 VAL-12: one row for each person of the word, masked."""
    res = run(people("mask"), plan(on_status("eq", "CANC"), dims=[CUSTOMER]))
    assert res.status == "ok", res
    at, n = res.columns.index(CUSTOMER), res.columns.index(ORDERS)
    assert sorted((r[at], int(r[n])) for r in res.rows) == [("A•••", 2), ("B•••", 1), ("C•••", 1)]


MARCH = TimeRange(kind="absolute", start=date(2025, 3, 1), end=date(2025, 4, 1))


def ruled(*filters: Filter, measure: str = ORDERS, dims=()) -> IRv1:
    return IRv1(view=VIEW, measures=[measure], dimensions=list(dims), filters=list(filters), time=MARCH,
                rules=[RuleUse(name="active customers")])


@pytest.mark.parametrize("value", ["Cancelled", "CANC", "C"])
def test_a_rule_with_a_filter_on_a_word_or_a_code(people, value):
    """RUL-15 VAL-12: Ann is active; her two orders have two codes. With the code alone: 1 order."""
    assert shown(people(None), ruled(on_status("eq", value)), measure=ORDERS) == {None: 2}


def test_a_rule_split_by_the_word(people):
    """RUL-15 VAL-7: Ann counts once under Cancelled."""
    ir = ruled(measure=CUSTOMERS, dims=[STATUS])
    assert shown(people(None), ir) == {"Cancelled": 1, "Delivered": 1}


def joined(e, sides, combine, role: str = "store_owner", **how):
    res = asyncio.run(run_crossview(e.engine, sides, combine, user(e.tenant, role), ctx(e.tenant), **how))
    assert res.status == "ok", res
    return res


def two_codes(measure: str) -> list[IRv1]:
    return [plan(on_status("eq", code), measure=measure, dims=[STATUS]) for code in ("C", "CANC")]


@pytest.mark.parametrize("pii, measure, both", [(None, ORDERS, 4), ("allow_aggregate_only", CUSTOMERS, 3)],
                         ids=["stitched", "sides_alone"])
def test_two_sides_with_codes_of_one_word_give_one_row(people, pii, measure, both):
    """VAL-7 VAL-12: in one statement and, for counts of people, side by side. By code: two rows or none."""
    res = joined(people(pii), two_codes(measure), CrossFactCombine(side_indices=[0, 1], ops=["diff"]))
    at = res.columns.index
    assert [(r[0], int(r[at(f"a:{measure}")]), int(r[at(f"b:{measure}")])) for r in res.rows] == \
        [("Cancelled", both, both)]


def test_two_periods_split_by_the_word(people):
    """CMP-5 VAL-7: the first two days hold C and CANC, the next two CANC and " c ": one row."""
    ir = plan(measure=ORDERS, dims=[STATUS]).model_copy(update={"compare": Compare(kind="arbitrary_periods")})
    periods = SimpleNamespace(current=(date(2025, 3, 3), date(2025, 3, 5)), previous=(date(2025, 3, 1), date(2025, 3, 3)))   # end excluded
    sides, combine = period_sides.split_compare(ir, periods)
    res = joined(people(None), sides, combine, by_position=True)
    names, found = period_sides.to_compare_rows(res, ir)
    assert [(r[0], int(r[names.index(ORDERS)])) for r in found] == [("Cancelled", 2)] and len(found[0]) > 2


@pytest.mark.parametrize("value", ["Cancelled", "CANC"], ids=["word", "stored_code"])
def test_a_confirmed_number_with_a_word_or_a_code(indexed, turn_world, admin_conn, pb_db, value):
    """VAL-13: the real plan runner. With the stored code alone the found number would be 1."""
    number = ConfirmedNumber(measure=ORDERS, start=date(2025, 3, 1), end=date(2025, 4, 1),
                             filters=[on_status("eq", value)], value=4, tolerance_pct=0,
                             data_cutoff=date(2025, 3, 31), source="owner", confirmed_by="owner")
    number_id = confirmed.store(admin_conn, indexed.tenant, number)
    try:
        runner = EngineRunner(turn_world.eng, lambda: connect.connect_app(pb_db))
        results = confirmed.check(admin_conn, indexed.tenant, indexed.version, runner).results
        assert [(r.status, r.code, r.found) for r in results] == [("ok", None, 4)]
    finally:
        confirmed.retire(admin_conn, indexed.tenant, number_id)


# ================================================================ item 3 of the model: the glossary (VAL-14, VAL-23)
@pytest.fixture(scope="module")
def termed(dsn, pb_db):
    doc = main_doc()
    h.ext_data(doc)["glossary"] = [
        {"term": "Cancelled", "meaning": "An order that was stopped.", "other_words": ["CANC"], "linked": [STATUS]}]
    return w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, doc, index=True)


@pytest.mark.parametrize("term", ["CANC", "Cancelled"])
def test_a_glossary_word_does_not_change_the_word_of_a_value(termed, app_conn, term):
    assert look(app_conn, termed, term) == ["Cancelled"]
    assert scan(app_conn, termed, f"orders with status {term}") == [(STATUS, "Cancelled", term)]
    assert [(i.status, i.value) for i in _resolve(app_conn, termed, term).items] == [("ok", "Cancelled")]
    assert look(app_conn, termed, term, "status_D") == look(app_conn, termed, "xyz", "status_D") == []
    assert scan(app_conn, termed, f"orders with status {term}", "status_D") == []


# ================================================================ VAL-13: more operators of a confirmed number
@pytest.mark.parametrize("op, values, value", [
    ("neq", ["CANC"], 4), ("not_in", ["C"], 4), ("in", ["d", "P"], 2), ("in", ["Delivered", "P"], 2),
], ids=["neq_code", "not_in_code", "in_codes", "in_words"])
def test_a_confirmed_number_of_a_file_with_codes(indexed, turn_world, admin_conn, pb_db, op, values, value):
    """VAL-13, VAL-12: March 1 to 8 holds the eight rows of the spec."""
    text = (f"- {{measure: {ORDERS}, start: 2025-03-01, end: 2025-04-01, filters: [{{member: {STATUS}, op: {op}, "
            f"values: [{', '.join(values)}]}}], value: {value}, tolerance_pct: 0, data_cutoff: 2025-03-31, "
            f"source: synthetic, confirmed_by: synthetic}}")
    number, = confirmed.read_records(text)
    number_id = confirmed.store(admin_conn, indexed.tenant, number)
    try:
        runner = EngineRunner(turn_world.eng, lambda: connect.connect_app(pb_db))
        results = confirmed.check(admin_conn, indexed.tenant, indexed.version, runner).results
        assert [(r.status, r.code, r.found) for r in results] == [("ok", None, value)]
    finally:
        confirmed.retire(admin_conn, indexed.tenant, number_id)


# ================================================================ data problems on a column with value meanings
def a_problem(text: str, target: str = STATUS) -> DataProblem:
    return DataProblem(target=target, kind="synthetic", severity="critical", text=text, state="open",
                       repaired=False, source="synthetic", as_of=date(2025, 4, 1))


def status_blocked(doc: dict) -> dict:
    h.tenant(doc)["roles"].append({"name": "no_status", "access_scope": "all_rows", "allowed_views": [VIEW],
                                   "column_blocks": [STATUS]})
    return doc


def problem_lines(records, ir: IRv1, role: str = "store_owner") -> list[str]:
    whole = SimpleNamespace(compare=None, time=SimpleNamespace(start=None, end=None))
    found = problems.for_card(status_blocked(main_doc()), user("t", role), records, [ir], [whole])
    return [p.text for p in found]


@pytest.mark.parametrize("value", ["Cancelled", "CANC"], ids=["word", "stored_code"])
def test_a_problem_of_the_column_is_found_with_the_word_and_the_code(value):
    """HON-11, HON-21, VAL-12."""
    got = problem_lines([a_problem("Status Cancelled is doubled")], plan(on_status("eq", value)))
    assert got == ["Known problem (critical): Status Cancelled is doubled."]


@pytest.mark.parametrize("role, text", [
    ("status_D", "CANC rows are doubled"), ("no_status", "CANC rows are doubled"),
    ("no_status", "Rows of canc are doubled"), ("no_status", "Cancelled rows are doubled"),
], ids=["row_right", "blocked_code", "blocked_code_lower_case", "blocked_word"])
def test_a_problem_never_names_a_value_that_the_user_may_not_see(role, text):
    """VAL-23, HON-22: the problem is on the whole table, so the target is visible."""
    assert problem_lines([a_problem(text, TABLE)], plan(), role) == [NEUTRAL]


def test_a_problem_without_a_value_is_shown_to_a_user_with_a_blocked_column():
    """The nearest allowed case."""
    assert problem_lines([a_problem("Some orders are doubled", TABLE)], plan(), "no_status") == \
        ["Known problem (critical): Some orders are doubled."]


def test_a_turn_with_a_code_shows_the_problem_and_the_word(ask, indexed, pb_db):
    """VAL-14, HON-21: the user typed the code; apart from that echo the card holds the word only."""
    conn = connect.connect_app(pb_db)
    try:
        data_problems.replace(conn, indexed.tenant, [a_problem("Status Cancelled is doubled")])
        _, card = ask(plan(on_status("eq", "CANC")), "how many orders with status CANC")
    finally:
        data_problems.replace(conn, indexed.tenant, [])
        conn.close()
    assert [p.text for p in card.data_problems] == ["Known problem (critical): Status Cancelled is doubled."]
    shown_ = card.model_dump(mode="json")
    shown_.pop("question_span", None)
    assert "Cancelled" in str(shown_)
    assert not re.search(r"\bCANC\b", str(shown_)), shown_


# ================================================================ the glossary and the right on a value
def glossary_doc(linked: list[str]) -> dict:
    doc = status_blocked(main_doc())
    h.ext_data(doc)["glossary"] = [{"term": "Cancelled", "meaning": "An order that was stopped.",
                                    "other_words": ["CANC", "stopped"], "linked": linked}]
    return doc


def explained(doc: dict, role: str, word: str) -> tuple:
    card = routes.explain(SimpleNamespace(manifest=doc, user=user("t", role)), [f"term:{word}"])
    return card.status, card.not_covered_reason, card.narrative


def glossary_words(doc: dict, role: str) -> list[str]:
    return [w for t in policy.get_model(doc).visible_terms(user("t", role)) for w in (t.term, *t.other_words)]


FULL = "Cancelled (also: CANC, stopped): An order that was stopped."


@pytest.mark.parametrize("word", ["Cancelled", "CANC"])
def test_the_glossary_gives_the_word_and_the_code_alike(word):
    """SRP-33."""
    assert explained(glossary_doc([STATUS]), "store_owner", word) == ("ok", None, FULL)


@pytest.mark.parametrize("role, linked", [
    ("status_D", [STATUS]), ("no_status", [STATUS]), ("status_D", [ORDERS, STATUS]), ("no_status", [ORDERS, STATUS]),
])
def test_the_glossary_hides_the_word_and_the_code_without_the_right(role, linked):
    """VAL-23, SRP-34."""
    doc = glossary_doc(linked)
    unknown = explained(doc, role, "xyz")
    assert unknown[0] == "not_covered"
    assert explained(doc, role, "Cancelled") == unknown
    assert explained(doc, role, "CANC") == unknown
    assert not {"Cancelled", "CANC"} & set(glossary_words(doc, role))


def test_the_glossary_names_only_the_codes_that_the_user_may_see():
    """VAL-14, VAL-23: the right is the stored code C."""
    doc = glossary_doc([STATUS])
    assert glossary_words(doc, "status_C") == ["Cancelled", "stopped"]
    assert explained(doc, "status_C", "Cancelled") == \
        ("ok", None, "Cancelled (also: stopped): An order that was stopped.")
    assert explained(doc, "status_C", "CANC") == explained(doc, "status_C", "xyz")
    assert glossary_words(doc, "store_owner") == ["Cancelled", "CANC", "stopped"]       # the model is not changed


class Prompts(RecordedLLM):
    """Keeps every prompt of the turns."""
    seen: list[str] = []

    async def run(self, **kw):
        Prompts.seen.append(kw["system_prompt"] + "\n" + kw["user_prompt"])
        return await super().run(**kw)


@pytest.fixture(scope="module")
def glossary_world(dsn, proc, pb_db):
    pub = w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, glossary_doc([STATUS]), index=True)
    engine, runner = engine_for(proc, dsn, pb_db)
    engine.register(pub.tenant, pub.version, pub.manifest)
    try:
        yield SimpleNamespace(name="shop", tenant=pub.tenant, role="store_owner", eng=engine,
                              w=SimpleNamespace(view=VIEW, measure=ORDERS))
    finally:
        runner.close()


def test_a_turn_with_a_glossary_tells_nothing_about_a_hidden_value(glossary_world, monkeypatch, pb_db, keys):
    """VAL-23: the right is D. A glossary links the column; its words are also names of the column for the search."""
    def one(term: str):
        Prompts.seen = []
        harness = Harness(glossary_world, monkeypatch, pb_db, keys)
        question = f"how many orders with status {term}"
        card, = harness.run(sq(1, plans=[plan(on_status("eq", term))], span=question), question=question,
                            role="status_D", llm_cls=Prompts).answers
        shown_ = [card.status, card.not_covered_reason, card.narrative, card.narrative_notice, card.clarify_question]
        steps = [(e[2], e[3]) for e in harness.trace.events]
        prompts = "\n".join(Prompts.seen)
        return [str(x).replace(term, "<term>") for x in shown_], steps, [c[1] for c in harness.shape.of("sq_1")], prompts

    code, word, unknown = one("CANC"), one("Cancelled"), one("xyz")
    assert code[:3] == unknown[:3] and word[:3] == unknown[:3]
    neutral = one("D")[3]                                   # a question that types no hidden value
    assert neutral and not re.search(r"\b(CANC|Cancelled)\b", neutral)


def test_the_glossary_with_a_right_on_another_column():
    """VAL-23: the right is on the region, so a stored code cannot be checked here: it is left out. The business word
    stays, as in `s2.word_of`."""
    doc = glossary_doc([STATUS])
    h.ext_data(h.field(doc, TABLE, "region"))["field"] = {"row_filterable": True}
    tenant = h.tenant(doc)
    tenant["roles"].append({"name": "north", "access_scope": "grants", "allowed_views": [VIEW]})
    tenant["row_grants"].append({"role": "north", "dataset": {"parts": ["wh_shop", TABLE]}, "column": "region",
                                 "op": "eq", "value_source": "literal", "values": ["North"]})
    assert glossary_words(doc, "north") == ["Cancelled", "stopped"]
    assert explained(doc, "north", "CANC") == explained(doc, "north", "xyz")
