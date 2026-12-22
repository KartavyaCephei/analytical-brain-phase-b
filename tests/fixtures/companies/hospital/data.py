"""Made-up hospital: casualty attendances with a waiting time, and a daily census of open cases per ward. One
census day is missing for every ward and one ward has no row on the last day. No real entities."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

SCHEMA = "wh_hosp"
FIRST_DAY = date(2025, 4, 1)
LAST_DAY = date(2025, 4, 10)
MISSING_DAY = date(2025, 4, 6)

DDL = """
CREATE SCHEMA wh_hosp;
CREATE TABLE wh_hosp.wards (ward_ref int PRIMARY KEY, ward_name text NOT NULL, specialty text);
CREATE TABLE wh_hosp.attendances (
  visit_no int PRIMARY KEY, ward_ref int, arrived_on date NOT NULL, seen_on date, wait_minutes numeric(6,1),
  arrival_mode text);
CREATE TABLE wh_hosp.open_case_census (
  ward_ref int NOT NULL, census_date date NOT NULL, open_cases int NOT NULL, PRIMARY KEY (ward_ref, census_date));
"""

USERS = {
    "all": (["bed_manager"], {}),
    "ward_clerk": (["ward_clerk"], {}),
    "research_reader": (["research_reader"], {}),
}

WARDS = [(1, "Ward 7B", "cardiology"), (2, "Ward 12A", "orthopaedics"), (3, "Ward 3C", None),
         (4, "Day Unit 2", "day surgery")]


def rows() -> dict[str, list[tuple]]:
    modes = ["walk-in", "ambulance", "referral", None, "police"]
    visits = []
    for i in range(60):
        arrived = FIRST_DAY + timedelta(days=i % 10)
        waiting = i % 9 == 4                                  # not seen yet: no day seen, no waiting time
        visits.append((9000 + i, None if i % 13 == 12 else 1 + i % 4, arrived,
                       None if waiting else arrived + timedelta(days=1 if i % 6 == 5 else 0),
                       None if waiting else Decimal(12 + (i * 37) % 240) + Decimal("0.5") * (i % 2),
                       modes[i % 5]))
    days = [FIRST_DAY + timedelta(days=i) for i in range((LAST_DAY - FIRST_DAY).days + 1)]
    census = [(ward, d, 5 * ward + (d - FIRST_DAY).days % 4)
              for ward, _, _ in WARDS for d in days
              if d != MISSING_DAY and not (ward == 4 and d == LAST_DAY)]
    return {"wards": WARDS, "attendances": visits, "open_case_census": census}
