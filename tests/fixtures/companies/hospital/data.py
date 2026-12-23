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
-- New tables for task T1 (onboarding items, personal data). Existing tables and rows are untouched.
-- The warehouse holds real names; the engine builds the masked form. person_id is the approved person key.
CREATE TABLE wh_hosp.hosp_patients (
  person_id text PRIMARY KEY, full_name text NOT NULL, phone text NOT NULL, town text NOT NULL);
CREATE TABLE wh_hosp.hosp_visits2 (
  visit_no int PRIMARY KEY, person_id text NOT NULL, visit_date date NOT NULL);
"""

USERS = {
    "all": (["bed_manager"], {}),
    "ward_clerk": (["ward_clerk"], {}),
    "research_reader": (["research_reader"], {}),
}

WARDS = [(1, "Ward 7B", "cardiology"), (2, "Ward 12A", "orthopaedics"), (3, "Ward 3C", None),
         (4, "Day Unit 2", "day surgery")]

# People: two with the same real name (P1, P2 = Martha Smith), two others whose names start with the same
# letter (P3 Anna Jones, P4 Alan Lee). Towns: Northvale 5 people, Eastmoor 4, Lakeland 1 (limits on both sides).
PATIENTS = [
    ("P1", "Martha Smith", "555-01", "Northvale"),
    ("P2", "Martha Smith", "555-02", "Northvale"),
    ("P3", "Anna Jones", "555-03", "Northvale"),
    ("P4", "Alan Lee", "555-04", "Northvale"),
    ("P5", "Rita Diaz", "555-05", "Northvale"),
    ("P6", "Bob Clark", "555-06", "Eastmoor"),
    ("P7", "Sue Clark", "555-07", "Eastmoor"),
    ("P8", "Tim Clark", "555-08", "Eastmoor"),
    ("P9", "Kim Clark", "555-09", "Eastmoor"),
    ("P10", "Zoe King", "555-10", "Lakeland"),
]
# Visits per patient (P8 has none). Same real name stays two separate rows, keyed by person_id.
VISITS2 = [
    (2001, "P1", date(2025, 4, 2)), (2002, "P1", date(2025, 4, 5)),
    (2003, "P2", date(2025, 4, 3)),
    (2004, "P3", date(2025, 4, 2)),
    (2005, "P4", date(2025, 4, 4)),
    (2006, "P5", date(2025, 4, 2)),
    (2007, "P6", date(2025, 4, 3)),
    (2008, "P7", date(2025, 4, 5)),
    (2009, "P9", date(2025, 4, 1)),
    (2010, "P10", date(2025, 4, 7)),
]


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
    return {"wards": WARDS, "attendances": visits, "open_case_census": census,
            "hosp_patients": PATIENTS, "hosp_visits2": VISITS2}
