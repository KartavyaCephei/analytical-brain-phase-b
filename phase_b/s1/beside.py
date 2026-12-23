"""Check records beside the model against a model document (CHK-21). A refusal names fields, never a value."""
from __future__ import annotations

from datetime import timedelta
from typing import Sequence

from phase_b.contracts.beside import ConfirmedNumber, DataProblem, Event
from phase_b.s1 import personal
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import _Model


Record = ConfirmedNumber | DataProblem | Event


def _refusal(code: str, record: Record, field: str, index: int | None) -> LoaderRefusal:
    where = {} if index is None else {"index": index}
    return LoaderRefusal(code, {"record": type(record).__name__, **where, "field": field})


def check_period(record: Record, *, index: int | None = None) -> None:
    """The dates of one record; no model is needed. Raises period_invalid or period_not_closed."""
    def need(ok: bool, code: str, field: str) -> None:
        if not ok:
            raise _refusal(code, record, field, index)

    if isinstance(record, ConfirmedNumber):
        need(record.end > record.start, "period_invalid", "end")
        need(record.end - timedelta(days=1) <= record.data_cutoff, "period_not_closed", "data_cutoff")
    elif isinstance(record, DataProblem):
        if record.affected_start is not None and record.affected_end is not None:
            need(record.affected_end > record.affected_start, "period_invalid", "affected_end")
    else:
        need(record.end >= record.start, "period_invalid", "end")


def check(doc: dict, records: Sequence[Record]) -> None:
    """Raise LoaderRefusal for the first wrong record: member_not_found, period_invalid, period_not_closed or
    personal_data_not_allowed_here (PRV-4)."""
    m = _Model(doc)
    protected = personal.of(m).protected

    def need(ok: bool, i: int, record: Record, field: str) -> None:
        if not ok:
            raise _refusal("member_not_found", record, field, i)

    for i, r in enumerate(records):
        if isinstance(r, ConfirmedNumber):
            need(r.measure in m.metrics, i, r, "measure")
            need(all(f.member in m.fields for f in r.filters), i, r, "filters")
            if any(protected(f.member) for f in r.filters):
                raise _refusal("personal_data_not_allowed_here", r, "filters", i)
        elif isinstance(r, DataProblem):
            need(r.target in m.ds or r.target in m.fields or r.target in m.metrics, i, r, "target")
        else:
            need(r.place is None or r.place.member in m.fields, i, r, "place")
            if r.place is not None and protected(r.place.member):
                raise _refusal("personal_data_not_allowed_here", r, "place", i)
        check_period(r, index=i)
