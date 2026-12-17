"""F-alpha: synthetic warehouse. One fact + two dimension tables + one one-to-many table.
Gregorian dates. Fixed seed. No real entities."""
from __future__ import annotations

import random
from datetime import date, timedelta

import psycopg

from phase_b.db import migrate
from tests.fixtures import reader

from tests.fixtures.runid import RUN

DBNAME = f"fixture_alpha_test_{RUN}"
READER = f"fixture_reader_alpha_{RUN}"
SEED = 1701
N_EVENTS = 3000

DDL = """
CREATE SCHEMA wh_a;
CREATE SEQUENCE wh_a.seq_a;
CREATE TABLE wh_a.segments_a (seg_id int PRIMARY KEY, seg_name text NOT NULL, tier text);
CREATE TABLE wh_a.sites_a (site_id int PRIMARY KEY, site_name text NOT NULL, area text NOT NULL);
CREATE TABLE wh_a.events_a (
  event_id int PRIMARY KEY, date_a date NOT NULL, seg_id int, site_id int, region_code text,
  amount_a numeric(12,2) NOT NULL, qty_a int NOT NULL, ref_a int);
CREATE TABLE wh_a.event_items_a (item_id int PRIMARY KEY, event_id int NOT NULL, item_qty int NOT NULL);
"""


def build(admin_dsn: str) -> str:
    """Create and fill the database; return the DSN of its read-only login."""
    dsn = migrate.create_database(admin_dsn, DBNAME, drop=True)  # guard allows only this name
    rnd = random.Random(SEED)
    segments = [(i, f"segment_{i}", None if i == 6 else f"tier_{1 + i % 3}") for i in range(1, 7)]
    sites = [(i, f"site_{i}", f"area_{1 + i % 4}") for i in range(1, 13)]
    start = date(2024, 1, 1)
    events, items = [], []
    item_id = 0
    for e in range(1, N_EVENTS + 1):
        seg = None if rnd.random() < 0.04 else rnd.randint(1, 6)
        site = None if rnd.random() < 0.03 else rnd.randint(1, 12)
        region = None if rnd.random() < 0.08 else f"code_{rnd.randint(1, 5)}"
        events.append((e, start + timedelta(days=rnd.randint(0, 729)), seg, site, region,
                       round(rnd.uniform(1, 500), 2), rnd.randint(1, 20),
                       None if e == 7 else e))
        if e <= 1500:  # one-to-many: 1..3 item rows per event
            for _ in range(rnd.randint(1, 3)):
                item_id += 1
                items.append((item_id, e, rnd.randint(1, 5)))
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(DDL)
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO wh_a.segments_a VALUES (%s,%s,%s)", segments)
            cur.executemany("INSERT INTO wh_a.sites_a VALUES (%s,%s,%s)", sites)
            cur.executemany("INSERT INTO wh_a.events_a VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", events)
            cur.executemany("INSERT INTO wh_a.event_items_a VALUES (%s,%s,%s)", items)
    return reader.create_reader(dsn, READER, "wh_a")   # the SELECT-only login, never the admin


def drop(admin_dsn: str) -> None:
    migrate.drop_database(admin_dsn, DBNAME)
    reader.drop_reader(admin_dsn, READER)
