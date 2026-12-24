"""Step 14 (spec block EF 5.4, CNV-9): who may still see a stored answer. Stub of the seam: the record is empty, and
`allowed` says no (fail closed: without a record nothing is shown).

`planned`: card id -> the PlannedSubQuestion of the card, for the members that no run holds (explain, value list)."""
from __future__ import annotations


class ModelAccess:
    def record(self, ctx, response, runs_by_card: dict, planned: dict | None = None) -> dict:
        return {}

    def allowed(self, ctx, record: dict) -> bool:
        return False
