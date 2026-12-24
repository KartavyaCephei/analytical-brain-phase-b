"""Made-up bank: branches, deposit accounts with one balance row per day, and a loan book. Two business lines
(deposits, lending) share the branch. One calendar day has no balance rows. No real entities."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

SCHEMA = "wh_bank"
FIRST_DAY = date(2025, 3, 10)
LAST_DAY = date(2025, 3, 20)
MISSING_DAY = date(2025, 3, 14)

DDL = """
CREATE SCHEMA wh_bank;
CREATE TABLE wh_bank.branch_office (branch_code text PRIMARY KEY, branch_label text NOT NULL, region_name text);
CREATE TABLE wh_bank.deposit_account (account_ref text PRIMARY KEY, product_kind text, holder_group text);
CREATE TABLE wh_bank.daily_position (
  account_ref text NOT NULL, position_date date NOT NULL, booking_branch text,
  closing_balance numeric(14,2) NOT NULL, PRIMARY KEY (account_ref, position_date));
CREATE TABLE wh_bank.loan_book (
  loan_ref text PRIMARY KEY, booking_branch text, paid_out_on date NOT NULL, principal numeric(14,2),
  loan_purpose text);
-- New table for the onboarding items (task T1). Existing tables and rows are untouched,
-- so every old expected.sql result stays unchanged.
-- Levels: region, state, city. "Springfield" is one city name in two states (S1, S2), with different amounts.
CREATE TABLE wh_bank.bank_locations (
  branch_code text PRIMARY KEY, region text NOT NULL, state text NOT NULL, city text NOT NULL,
  overdue_amount numeric(14,2) NOT NULL, snapshot_date date NOT NULL);
-- New table for task T3 (second company pages). Existing tables and rows are untouched,
-- so every old expected.sql result stays unchanged.
-- Daily overdue amount by region over 61 days: 2025-03-02 to 2025-05-01 (today).
-- "Today" is 2025-05-01; last 30 complete days = 2025-04-01 to 2025-04-30;
-- 30 days before them = 2025-03-02 to 2025-03-31.
CREATE TABLE wh_bank.bank_daily_overdue (
  overdue_date date NOT NULL, region text NOT NULL, state text NOT NULL, city text NOT NULL,
  overdue_amount numeric(14,2) NOT NULL);
"""

USERS = {
    "all": (["treasury"], {}),
    "branch_officer": (["branch_officer"], {"branch": ["BR-SUED"]}),
}

BRANCHES = [("BR-NORD", "Kontor Nordtor", "Seeland"),
            ("BR-SUED", "Kontor Suedpark", "Bergland"),
            ("BR-HAFEN", "Kontor Hafenkai", None)]

# account, product, holder group, booking branch (the last account has no branch), start balance
ACCOUNTS = [("AC-01", "current", "private", "BR-NORD", 1200),
            ("AC-02", "savings", "private", "BR-NORD", 8400),
            ("AC-03", "current", "business", "BR-SUED", 3100),
            ("AC-04", "savings", None, "BR-SUED", 5600),
            ("AC-05", None, "private", "BR-SUED", -250),
            ("AC-06", "term", "business", "BR-HAFEN", 20000),
            ("AC-07", "current", "private", "BR-HAFEN", 640),
            ("AC-08", "savings", "private", None, 990)]


def days() -> list[date]:
    every = (FIRST_DAY + timedelta(days=i) for i in range((LAST_DAY - FIRST_DAY).days + 1))
    return [d for d in every if d != MISSING_DAY]


def rows() -> dict[str, list[tuple]]:
    positions = [(ref, d, branch, start + 17 * n * (d - FIRST_DAY).days)
                 for n, (ref, _, _, branch, start) in enumerate(ACCOUNTS, start=1) for d in days()]
    loans = [("LN-01", "BR-NORD", date(2024, 5, 6), 15000, "vehicle"),
             ("LN-02", "BR-NORD", date(2024, 9, 17), 82000, "home"),
             ("LN-03", "BR-SUED", date(2024, 11, 2), 4000, None),
             ("LN-04", "BR-SUED", date(2025, 1, 21), 26500, "vehicle"),
             ("LN-05", "BR-SUED", date(2025, 2, 3), None, "home"),
             ("LN-06", "BR-HAFEN", date(2025, 2, 14), 120000, "business"),
             ("LN-07", None, date(2025, 3, 1), 7000, "home")]
    BANK_LOCATIONS = [
        ("LOC-1", "Seeland", "S1", "Springfield", Decimal("1000.00"), date(2025, 3, 31)),
        ("LOC-2", "Seeland", "S2", "Springfield", Decimal("2000.00"), date(2025, 3, 31)),
        ("LOC-3", "Seeland", "S1", "Rivertown", Decimal("500.00"), date(2025, 3, 31)),
        ("LOC-4", "Bergland", "S3", "Hilltop", Decimal("300.00"), date(2025, 3, 31)),
    ]
    # "Springfield" is one city name in two states (S1, S2) with different overdue amounts.
    # Daily overdue amount by region: 61 days from 2025-03-02 to 2025-05-01 (today).
    # "Today" is 2025-05-01; last 30 complete days = 2025-04-01 to 2025-04-30;
    # 30 days before them = 2025-03-02 to 2025-03-31.
    # Keep a row for today itself (2025-05-01) to prove today is left out.
    DAILY_OVERDUE_START = date(2025, 3, 2)
    DAILY_OVERDUE_TODAY = date(2025, 5, 1)
    # 7 regions across 3 states; Seeland goes UP, Bergland goes DOWN between periods.
    # Every region has its own total across all days.
    REGIONS = [
        ("Seeland", "S1", "Springfield", 400, 700),   # goes UP
        ("Bergland", "S1", "Hilltop", 700, 350),        # goes DOWN
        ("Northwood", "S5", "North Town", 500, 500),     # flat
        ("Southvale", "S5", "South Town", 450, 450),     # flat
        ("Westford", "S2", "West Town", 550, 650),       # goes UP
        ("Eastport", "S2", "East Town", 600, 620),       # goes UP slightly
        ("Centralville", "S2", "Central Town", 520, 600), # goes UP slightly
    ]
    BANK_DAILY_OVERDUE = [
        (DAILY_OVERDUE_START + timedelta(days=i), region, state, city,
         Decimal(p1_base if i < 30 else p2_base))
        for i in range(61)  # 2025-03-02 to 2025-05-01 inclusive
        for j, (region, state, city, p1_base, p2_base) in enumerate(REGIONS)
    ]
    return {"branch_office": BRANCHES,
            "deposit_account": [a[:3] for a in ACCOUNTS],
            "daily_position": positions,
            "loan_book": loans,
            "bank_locations": BANK_LOCATIONS,
            "bank_daily_overdue": BANK_DAILY_OVERDUE}