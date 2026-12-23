"""Records beside the model (onboarding items 5, 9, 15). They are not part of a model version: a later step stores
them. Checked against a model document by `phase_b.s1.beside.check`."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field

from phase_b.contracts.base import Contract
from phase_b.contracts.ir import Filter


class ConfirmedNumber(Contract):
    measure: str
    start: date
    end: date                          # exclusive
    filters: list[Filter] = []
    value: Decimal = Field(allow_inf_nan=False)    # exact: compared with the amount of the warehouse
    tolerance_pct: float = Field(ge=0)
    data_cutoff: date                  # last day whose data was complete (inclusive)
    source: str
    confirmed_by: str


class DataProblem(Contract):
    target: str                        # dataset name or member id
    kind: str
    severity: Literal["critical", "warning", "info"]
    text: str
    affected_start: date | None = None
    affected_end: date | None = None   # exclusive
    state: Literal["open", "accepted", "handled", "ignored"]
    repaired: bool                     # true only when the affected dates are correct again
    source: str
    as_of: date


class Place(Contract):
    member: str
    value: str


class Event(Contract):
    name: str
    kind: Literal["festival", "price_change", "weather", "supply", "promotion", "other"]
    start: date
    end: date                          # inclusive last day
    place: Place | None = None
    expected_effect: Literal["increase", "decrease", "either"] | None = None
    source: str
    approved: bool
