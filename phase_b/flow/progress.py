"""Step 13 (spec block EF 5.3): the progress of a turn. Stub of the seam: nothing is sent.

flow/turn.py calls `emit(turn_id, event)`. `event["type"]` is the line type of 5.3. The events hold the source objects
of the turn, so that this class makes the wire line (contracts/ui.py) and turn.py does not change:

    accepted     turn_id, conversation_id                (wire fields)
    interpreted  card, ctx (LoadedContext), irs          -> chips
    records      card, ctx, visuals (list[VisualSpec])   -> rows (only a time series)
    chart        card, visual (VisualSpec)               (wire fields)
    checking     card                                    (wire fields)
    checked      card, passed                            -> text

`done` and `error` are written by the stream route, which has the reply. It gives each request its own instance with
dataclasses.replace(turn_deps, progress=...). PRG-3: nothing of an event is logged. `emit` must not block."""
from __future__ import annotations


class StreamProgress:
    def emit(self, turn_id: str, event: dict) -> None:
        return None
