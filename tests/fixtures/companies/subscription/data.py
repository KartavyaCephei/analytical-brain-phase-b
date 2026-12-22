"""Made-up subscription business: members who hold several agreements over time, many without an end date.
Two tables. No real entities."""
from __future__ import annotations

from datetime import date, timedelta

SCHEMA = "wh_sub"

DDL = """
CREATE SCHEMA wh_sub;
CREATE TABLE wh_sub.members (member_no text PRIMARY KEY, member_name text NOT NULL, home_state text,
  joined_via text);
CREATE TABLE wh_sub.agreements (
  agreement_no int PRIMARY KEY, member_no text NOT NULL, plan_name text NOT NULL, began_on date NOT NULL,
  ended_on date, monthly_fee numeric(8,2));
"""

USERS = {
    "all": (["account_admin"], {}),
    "support_agent": (["support_agent"], {}),
}

PLANS = [("Solo", "9.50"), ("Family", "18.00"), ("Studio", "41.25")]


def rows() -> dict[str, list[tuple]]:
    states = ["Northvale", "Eastmoor", None, "Northvale", "Lakeland", None, "Eastmoor", "Lakeland"]
    sources = ["web", "partner", "web", None, "event", "web", "partner", "event"]
    members = [(f"M-{100 + i}", f"Member {name}", states[i], sources[i])
               for i, name in enumerate(["Alder", "Birch", "Cedar", "Dogwood", "Elm", "Fir", "Gorse", "Hazel"])]
    agreements = []
    for i in range(30):                      # 30 agreements of 8 members: every member several times
        plan, fee = PLANS[i % 3]
        began = date(2023, 1, 5) + timedelta(days=23 * i)
        ended = None if i % 4 == 0 else began + timedelta(days=60 + 3 * i)
        agreements.append((5000 + i, members[i % 8][0], plan, began, ended, None if i % 11 == 10 else fee))
    return {"members": members, "agreements": agreements}
