"""v1.1 Task T1 (Dev 2): made-up companies with the new items.

Test data plan
==============
Each company in tests/fixtures/companies/<name>/ is extended for task T1:

  model_items.yaml   the model extended with the onboarding items (spec sections 3.1 and 3.2),
                     a full copy of model.yaml plus additions. Old tables, rows and expected.sql are
                     untouched, so every old expected.sql result stays unchanged. The model files are
                     checked against the item contracts (the contracts exist in
                     contracts/s1_ext.py and contracts/beside.py).
  data.py            DDL + hand-written rows. Only NEW tables are added; old rows are untouched.
  expected_items.sql hand-written queries (-- name: <key>) for each new item, each with a
                     -- question: <text> and an expected result written by hand from the data,
                     never from the engine. When the right result is a refusal, a notice or model
                     text, the SQL file also carries -- expect: refused, <reason> /
                     -- expect: notice, <text> / -- expect: text, <text>.
  beside_items.yaml  (subscription only) data problems and notices kept beside the model (spec 3.2).

This file builds each company's database and re-runs every item query that is not a refusal or model
text, comparing the rows to the hand-written expected results. Notice queries are run and compared
too. It also checks that every query carries a -- question:.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
import re
import yaml

from phase_b.config import ADMIN_DSN
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures.companies import NAMES, ROOT, warehouse

_ITEM_QUERY = re.compile(r"^-- name: (\w+)[ \t]*$", re.MULTILINE)


def read_item_blocks(name: str) -> list[dict]:
    """Parse expected_items.sql into {name, question, expect, sql} blocks."""
    text = (ROOT / name / "expected_items.sql").read_text(encoding="utf-8")
    parts = _ITEM_QUERY.split(text)
    keys = parts[1::2]
    blocks = []
    for key, body in zip(keys, parts[2::2]):
        question = None
        expect = None
        sql_lines = []
        for line in body.splitlines():
            stripped = line.lstrip()
            if stripped.startswith("-- question:"):
                question = stripped[len("-- question:"):].strip()
            elif stripped.startswith("-- expect:"):
                expect = stripped[len("-- expect:"):].strip()
            else:
                sql_lines.append(line)
        sql = "\n".join(sql_lines).strip().rstrip(";")
        blocks.append({"name": key, "question": question, "expect": expect, "sql": sql})
    return blocks


def normal(rows) -> list[tuple]:
    """Comparable rows: numbers as rounded floats, dates as ISO strings, in a fixed order."""
    def fix(v):
        if isinstance(v, date):
            return v.isoformat()
        if isinstance(v, (int, float, Decimal)):
            return round(float(v), 6)
        return v
    out = [tuple(fix(v) for v in r) for r in rows]
    return sorted(out, key=lambda r: tuple((v is None, str(v)) for v in r))


# Hand-written expected results for each item query, computed from the same data in data.py,
# never from the engine. Queries with -- expect: refused or -- expect: text are not run and have no
# entry here; queries with -- expect: notice are run and compared.
EXPECTED = {
    "shop": {
        "cancelled_by_status": [("CANC", 1), ("C", 3)],
        "code_without_meaning": [(1,)],
        "cancelled_orders_march_2025": [(4,)],
        "active_customers_with_cancelled_by_region": [("North", 2), ("South", 1)],
        "active_customers_with_cancelled_total": [(2,)],
        "orders_vs_deliveries_march": [(8, 7)],
        "active_customers_march": [(3,)],
        "target_vs_order_value_march": [("North", 1300.00, 1200.00),
                                        ("South", 250.00, 300.00)],
    },
    "hospital": {
        "visits_per_patient": [("Alan Lee", 1.0), ("Anna Jones", 1.0), ("Bob Clark", 1.0),
                               ("Kim Clark", 1.0), ("Martha Smith", 1.0), ("Martha Smith", 2.0),
                               ("Rita Diaz", 1.0), ("Sue Clark", 1.0), ("Zoe King", 1.0)],
        "people_per_town": [("Eastmoor", 4.0), ("Lakeland", 1.0), ("Northvale", 5.0)],
    },
    "bank": {
        "overdue_by_region": [("Bergland", 300.00), ("Seeland", 3500.00)],
        "one_level_down_in_seeland": [("S1", 1500.00), ("S2", 2000.00)],
        "overdue_in_springfield": [("S1", 1000.00), ("S2", 2000.00)],
    },
    "subscription": {
        "january_2024_fees": [(59.25,)],
        "march_2024_fees": [(18.00,)],
        "june_2024_partial_fees": [(41.25,)],
        "july_2024_fees": [(9.50,)],
        "lakeland_event_fees": [(41.25,)],
        "eastmoor_event_fees": [(18.00,)],
        "typical_change_february": [(9.50,)],
        "typical_change_march": [(18.00,)],
    },
    "multi_country": {
        "trade_value_vs_target_inr": [("INR", 16299.50, 10000.00)],
    },
}


@dataclass
class ItemCompany:
    name: str
    model_items: dict
    blocks: list[dict]


@pytest.fixture(scope="module")
def item_companies():
    """name -> the model_items.yaml document and the parsed item query blocks of each company."""
    made = {}
    for name in NAMES:
        model_items = yaml.safe_load((ROOT / name / "model_items.yaml").read_text(encoding="utf-8"))
        blocks = read_item_blocks(name)
        made[name] = ItemCompany(name, model_items, blocks)
    return made


def test_model_items_yaml_exists_and_parses(item_companies):
    """Every company has a model_items.yaml beside model.yaml that parses and names itself."""
    for name in NAMES:
        company = item_companies[name]
        assert company.model_items is not None, name
        assert company.model_items["name"] == f"model_{name}", name
        assert company.blocks, f"{name}: expected_items.sql has no queries"


def test_every_item_query_has_a_question(item_companies):
    """Every item query carries a -- question: <text> (a user's question)."""
    for name in NAMES:
        for block in item_companies[name].blocks:
            assert block["question"], f"{name}.{block['name']}: missing -- question:"


def test_expect_lines_are_well_formed(item_companies):
    """Every -- expect: line is refused, notice or text."""
    for name in NAMES:
        for block in item_companies[name].blocks:
            expect = block["expect"]
            if expect is None:
                continue
            assert expect.startswith(("refused,", "notice,", "text,")), \
                f"{name}.{block['name']}: bad -- expect: {expect!r}"


@pytest.mark.parametrize("name", NAMES)
def test_item_sql_matches_expected(item_companies, name):
    """The company database builds and each item query returns its expected result.

    Refused and text expectations are not run (they describe model behaviour). Notice expectations
    are run and compared, because a notice still shows the number.
    """
    company = item_companies[name]
    with warehouse(name, ADMIN_DSN) as dsn:
        with psycopg.connect(dsn, autocommit=True) as conn:
            for block in company.blocks:
                expect = block["expect"]
                if expect is not None and not expect.startswith("notice,"):
                    continue            # refusal or model text: not a row result
                expected = EXPECTED[name][block["name"]]
                rows = conn.execute(block["sql"]).fetchall()
                assert normal(rows) == normal(expected), (name, block["name"])


@pytest.mark.parametrize("name", NAMES)
def test_the_real_loader_takes_the_model(item_companies, name):
    """The hospital has protected columns: it is refused until personal data (step 3) is built."""
    doc = item_companies[name].model_items
    with warehouse(name, ADMIN_DSN) as dsn:
        if name == "hospital":
            with pytest.raises(LoaderRefusal) as exc:
                load(doc, ReadOnlyRunner(dsn, budget=500))
            assert exc.value.code in ("deferred_feature:pii_mask", "deferred_feature:pii_count_only")
        else:
            assert load(doc, ReadOnlyRunner(dsn, budget=500)).blockers == []
