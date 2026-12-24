"""Dated notices (spec block D, step 9, BEN-40 to BEN-45): events stored beside the model, shown on a card when they
fall in its period and place. A notice never says what the event did to the number (BEN-44): `expected_effect` is
neither shown nor given to the writer. Synthetic names only."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Sequence

from psycopg.types.json import Jsonb

from phase_b.contracts.beside import Event
from phase_b.contracts.ir import IRv1
from phase_b.contracts.response import Notice
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.flow import fmt
from phase_b.index import policy

MAX_SHOWN = 3                                           # BEN-45
TEXT = "In this period: {name}, {start} to {end}."      # BEN-T9
TEXT_PLACE = "In this period: {name}, {start} to {end} in {place}."
MORE = "and {n} more"


def store(conn, tenant_id: str, model: dict, events: Sequence[Event]) -> None:
    """Replace the event list of a client (BEN-40). Every record is checked against the model first (CHK-21): one
    wrong record and nothing is written."""
    from phase_b.s1 import beside                       # local: the loader is not needed to read notices
    beside.check(model, list(events))
    with connect.tenant_scope(conn, tenant_id):
        conn.execute("DELETE FROM phase_b.events WHERE tenant_id = %s", (tenant_id,))
        for i, e in enumerate(events):
            conn.execute("INSERT INTO phase_b.events (tenant_id, position, event) VALUES (%s, %s, %s)",
                         (tenant_id, i, Jsonb(e.model_dump(mode="json"))))


def _read(conn, tenant_id: str) -> list[Event]:
    with connect.tenant_scope(conn, tenant_id):
        rows = conn.execute("SELECT event FROM phase_b.events WHERE tenant_id = %s ORDER BY position",
                            (tenant_id,)).fetchall()
    return [Event.model_validate(r[0]) for r in rows]


def _word(text) -> str:
    return " ".join(str(text).split()).casefold()


def _same(info, a: str, b: str) -> bool:
    """One dimension: the same id, or the same shared_dimension_id."""
    if a == b:
        return True
    ea, eb = info.dim_ext.get(a), info.dim_ext.get(b)
    sa, sb = getattr(ea, "shared_dimension_id", None), getattr(eb, "shared_dimension_id", None)
    return sa is not None and sa == sb


def _place_matches(info, ir: IRv1, member: str, value: str) -> bool:
    """BEN-42: the answer splits by the place column, or filters it with the place among the values."""
    if any(_same(info, d, member) for d in ir.dimensions):
        return True
    return any(_same(info, f.member, member) and f.op in ("eq", "in")
               and _word(value) in {_word(v) for v in f.values} for f in ir.filters)


def _place_visible(info, user: UserContext, view: str, member: str, value: str) -> bool:
    """BEN-43: the user may see the place column, and its rights do not exclude this value."""
    if member not in policy.allowed_members(info, user):
        return False
    acc = policy.resolve(info, user, view, info.dataset_of(member))
    col = member.split(".", 1)[1]
    for g in acc.denies:
        if g.column == col and g.op in ("eq", "in") and _word(value) in {_word(v) for v in g.values}:
            return False
    on_column = [p for p in acc.predicates if p.key == member]
    if acc.kind == "GRANTS" and on_column:
        return any(p.op in ("eq", "in") and _word(value) in {_word(v) for v in p.values} for p in on_column)
    return True


def chosen(events: Sequence[Event], info, user: UserContext, ir: IRv1, start: date, end: date
           ) -> tuple[list[Notice], str | None]:
    """The notices of a card with the period [start, end) (BEN-41 to BEN-45), and "and <n> more" for the notes."""
    last = end - timedelta(days=1)
    shown = []
    for e in events:
        if not e.approved or e.end < start or e.start > last:
            continue
        if e.place is not None:
            if not _place_matches(info, ir, e.place.member, e.place.value):
                continue
            if not _place_visible(info, user, ir.view, e.place.member, e.place.value):
                continue
        shown.append(e)
    shown.sort(key=lambda e: (e.start, e.name))
    day = lambda d: fmt.local_date(d, info.tenant.locale)                            # noqa: E731
    out = [Notice(title=e.name, period_text=f"{day(e.start)} to {day(e.end)}",
                  text=(TEXT_PLACE if e.place else TEXT).format(name=e.name, start=e.start.isoformat(),
                                                               end=e.end.isoformat(),
                                                               place=e.place.value if e.place else ""))
           for e in shown[:MAX_SHOWN]]
    more = MORE.format(n=len(shown) - MAX_SHOWN) if len(shown) > MAX_SHOWN else None
    return out, more


def for_card(conn, ctx, ir: IRv1, start: date | None, end: date | None) -> tuple[list[Notice], str | None]:
    """The notices of one data card, and "and <n> more". No period (all time) gives none."""
    if start is None or end is None:
        return [], None
    events = _read(conn, ctx.tenant_id)
    if not events:
        return [], None
    return chosen(events, policy.get_model(ctx.manifest), ctx.user, ir, start, end)
