"""Made-up orders for the tests of the business rules (spec block D, D.3): customers K1 to K6, and one month for each
other question. Written by hand. No real entities."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

SCHEMA = "wh_r"

DDL = """
CREATE SCHEMA wh_r;
CREATE TABLE wh_r.r_orders (
  order_id int PRIMARY KEY, customer_ref text, customer_name text, order_date date NOT NULL, delivery_date date NOT NULL,
  region text NOT NULL, status_code text NOT NULL, status_word text NOT NULL, channel text NOT NULL,
  order_value numeric(10,2), currency_code text NOT NULL);
"""

USERS: dict = {}

_WORDS = {"C": "Cancelled", "CANC": "Cancelled", "D": "Delivered"}
_N, _S = "North", "South"

# customer, order date, delivery date, region, stored status, value [, channel, currency]
_ORDERS = [
    # ---- November and October 2025: the table of D.3. All are web orders, delivered in the month of the order.
    ("K1", (11, 3), (11, 4), _N, "D", 10), ("K1", (11, 4), (11, 5), _N, "C", 20), ("K1", (11, 5), (11, 6), _S, "D", 30),
    ("K2", (11, 3), (11, 4), _N, "C", 40), ("K2", (11, 4), (11, 5), _S, "CANC", 50), ("K2", (11, 5), (11, 6), _S, "D", 60),
    ("K3", (11, 6), (11, 7), _N, "C", 70), ("K3", (11, 7), (11, 8), _N, "C", 80), ("K3", (10, 7), (10, 8), _N, "D", 90),
    ("K4", (11, 1), (11, 2), _N, "D", 1), ("K4", (11, 15), (11, 16), _N, "D", 2), ("K4", (11, 30), (11, 30), _N, "D", 3),
    ("K5", (11, 8), (11, 9), _S, "CANC", 4), ("K5", (11, 9), (11, 9), _S, "CANC", 5), ("K5", (11, 20), (11, 21), _S, "CANC", 6),
    ("K6", (11, 9), (11, 10), _N, "C", 7, "web", "USD"),               # another currency, and never an active customer
    # ---- the open December: K1 already has 3 orders
    ("K1", (12, 1), (12, 2), _N, "D", 1), ("K1", (12, 2), (12, 3), _N, "D", 1), ("K1", (12, 3), (12, 4), _N, "D", 1),
    # ---- order month and delivery month differ
    *[(q, (8, d), (9, d), _N, "D", 1) for q in ("Q1", "Q5") for d in (4, 5, 6)], ("Q4", (8, 7), (9, 7), _N, "D", 1),
    ("Q2", (9, 16), (9, 17), _N, "D", 1), ("Q2", (9, 17), (10, 1), _N, "D", 1), ("Q2", (9, 18), (10, 2), _N, "D", 1),
    ("Q3", (9, 16), (10, 1), _S, "D", 1), ("Q3", (9, 17), (10, 1), _S, "D", 1), ("Q3", (9, 18), (10, 2), _S, "D", 1),
    # ---- June: the area "web_orders" holds web orders only
    ("P1", (6, 2), (6, 3), _N, "D", 1), ("P1", (6, 3), (6, 4), _N, "D", 1), ("P1", (6, 4), (6, 5), _N, "D", 1, "phone"),
    *[("P2", (6, d), (6, d), _N, "D", 1) for d in (2, 3, 4)], ("P2", (6, 5), (6, 6), _N, "D", 1, "phone"),
    *[(p, (6, d), (6, d), _N, "D", 1, "phone") for p in ("P3", "P4") for d in (2, 3, 4)],
    # ---- March: orders without a customer, and one order without a value
    *[("Z1", (3, d), (3, d), _N, "D", 100) for d in (3, 4, 5)], *[(None, (3, d), (3, d), _N, "D", 100) for d in (3, 4, 5)],
    ("Z2", (3, 6), (3, 6), _N, "D", None),
]
_NAMES = {"K1": "Ann Bell", "K2": "Ann Bell"}                       # two people with one name


def rows() -> dict[str, list[tuple]]:
    out = []
    for n, (who, ordered, delivered, region, code, value, *more) in enumerate(_ORDERS, 1):
        channel, currency = [*more, *("web", "EUR")[len(more):]]
        out.append((n, who, _NAMES.get(who, who and f"Name {who}"), date(2025, *ordered), date(2025, *delivered), region,
                    code, _WORDS[code], channel, None if value is None else Decimal(value), currency))
    return {"r_orders": out}
