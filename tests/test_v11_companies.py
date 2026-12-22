"""v1.1 Task 1 (GEN-1, GEN-2, GEN-6): five made-up companies. Each company has its own throw-away database, built
once for this file and dropped at the end. Expected numbers come from each company's hand-written expected.sql.
Only one Cube process runs at a time: each engine test starts it for one company and stops it again."""
from __future__ import annotations

import asyncio
from contextlib import ExitStack, contextmanager
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import psycopg
import pytest
import sqlglot
from sqlglot import exp

from phase_b import config
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.engine.cube.process import CubeProcess
from phase_b.s1.runner import assert_single_select
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.companies import NAMES, data_of, load_company, tenant_of, warehouse
from tests.step3b_common import ctx, engine_for

# one simple total of each company: (view, measures); the query "total" of expected.sql gives the same columns
TOTALS = {
    "subscription": ("memberships", ["agreements.fee_total", "agreements.agreement_count",
                                     "agreements.member_count"]),
    "bank": ("deposits", ["daily_position.balance_total"]),
    "hospital": ("casualty", ["attendances.visit_count", "attendances.wait_average"]),
    "shop": ("sales", ["order_lines.sales_value", "order_lines.refund_rate"]),
    "multi_country": ("trading", ["trade_entries.entry_count"]),          # a row count, not the amount
}

# the table of the brief: locale, fiscal year start month, time zone
SETTINGS = {
    "subscription": ("en_US", 1, "America/New_York"),
    "bank": ("de_DE", 1, "Europe/Berlin"),
    "hospital": ("en_GB", 4, "Europe/London"),
    "shop": ("en_AU", 2, "Australia/Sydney"),
    "multi_country": ("en_IN", 4, "Asia/Kolkata"),
}


# ================================================================ fixtures
@pytest.fixture(scope="module")
def warehouses():
    """name -> read-only DSN. Built on first use; every database and login is dropped at the end."""
    made: dict[str, str] = {}
    with ExitStack() as stack:
        def get(name: str) -> str:
            if name not in made:
                made[name] = stack.enter_context(warehouse(name, config.ADMIN_DSN))
            return made[name]

        yield get


@pytest.fixture(scope="module")
def published(warehouses, pb_db):
    """name -> the published model of the company (published on first use)."""
    made: dict[str, SimpleNamespace] = {}

    def get(name: str):
        if name not in made:
            fx = SimpleNamespace(dsn=warehouses(name))
            made[name] = w4.publish_doc(fx, pb_db, load_company(name, None).model, tenant=tenant_of(name))
        return made[name]

    return get


@contextmanager
def company_of(name: str, dsn: str):
    with psycopg.connect(dsn, autocommit=True) as conn:
        yield load_company(name, conn)


@contextmanager
def engine_of(dsn: str, pb_db: str, pub):
    proc = CubeProcess(dsn).start()
    try:
        engine, runner = engine_for(proc, dsn, pb_db)
        try:
            engine.register(pub.tenant, pub.version, pub.manifest)
            yield engine
        finally:
            runner.close()
    finally:
        proc.stop()


def normal(rows) -> list[tuple]:
    """Comparable rows: numbers as rounded floats, in a fixed order."""
    out = [tuple(round(float(v), 6) if isinstance(v, (int, float, Decimal)) else v for v in r) for r in rows]
    return sorted(out, key=lambda r: tuple((v is None, str(v)) for v in r))


def engine_rows(engine, pub, user, view: str, measures: list[str], dimensions: list[str] = ()) -> list[tuple]:
    """Rows of one IR with no filter and no time limit, columns in the order dimensions, then measures."""
    ir = IRv1(view=view, measures=measures, dimensions=list(dimensions), time=TimeRange(kind="all_time"))
    res = asyncio.run(engine.run(ir, user, ctx(pub.tenant, pub.version)))
    assert res.status == "ok", res
    order = [res.columns.index(c) for c in [*dimensions, *measures]]
    return normal([tuple(r[i] for i in order) for r in res.rows])


# ================================================================ the six tests
@pytest.mark.parametrize("name", NAMES)
def test_every_company_publishes(published, name):
    pub = published(name)
    assert pub.version >= 1             # other test files publish the same company in the same database
    assert {i["status"] for i in pub.manifest["_load_report"]} == {"ok"}


