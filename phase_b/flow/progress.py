"""Step 13 (spec block EF 5.3): the progress of a turn: the events of flow/turn.py made into the lines of
contracts/ui.py.

`StreamProgress()` has no listener and keeps nothing (the served default, for /ask and /clarify). The stream route
gives each request its own `StreamProgress(listen=True)`. `emit` never blocks and never raises; at most `MAX_LINES`
lines wait, and after `close` (the browser left) nothing is kept. Nothing of an event is logged (PRG-3).

flow/turn.py calls `emit(turn_id, event)`; `event["type"]` is the line type:
    accepted turn_id, conversation_id, ctx (None: refused), now | interpreted card, ctx, irs | records card, ctx, visuals
    chart card, visual | checking card | checked card, passed"""
from __future__ import annotations

import logging
from collections import deque
from zoneinfo import ZoneInfo

from phase_b.contracts import ui
from phase_b.flow import b6_resolve, fmt
from phase_b.flow.evidence import Names, filters_of, time_words
from phase_b.index import policy

log = logging.getLogger("phase_b.progress")
MAX_LINES = 200
CHECKED = {True: "The numbers were checked.", False: "A number did not match, so the text is not shown."}


def _chips(ctx, irs) -> list[str]:
    """Display names of metric, split, filters and dates. A member that the user may not see has no chip."""
    names, chips = Names(ctx), []
    for ir in irs:
        chips += names.all_of(ir.view, ir.measures)
        chips += names.all_of(ir.view, ir.dimensions)
        chips += [t for t in (names.filter(ir.view, f) for f in filters_of(ir)) if t is not None]
        dates = time_words(ir.time)
        if dates:
            chips.append(dates)
    return list(dict.fromkeys(chips))


def _records(visuals) -> list[ui.RecordRow]:
    """The last four dates of a time series with one value column, in the ready texts of the visual (UI-1)."""
    for v in visuals:
        if v.kind == "line" and v.data is not None and len(v.data.columns) == 2 and v.data.text:
            return [ui.RecordRow(label=row[0], value_text=row[1]) for row in v.data.text[-4:]]
    return []


def _asked_at(ctx, now) -> str | None:
    if ctx is None or now is None:
        return None
    tenant = policy.get_model(ctx.manifest).tenant
    zone = ZoneInfo(b6_resolve.effective_timezone(None, ctx.user.timezone, tenant.calendar.timezone))
    return fmt.local_moment(now, zone, tenant.locale)


def line_of(event: dict):
    """The contract line of an event; None when the phase has no content (PRG-8)."""
    kind = event["type"]
    if kind == "accepted":
        return ui.AcceptedLine(turn_id=event["turn_id"], conversation_id=event["conversation_id"],
                               asked_at_text=_asked_at(event.get("ctx"), event.get("now")))
    if kind == "interpreted":
        chips = _chips(event["ctx"], event["irs"])
        return ui.InterpretedLine(card=event["card"], chips=chips) if chips else None
    if kind == "records":
        rows = _records(event["visuals"])
        return ui.RecordsLine(card=event["card"], rows=rows) if rows else None
    if kind == "chart":
        return ui.ChartLine(card=event["card"], visual=event["visual"])
    if kind == "checking":
        return ui.CheckingLine(card=event["card"])
    if kind == "checked":
        return ui.CheckedLine(card=event["card"], passed=event["passed"], text=CHECKED[bool(event["passed"])])
    return None


class StreamProgress:
    def __init__(self, listen: bool = False) -> None:
        self._open = listen
        self._lines: deque[str] = deque(maxlen=MAX_LINES)

    def emit(self, turn_id: str, event: dict) -> None:
        if not self._open:
            return None
        try:
            line = line_of(event)
            if line is not None:
                self._lines.append(line.model_dump_json())
        except Exception as e:      # noqa: BLE001 - progress never fails a turn; a message could hold data
            log.warning("progress line failed: %s", type(e).__name__)
        return None

    def take(self) -> str | None:
        """The oldest waiting line, or None."""
        try:
            return self._lines.popleft()
        except IndexError:
            return None

    def close(self) -> None:
        self._open = False
        self._lines.clear()
