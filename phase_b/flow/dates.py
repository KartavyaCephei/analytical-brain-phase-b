"""The date of a number (onboarding item 17, spec block C 1.4). Step 5 builds the split of a plan with two dates; until
then a card is returned as it is."""
from __future__ import annotations

from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.flow import b7_gates
from phase_b.index import policy


def split(info: policy.ModelInfo, sq: PlannedSubQuestion) -> PlannedSubQuestion | b7_gates.Refused:
    """The card with one plan for each date, or a refusal. Called before B6."""
    return sq