@pytest.mark.parametrize("name", NAMES)
def test_expected_sql_reads_the_fixture_only(warehouses, name):
    with company_of(name, warehouses(name)) as company:
        assert company.conn.execute("SELECT current_user").fetchone()[0].startswith(f"fixture_reader_{name}_")
        for key, query in company.queries.items():
            assert_single_select(query)
            tree = sqlglot.parse_one(query, read="postgres")
            tables = [t for t in tree.find_all(exp.Table) if isinstance(t.this, exp.Identifier)]   # not a function
            assert tables and {t.db for t in tables} == {data_of(name).SCHEMA}, key
            assert company.expected(key), key


@pytest.mark.parametrize("name", NAMES)
def test_engine_total_equals_the_hand_written_sql(warehouses, published, pb_db, name):
    dsn, pub = warehouses(name), published(name)
    view, measures = TOTALS[name]
    with company_of(name, dsn) as company, engine_of(dsn, pb_db, pub) as engine:
        expected = normal(company.expected("total"))
        assert engine_rows(engine, pub, company.users["all"], view, measures) == expected


def test_limited_bank_user_sees_only_their_branch(warehouses, published, pb_db):
    """No question below filters on a branch: only row security can limit the rows."""
    dsn, pub = warehouses("bank"), published("bank")
    balance, lent = ["daily_position.balance_total"], ["loan_book.principal_total"]
    branch = "branch_office.branch_label"
    with company_of("bank", dsn) as company, engine_of(dsn, pb_db, pub) as engine:
        officer, treasury = company.users["branch_officer"], company.users["all"]
        total = engine_rows(engine, pub, officer, "deposits", balance)
        assert total == normal(company.expected("limited_total"))
        assert engine_rows(engine, pub, officer, "deposits", balance,
                           [branch, "deposit_account.product_kind"]) == \
            normal(company.expected("limited_by_branch_and_product"))
        assert engine_rows(engine, pub, officer, "lending", lent, [branch]) == \
            normal(company.expected("limited_loans_by_branch"))
        everything = engine_rows(engine, pub, treasury, "deposits", balance)
        assert everything == normal(company.expected("total")) and everything != total


def test_companies_differ():
    measure_names, tables, layouts = [], [], []
    for name in NAMES:
        company = load_company(name, None)
        tenant = h.tenant(company.model)
        assert (tenant["locale"]["babel_locale"], tenant["calendar"]["fiscal_year_start_month"],
                tenant["calendar"]["timezone"]) == SETTINGS[name], name
        assert len(tenant["roles"]) >= 2, name
        used = {m for v in h.views(company.model) for key in ("measures", "dimensions", "time_dimensions")
                for m in v[key]}
        for d in company.model["datasets"]:
            tables.append(tuple(d["source"]["identifier"]))
            measure_names += [m["name"] for m in d.get("metrics", [])]
            for item in [*d.get("fields", []), *d.get("metrics", [])]:
                if f"{d['name']}.{item['name']}" in used:         # business label and meaning
                    assert item.get("display_name") and item.get("description"), (name, item["name"])
        layouts.append(frozenset(d["name"] for d in company.model["datasets"]))
    assert len(measure_names) == len(set(measure_names))
    assert len(tables) == len(set(tables)) and len(layouts) == len(set(layouts))


@pytest.mark.parametrize("name", NAMES)
def test_special_data_is_there(warehouses, name):
    with company_of(name, warehouses(name)) as c:
        if name == "subscription":
            assert c.expected("open_end_dates") == [(8,)]
            assert c.expected("blank_states") == [(2,)]
            assert [n for _, n in c.expected("repeat_members")] == [4, 4, 4, 4, 4, 4, 3, 3]
        elif name == "bank":
            assert c.expected("missing_days") == [(f"AC-0{i}", date(2025, 3, 14)) for i in range(1, 9)]
            assert c.expected("blank_branch_rows") == [(10,)]
        elif name == "hospital":
            missing = [(ward, date(2025, 4, 6)) for ward in ("Ward 7B", "Ward 12A", "Ward 3C", "Day Unit 2")]
            assert sorted(c.expected("missing_census_days")) == sorted([*missing, ("Day Unit 2", date(2025, 4, 10))])
            assert [w for (w,) in c.expected("names_with_digits")] == ["Ward 7B", "Ward 12A", "Ward 3C", "Day Unit 2"]
            assert c.expected("blank_waits") == [(7,)]
        elif name == "shop":
            assert c.expected("categories_with_digits") == [("3X",), ("A2B",), ("K9",)]
            assert c.expected("open_dispatch_dates") == [(5,)]
            [(refunds, lines)] = c.expected("refunds_against_lines")
            assert refunds == lines > 0
        else:
            assert c.expected("currencies") == [("INR",), ("SGD",), ("USD",)]
            assert c.expected("blank_currency_rows") == [(5,)]
            assert c.expected("open_settlement_dates") == [(9,)]
