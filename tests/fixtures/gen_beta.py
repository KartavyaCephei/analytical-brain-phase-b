"""F-beta: synthetic warehouse. Two fact tables sharing one dimension, one snapshot table and a
one-to-many table. Fiscal-year style dates. Fixed seed. No real entities."""
from __future__ import annotations

import random
from datetime import date, timedelta

import psycopg

from phase_b.db import migrate
from tests.fixtures import reader

from tests.fixtures.runid import RUN

DBNAME = f"fixture_beta_test_{RUN}"
READER = f"fixture_reader_beta_{RUN}"
SEED = 2702
N_FLOWS = 3000
N_LEDGER = 2000

DDL = """
CREATE SCHEMA wh_b;
CREATE SEQUENCE wh_b.seq_b;
CREATE TABLE wh_b.entities_b (entity_key int PRIMARY KEY, entity_label text NOT NULL, entity_kind text);
CREATE TABLE wh_b.flows_b (
  flow_id int PRIMARY KEY, date_b date NOT NULL, entity_key int, channel_b text,
  amount_b numeric(12,2) NOT NULL, units_b int NOT NULL, ref_b int);
CREATE TABLE wh_b.flow_lines_b (line_id int PRIMARY KEY, flow_id int NOT NULL, line_units int NOT NULL);
CREATE TABLE wh_b.ledger_b (
  ledger_id int PRIMARY KEY, date_c date NOT NULL, entity_key int, zone_b text,
  value_c numeric(12,2) NOT NULL);
CREATE TABLE wh_b.snap_b (
  entity_key int NOT NULL, snap_date date NOT NULL, balance_b numeric(12,2) NOT NULL,
  PRIMARY KEY (entity_key, snap_date));
"""


def _month_ends(year: int):
    for m in range(1, 13):
        nxt = date(year + (m == 12), 1 if m == 12 else m + 1, 1)
        yield nxt - timedelta(days=1)


def build(admin_dsn: str) -> str:
    """Create and fill the database; return the DSN of its read-only login."""
    dsn = migrate.create_database(admin_dsn, DBNAME, drop=True)  # guard allows only this name
    rnd = random.Random(SEED)
    entities = [(i, f"entity_{i}", None if i % 7 == 0 else f"kind_{1 + i % 4}")
                for i in range(1, 21)]
    start = date(2023, 4, 1)
    flows, lines, ledger, snaps = [], [], [], []
    line_id = 0
    for f in range(1, N_FLOWS + 1):
        ent = None if rnd.random() < 0.05 else rnd.randint(1, 20)
        chan = None if rnd.random() < 0.07 else f"chan_{rnd.randint(1, 4)}"
        flows.append((f, start + timedelta(days=rnd.randint(0, 729)), ent, chan,
                      round(rnd.uniform(1, 900), 2), rnd.randint(1, 30),
                      None if f == 7 else f))
        if f <= 1200:  # one-to-many: 1..4 line rows per flow
            for _ in range(rnd.randint(1, 4)):
                line_id += 1
                lines.append((line_id, f, rnd.randint(1, 9)))
    for k in range(1, N_LEDGER + 1):
        ent = None if rnd.random() < 0.04 else rnd.randint(1, 20)
        zone = None if rnd.random() < 0.06 else f"zone_{rnd.randint(1, 3)}"
        ledger.append((k, start + timedelta(days=rnd.randint(0, 729)), ent, zone,
                       round(rnd.uniform(-200, 800), 2)))
    for ent in range(1, 21):
        for d in list(_month_ends(2023))[3:] + list(_month_ends(2024)):
            snaps.append((ent, d, round(rnd.uniform(100, 5000), 2)))
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(DDL)
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO wh_b.entities_b VALUES (%s,%s,%s)", entities)
            cur.executemany("INSERT INTO wh_b.flows_b VALUES (%s,%s,%s,%s,%s,%s,%s)", flows)
            cur.executemany("INSERT INTO wh_b.flow_lines_b VALUES (%s,%s,%s)", lines)
            cur.executemany("INSERT INTO wh_b.ledger_b VALUES (%s,%s,%s,%s,%s)", ledger)
            cur.executemany("INSERT INTO wh_b.snap_b VALUES (%s,%s,%s)", snaps)
    return reader.create_reader(dsn, READER, "wh_b")   # the SELECT-only login, never the admin


def drop(admin_dsn: str) -> None:
    migrate.drop_database(admin_dsn, DBNAME)
    reader.drop_reader(admin_dsn, READER)
