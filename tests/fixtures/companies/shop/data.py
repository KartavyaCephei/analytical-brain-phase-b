"""Made-up online shop: orders with lines, and refunds of single lines. Sales and returns share the product.
Category codes hold digits. No real entities."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

SCHEMA = "wh_shop"

DDL = """
CREATE SCHEMA wh_shop;
CREATE TABLE wh_shop.products (sku text PRIMARY KEY, product_title text NOT NULL, category_code text);
CREATE TABLE wh_shop.orders (
  order_no int PRIMARY KEY, shopper_ref text NOT NULL, placed_on date NOT NULL, dispatched_on date,
  sales_channel text);
CREATE TABLE wh_shop.order_lines (
  line_no int PRIMARY KEY, order_no int NOT NULL, sku text NOT NULL, units int NOT NULL,
  line_value numeric(10,2) NOT NULL, refunded_value numeric(10,2) NOT NULL);
CREATE TABLE wh_shop.refunds (
  refund_no int PRIMARY KEY, line_no int NOT NULL, refunded_on date NOT NULL, refund_reason text,
  refund_value numeric(10,2) NOT NULL);
-- New tables for task T1 (onboarding items). Existing tables and rows are untouched.
CREATE TABLE wh_shop.shop_orders2 (
  order_no int PRIMARY KEY, customer_ref text NOT NULL, order_date date NOT NULL,
  delivery_date date NOT NULL, region text NOT NULL, status_code text NOT NULL,
  order_value numeric(10,2) NOT NULL);
CREATE TABLE wh_shop.shop_targets (
  region text NOT NULL, month date NOT NULL, target_value numeric(10,2) NOT NULL,
  PRIMARY KEY (region, month));
-- New table for task T2 (release conversation). Existing tables and rows are untouched.
CREATE TABLE wh_shop.shop_customer_targets (
  region text NOT NULL, month date NOT NULL, target_customers int NOT NULL,
  PRIMARY KEY (region, month));
"""

USERS = {
    "all": (["store_owner"], {}),
    "channel_clerk": (["channel_clerk"], {}),
}

PRODUCTS = [("SKU-10", "Trail bottle", "3X"), ("SKU-11", "Camp mug", "3X"), ("SKU-20", "Desk lamp", "A2B"),
            ("SKU-21", "Clip light", "A2B"), ("SKU-30", "Wool throw", "K9"), ("SKU-31", "Door mat", None)]

# March orders (active-customer analysis, one customer A1 has cancelled orders in two regions):
#   A1: cancelled in North, cancelled in South      -> counts once in each region and once in total
#   B2: 2 delivered                                 -> active, no cancelled order
#   C3: 1 cancelled                                 -> has a cancelled order, not active
#   D4: 1 delivered in March, 2 in April            -> active in another month only
#   E5: 1 cancelled, 1 delivered                    -> active when all orders count
#   F6: 1 order with status P (no meaning) in April -> a stored code without a meaning
ORDERS2 = [
    (101, "A1", date(2025, 3, 5),  date(2025, 3, 8),  "North", "C",  Decimal("200.00")),
    (102, "A1", date(2025, 3, 12), date(2025, 3, 14), "South", "CANC", Decimal("150.00")),
    (103, "B2", date(2025, 3, 3),  date(2025, 3, 5),  "North", "D",   Decimal("300.00")),
    (104, "B2", date(2025, 3, 10), date(2025, 3, 12), "North", "D",   Decimal("300.00")),
    (105, "C3", date(2025, 3, 1),  date(2025, 3, 3),  "South", "C",   Decimal("100.00")),
    (106, "D4", date(2025, 3, 15), date(2025, 3, 18), "North", "D",   Decimal("250.00")),
    (107, "D4", date(2025, 4, 5),  date(2025, 4, 8),  "North", "D",   Decimal("400.00")),
    (108, "D4", date(2025, 4, 12), date(2025, 4, 15), "North", "D",   Decimal("400.00")),
    (109, "E5", date(2025, 3, 29), date(2025, 4, 1),  "North", "C",   Decimal("100.00")),
    (110, "E5", date(2025, 3, 22), date(2025, 3, 25), "North", "D",   Decimal("150.00")),
    (111, "B2", date(2025, 2, 10), date(2025, 2, 12), "North", "D",   Decimal("200.00")),
    (112, "F6", date(2025, 4, 2),  date(2025, 4, 4),  "North", "P",   Decimal("50.00")),
]
TARGETS = [
    ("North", date(2025, 3, 1), Decimal("1200.00")),   # above target (order value 1300)
    ("South", date(2025, 3, 1), Decimal("300.00")),    # below target (order value 250)
]
CUSTOMER_TARGETS = [
    ("North", date(2025, 3, 1), 3),   # active-customer target for March 2025
    ("South", date(2025, 3, 1), 1),
]


def rows() -> dict[str, list[tuple]]:
    channels = ["web", "app", "web", None, "phone"]
    orders, lines, refunds = [], [], []
    line_no = 0
    for i in range(40):
        placed = date(2025, 2, 1) + timedelta(days=3 * i)
        orders.append((7000 + i, f"SH-{1 + i % 11:02d}", placed,
                       None if i % 8 == 7 else placed + timedelta(days=2), channels[i % 5]))
        for k in range(1 + i % 3):
            line_no += 1
            units = 1 + (i + k) % 4
            value = units * Decimal(8 + (line_no * 13) % 50) + Decimal("0.90")
            refunded = Decimal("0.00")
            if line_no % 7 == 3:                                   # a full or a half refund of this line
                refunded = value if line_no % 2 else (value / 2).quantize(Decimal("0.01"))
                reason = [None, "damaged", "late", "not wanted"][len(refunds) % 4]
                refunds.append((300 + len(refunds), line_no, placed + timedelta(days=9), reason, refunded))
            lines.append((line_no, 7000 + i, PRODUCTS[(line_no * 5) % 6][0], units, value, refunded))
    return {"products": PRODUCTS, "orders": orders, "order_lines": lines, "refunds": refunds,
            "shop_orders2": ORDERS2, "shop_targets": TARGETS,
            "shop_customer_targets": CUSTOMER_TARGETS}
