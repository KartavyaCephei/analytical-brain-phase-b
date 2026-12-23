"""Made-up trading business in several countries: ONE flat table. The amount column holds three currencies, the
currency column is blank on some rows. No real entities."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

SCHEMA = "wh_multi"

DDL = """
CREATE SCHEMA wh_multi;
CREATE TABLE wh_multi.trade_entries (
  entry_ref text PRIMARY KEY, trade_day date NOT NULL, settled_day date, market_name text, desk_name text NOT NULL,
  currency_code text, gross_amount numeric(14,2), lot_count int NOT NULL);
-- New table for task T1 (onboarding items, item 11): sales targets per month and currency. The trade_entries
-- table and its rows are untouched, so every old expected.sql result stays unchanged.
CREATE TABLE wh_multi.multi_targets (
  month date NOT NULL, currency_code text NOT NULL, amount numeric(14,2) NOT NULL,
  PRIMARY KEY (month, currency_code));
"""

USERS = {
    "all": (["global_controller"], {}),
    "market_analyst": (["market_analyst"], {"markets": ["Coral Coast", "Highmark"]}),
}

# market -> the currency it trades in
MARKETS = [("Coral Coast", "INR"), ("Highmark", "USD"), ("Saltmere", "SGD"), (None, "INR")]

# Targets per month and currency (April and May 2025). The INR target is compared with INR trades; an EUR
# target exists for May while there are INR trades in May, so an EUR-versus-INR comparison is refused.
MULTI_TARGETS = [
    (date(2025, 4, 1), "INR", Decimal("10000.00")),
    (date(2025, 4, 1), "USD", Decimal("50000.00")),
    (date(2025, 5, 1), "EUR", Decimal("20000.00")),
]


def rows() -> dict[str, list[tuple]]:
    entries = []
    for i in range(48):
        market, currency = MARKETS[i % 4]
        traded = date(2025, 4, 1) + timedelta(days=2 * i)
        entries.append((f"TE-{i:03d}", traded,
                        None if i % 5 == 4 else traded + timedelta(days=3),
                        market, ["metals", "grains", "energy"][i % 3],
                        None if i % 10 == 7 else currency,
                        None if i % 17 == 16 else Decimal(1000 + (i * 271) % 9000) + Decimal("0.25"),
                        1 + i % 6))
    return {"trade_entries": entries,
            "multi_targets": MULTI_TARGETS}
