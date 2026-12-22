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
"""

USERS = {
    "all": (["store_owner"], {}),
    "channel_clerk": (["channel_clerk"], {}),
}

PRODUCTS = [("SKU-10", "Trail bottle", "3X"), ("SKU-11", "Camp mug", "3X"), ("SKU-20", "Desk lamp", "A2B"),
            ("SKU-21", "Clip light", "A2B"), ("SKU-30", "Wool throw", "K9"), ("SKU-31", "Door mat", None)]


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
    return {"products": PRODUCTS, "orders": orders, "order_lines": lines, "refunds": refunds}
