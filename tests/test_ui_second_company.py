"""Task T3 (second company): pages with real data and expected numbers.
Spec: docs/specs/2026-12-23-onboarding-items-block-EF.md, section 2.4 (PAGE-1 to PAGE-7)
and section 10 (T3).

Company: bank. Made-up online bank with daily overdue amounts by region.
Expected values are written by hand from tests/fixtures/companies/bank/data.py,
never from the engine.

"Today" is 2025-05-01. Last 30 complete days are 2025-04-01 to 2025-04-30;
the 30 days before them are 2025-03-02 to 2025-03-31.
Conditions are written as >= first day AND < day after the last day.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
import yaml

from phase_b import config
from phase_b.s1 import loader
from tests.fixtures.companies import ROOT, load_company, warehouse
from tests.fixtures import world4a as w4

COMPANY = "bank"
SHOP = ROOT / COMPANY

# Hand-written expected results, computed from data.py (never from the engine).
EXPECTED = {
    "main_measure_last_30_days": [(116100.00,)],
    "main_measure_30_days_before": [(111600.00,)],
    "default_kpis_last_30_days": [(116100.00,)],
    "default_kpis_30_days_before": [(111600.00,)],
    "top_5_ranking_dimension": [
        ("Seeland", 21000.00, 18.09),
        ("Westford", 19500.00, 16.80),
        ("Eastport", 18600.00, 16.02),
        ("Centralville", 18000.00, 15.50),
        ("Northwood", 15000.00, 12.92),
    ],
    "rest_of_the_ranking": [(24000.00,)],
    "main_measure_per_day": [
        ("2025-04-01", 3870.00),
        ("2025-04-30", 3870.00),
        (116100.00,),
    ],
    "main_measure_per_split_value": [
        ("S1", 60, 31500.00),
        ("S2", 90, 56100.00),
        ("S5", 60, 28500.00),
    ],
    "main_measure_per_week": [
        ("2025-03-31", 42, 23220.00),
        ("2025-04-07", 49, 27090.00),
        ("2025-04-14", 49, 27090.00),
        ("2025-04-21", 49, 27090.00),
        ("2025-04-28", 21, 11610.00),
    ],
    "main_measure_with_filter": [(21000.00,)],
    "avg_overdue_per_row_last_30_days": [(552.8571428571429,)],
    "avg_overdue_per_row_30_days_before": [(531.4285714285714,)],
}


def read_queries() -> dict[str, str]:
    text = (SHOP / "expected_pages.sql").read_text(encoding="utf-8")
    import re
    query = re.compile(r"^-- name: (\w+)[ \t]*$", re.MULTILINE)
    parts = query.split(text)
    keys = parts[1::2]
    return {key: body.strip().rstrip(";") for key, body in zip(keys, parts[2::2])}


def normal(rows):
    out = [
        tuple(round(float(v), 6) if isinstance(v, (int, float, Decimal)) else v for v in r)
        for r in rows
    ]
    return sorted(out, key=lambda r: tuple((v is None, str(v)) for v in r))


@pytest.fixture(scope="module")
def model_doc():
    """model_pages.yaml loads and parses."""
    doc = yaml.safe_load((SHOP / "model_pages.yaml").read_text(encoding="utf-8"))
    assert doc is not None
    assert doc["name"] == "model_bank"
    return doc


def test_model_pages_has_display_name(model_doc):
    """PAGE-1: tenant.display_name is set."""
    tenant = model_doc["nonportable_extensions"][0]["data"]["tenant"]
    assert tenant["display_name"] == "Made-up Bank", tenant


def test_model_pages_locale_and_currency(model_doc):
    """PAGE-1: currency sign after number (suffix), locale with decimal comma,
    timezone not UTC."""
    tenant = model_doc["nonportable_extensions"][0]["data"]["tenant"]
    loc = tenant["locale"]
    assert loc["currency_symbol"] == "EUR", loc
    assert loc["currency_placement"] == "suffix", loc
    assert loc["babel_locale"] == "de_DE", loc  # German uses decimal comma
    cal = tenant["calendar"]
    assert cal["timezone"] == "Europe/Berlin", cal
    assert cal["timezone"] != "UTC", cal


def test_model_pages_arrears_page_settings(model_doc):
    """PAGE-2 to PAGE-5: arrears area has page settings: main measure,
    ranking dimension, split dimension, filter dimension - all on bank_daily_overdue."""
    views = {v["name"]: v for v in model_doc["nonportable_extensions"][0]["data"]["views"]}
    arrears = views["arrears"]
    page = arrears["ext"]["page"]
    assert page["main_measure"] == "bank_daily_overdue.daily_overdue_total", page
    assert page["ranking_dimension"] == "bank_daily_overdue.region", page
    assert page["split_dimension"] == "bank_daily_overdue.state", page
    assert page["filter_dimension"] == "bank_daily_overdue.city", page


def test_model_pages_arrears_default_kpis(model_doc):
    """PAGE-6: arrears default KPIs include daily_overdue_total (decrease good) and
    daily_overdue_avg (non-additive)."""
    views = {v["name"]: v for v in model_doc["nonportable_extensions"][0]["data"]["views"]}
    arrears = views["arrears"]
    assert "bank_daily_overdue.daily_overdue_total" in arrears["ext"]["default_kpis"], arrears
    assert "bank_daily_overdue.daily_overdue_avg" in arrears["ext"]["default_kpis"], arrears


def test_model_pages_lending_default_kpis(model_doc):
    """PAGE-6: lending default KPI is average_loan (non-additive, cannot be added)."""
    views = {v["name"]: v for v in model_doc["nonportable_extensions"][0]["data"]["views"]}
    lending = views["lending"]
    assert lending["ext"]["default_kpis"] == ["loan_book.average_loan"], lending


def test_model_pages_lending_no_ranking_dimension(model_doc):
    """PAGE-3: lending area has no ranking_dimension."""
    views = {v["name"]: v for v in model_doc["nonportable_extensions"][0]["data"]["views"]}
    lending = views["lending"]
    page = lending["ext"].get("page")
    if page is not None:
        assert page.get("ranking_dimension") is None, page


def test_model_pages_bank_locations_own_area(model_doc):
    """PAGE-2: bank_locations is in its own area (not in arrears), for levels."""
    views = {v["name"]: v for v in model_doc["nonportable_extensions"][0]["data"]["views"]}
    assert "bank_locations" in views, views.keys()
    arrears = views["arrears"]
    assert "bank_locations" not in arrears["datasets"], arrears


def test_model_pages_loads_through_loader(dsn, model_doc):
    """The model loads through the S1 loader with no error."""
    from phase_b.s1.runner import ReadOnlyRunner
    runner = ReadOnlyRunner(dsn, budget=200, timeout_seconds=15)
    report = loader.load(model_doc, runner)
    assert report is not None
    assert report.model["name"] == "model_bank"


def test_ranking_dimension_not_found_is_refused(dsn):
    """A page with ranking_dimension on a non-existent member is refused with
    member_not_found."""
    from phase_b.s1 import loader
    from phase_b.s1.errors import LoaderRefusal
    doc = yaml.safe_load((SHOP / "model_pages.yaml").read_text(encoding="utf-8"))
    # Tamper: use a non-existent member as ranking_dimension
    # Find the arrears area by name, not by index
    views = doc["nonportable_extensions"][0]["data"]["views"]
    arrears = next(v for v in views if v["name"] == "arrears")
    arrears["ext"]["page"]["ranking_dimension"] = "bank_daily_overdue.no_such"
    from phase_b.s1.runner import ReadOnlyRunner
    runner = ReadOnlyRunner(dsn, budget=200, timeout_seconds=15)
    with pytest.raises(LoaderRefusal) as exc:
        loader.load(doc, runner)
    assert "member_not_found" in str(exc.value), exc.value


@pytest.fixture(scope="module")
def dsn():
    with warehouse("bank", config.ADMIN_DSN) as dsn:
        yield dsn


@pytest.mark.parametrize("name", ["main_measure_last_30_days", "main_measure_30_days_before",
                                  "default_kpis_last_30_days", "default_kpis_30_days_before",
                                  "main_measure_with_filter"])
def test_query_returns_expected_rows(dsn, name):
    """Each query returns its hand-written expected result."""
    queries = read_queries()
    query = queries[name]
    expected = EXPECTED[name]
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(query).fetchall()
    assert normal(rows) == normal(expected), (name, rows, expected)


def test_top_5_ranking_dimension(dsn):
    """Top 5 regions by daily overdue total, each with share of the total."""
    queries = read_queries()
    query = queries["top_5_ranking_dimension"]
    expected = EXPECTED["top_5_ranking_dimension"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(query).fetchall()
    rows = [(r[0], round(float(r[1]), 2), round(float(r[2]), 2)) for r in rows]
    assert normal(rows) == normal(expected), ("top_5_ranking_dimension", rows, expected)


def test_rest_of_the_ranking(dsn):
    """Regions NOT in the top 5 sum to the rest of the total."""
    queries = read_queries()
    query = queries["rest_of_the_ranking"]
    expected = EXPECTED["rest_of_the_ranking"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(query).fetchall()
    rows = [(round(float(r[0]), 2),) for r in rows]
    assert normal(rows) == normal(expected), ("rest_of_the_ranking", rows, expected)


def test_top_5_plus_rest_equals_grand_total(dsn):
    """The top 5 total plus the rest total equals the grand total (three separate queries)."""
    queries = read_queries()
    with psycopg.connect(dsn, autocommit=True) as conn:
        # Grand total
        grand_total = conn.execute(
            "SELECT SUM(overdue_amount) FROM wh_bank.bank_daily_overdue "
            "WHERE overdue_date >= DATE '2025-04-01' AND overdue_date < DATE '2025-05-01'"
        ).fetchone()[0]
        # Top 5 total
        top_rows = conn.execute(queries["top_5_ranking_dimension"]).fetchall()
        top_total = sum(float(r[1]) for r in top_rows)
        # Rest total
        rest_rows = conn.execute(queries["rest_of_the_ranking"]).fetchall()
        rest_total = float(rest_rows[0][0])
        assert abs(top_total + rest_total - float(grand_total)) < 0.01, (
            top_total, rest_total, grand_total)


def test_per_day_first_last_sum(dsn):
    """Per-day query: first day, last day, and sum of all days in Period 2."""
    queries = read_queries()
    query = queries["main_measure_per_day"]
    expected = EXPECTED["main_measure_per_day"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(query).fetchall()
    # Convert dates to strings and amounts to floats
    rows = [(r[0].isoformat(), round(float(r[1]), 2)) for r in rows]
    # Find first day (Apr 1), last day (Apr 30), and sum
    first_day = [r for r in rows if r[0] == "2025-04-01"]
    last_day = [r for r in rows if r[0] == "2025-04-30"]
    total = sum(r[1] for r in rows)
    expected_rows = [(expected[0][0], expected[0][1]),
                     (expected[1][0], expected[1][1]),
                     (expected[2][0],)]
    assert first_day == [expected_rows[0]], f"First day: {first_day} != {expected_rows[0]}"
    assert last_day == [expected_rows[1]], f"Last day: {last_day} != {expected_rows[1]}"
    assert abs(total - expected[2][0]) < 0.01, f"Sum: {total} != {expected[2][0]}"


def test_per_state_and_week(dsn):
    """Per state: row count and sum. Per week: row count and sum."""
    queries = read_queries()
    # Per state
    state_query = queries["main_measure_per_split_value"]
    state_expected = EXPECTED["main_measure_per_split_value"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        state_rows = conn.execute(state_query).fetchall()
    state_rows = [(r[0], r[1], round(float(r[2]), 2)) for r in state_rows]
    assert normal(state_rows) == normal(state_expected), ("main_measure_per_split_value", state_rows, state_expected)

    # Per week
    week_query = queries["main_measure_per_week"]
    week_expected = EXPECTED["main_measure_per_week"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        week_rows = conn.execute(week_query).fetchall()
    week_rows = [(r[0].isoformat(), r[1], round(float(r[2]), 2)) for r in week_rows]
    assert normal(week_rows) == normal(week_expected), ("main_measure_per_week", week_rows, week_expected)


def test_avg_overdue_per_row(dsn):
    """Non-additive measure: average overdue per row for both periods."""
    queries = read_queries()
    # Last 30 days
    query = queries["avg_overdue_per_row_last_30_days"]
    expected = EXPECTED["avg_overdue_per_row_last_30_days"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(query).fetchall()
    rows = [(round(float(r[0]), 6),) for r in rows]
    assert normal(rows) == normal(expected), ("avg_overdue_per_row_last_30_days", rows, expected)

    # 30 days before
    query = queries["avg_overdue_per_row_30_days_before"]
    expected = EXPECTED["avg_overdue_per_row_30_days_before"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        rows = conn.execute(query).fetchall()
    rows = [(round(float(r[0]), 6),) for r in rows]
    assert normal(rows) == normal(expected), ("avg_overdue_per_row_30_days_before", rows, expected)