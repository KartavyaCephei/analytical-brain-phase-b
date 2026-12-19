"""Producers of the disclosure notes (kinds 2, 4 and 7 of brief 4f). Each returns `{"note:<code>": detail}` labels
that `with_notes` adds to a QueryRun. Only the user's OWN words may be echoed (a dropped filter value); nothing from
the warehouse and no rows. Nothing here goes to the trace."""
from __future__ import annotations

import re
from typing import Iterable

from phase_b.contracts.run import QueryRun
from phase_b.flow.disclosures import NOTE

_CTRL = re.compile(r"[\x00-\x1f\x7f]+")
_SNAP = re.compile(r"latest snapshot (\d{4}-\d{2}-\d{2})")
MAX_USER_TEXT = 80


def user_text(s: str) -> str:
    """The user's own text, one line, control characters removed, at most 80 characters."""
    return re.sub(r"\s+", " ", _CTRL.sub(" ", str(s))).strip()[:MAX_USER_TEXT]


def dropped_note(given: Iterable[str]) -> dict[str, str]:
    texts = [t for t in (user_text(g) for g in given) if t]
    return {f"{NOTE}filter_dropped": ", ".join(dict.fromkeys(texts))} if texts else {}


def snapshot_note(engine_notes: Iterable[str]) -> dict[str, str]:
    days = list(dict.fromkeys(m.group(1) for n in engine_notes if (m := _SNAP.search(n))))
    return {f"{NOTE}latest_snapshot": ", ".join(days)} if days else {}


def default_notes(applied: Iterable[str], time_text: str) -> dict[str, str]:
    applied = list(applied)
    out: dict[str, str] = {}
    for code in ("default_time_range", "all_time_default"):
        if code in applied:
            out[f"{NOTE}{code}"] = time_text
    members = [a.split(":", 1)[1] for a in applied if a.startswith("default_filter:")]
    if members:
        out[f"{NOTE}default_filters"] = ", ".join(members)
    return out


def with_notes(run: QueryRun, labels: dict[str, str]) -> QueryRun:
    """Add labels; a label the run already has is kept."""
    if not labels:
        return run
    return run.model_copy(update={"derived_labels": {**labels, **run.derived_labels}})
