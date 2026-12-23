"""Task T2, part 1: the release conversation as hand-written SQL (company shop).

Reads tests/fixtures/companies/shop/conversation.yaml (the four turns with hand-written expected
results) and conversation.sql (one hand-written query per turn, plus wrong-answer queries for the
documented mistakes), builds the shop throw-away database, runs each query and compares the rows to
the expected results. Proves that each wrong answer gives a different result than the right one.
The mistake "only code C is cancelled" is not visible in turn 1; turn 2 shows it.

No product code is exercised: this is test data only, as the engine for the conversation comes later.
"""
from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
import re
import yaml

from phase_b.config import ADMIN_DSN
from tests.fixtures.companies import ROOT, warehouse

_COMPANY = "shop"
SHOP = ROOT / _COMPANY

_QUERY = re.compile(r"^-- name: (\w+)[ \t]*$", re.MULTILINE)


def read_queries() -> dict[str, str]:
    parts = _QUERY.split((SHOP / "conversation.sql").read_text(encoding="utf-8"))
    keys = parts[1::2]
    return {key: body.strip().rstrip(";") for key, body in zip(keys, parts[2::2])}


def read_turns() -> list[dict]:
    doc = yaml.safe_load((SHOP / "conversation.yaml").read_text(encoding="utf-8"))
    assert doc["company"] == _COMPANY, doc["company"]
    return doc["conversation"]


def normal(value):
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8")
    from datetime import date, datetime
    from decimal import Decimal
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return round(float(value), 6)
    return value


def normal_rows(rows):
    return sorted(tuple(normal(v) for v in row) for row in rows)


def run_query(dsn: str, query: str) -> list:
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(query).fetchall()
    return normal_rows(rows)


@pytest.fixture(scope="module")
def dsn():
    with warehouse("shop", ADMIN_DSN) as dsn:
        yield dsn


# ================================================================ the four turns
@pytest.mark.parametrize("turn", read_turns(), ids=lambda t: f"turn{t['turn']}")
def test_conversation_turn_matches_expected(dsn, turn):
    queries = read_queries()
    query = queries[f"turn{turn['turn']}"]
    assert query, f"turn{turn['turn']}: no query in conversation.sql"
    expected_columns = turn["expected"]["columns"]
    expected_rows = normal_rows([list(r) for r in turn["expected"]["rows"]])
    actual_rows = normal_rows(run_query(dsn, query))
    assert actual_rows == expected_rows, (turn["question"], actual_rows, expected_rows)
    if "expected_total" in turn:                # REL-2: counted over all regions, never added up
        assert run_query(dsn, queries[f"turn{turn['turn']}_total"]) == [(turn["expected_total"],)]


def test_the_split_by_region_has_a_total():
    assert [t["turn"] for t in read_turns() if "expected_total" in t] == [2]


# ================================================================ wrong answers
# name -> (right query, mistake). Each wrong-answer query must give a different result.
WRONG = {
    "turn1_wrong_filter_before_rule": ("turn1", "cancelled filter used before the rule"),
    "turn1_wrong_no_rule": ("turn1", "rule left out"),
    "turn2_wrong_only_c_code": ("turn2", "only code C counted as cancelled"),
    "turn2_total_wrong_sum": ("turn2_total", "total made by adding the regions"),
    "turn2_wrong_per_region": ("turn2", "rule evaluated per region alone"),
    "turn4_wrong_order_date": ("turn4", "order date used instead of delivery date"),
    "turn4_wrong_keep_cancelled_filter": ("turn4", "cancelled filter of earlier turns kept"),
}


@pytest.mark.parametrize("name", sorted(WRONG), ids=lambda n: n)
def test_wrong_answer_differs_from_right(dsn, name):
    right, mistake = WRONG[name]
    queries = read_queries()
    wrong_query = queries[name]
    right_query = queries[right]
    assert wrong_query, f"{name}: no query in conversation.sql"
    wrong_rows = normal_rows(run_query(dsn, wrong_query))
    right_rows = normal_rows(run_query(dsn, right_query))
    assert wrong_rows != right_rows, (name, mistake, wrong_rows)
