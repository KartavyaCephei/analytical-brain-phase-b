"""Producers of the disclosure notes (kinds 2, 4 and 7 of brief 4f). Each returns `{"note:<code>": detail}` labels
that `with_notes` adds to a QueryRun. Only the user's OWN words may be echoed (a dropped filter value); nothing from
the warehouse and no rows. Nothing here goes to the trace."""
from __future__ import annotations

import re
from typing import Iterable

from phase_b.contracts.run import QueryRun
from phase_b.contracts.ir import IRv1
from phase_b.engine.base import RuleNote
from phase_b.flow.disclosures import NOTE, SIDE_IR

_CTRL = re.compile(r"[\x00-\x1f\x7f]+")
_SNAP = re.compile(r"latest snapshot (\d{4}-\d{2}-\d{2})")
_SIDES = re.compile(r"different snapshot days: (.+)")
_DAYS = re.compile(r"average over (\d+(?: to \d+)?) snapshot days")
MAX_USER_TEXT = 80


def user_text(s: str) -> str:
    """The user's own text, one line, control characters removed, at most 80 characters."""
    return re.sub(r"\s+", " ", _CTRL.sub(" ", str(s))).strip()[:MAX_USER_TEXT]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().casefold()


def dropped_note(given: Iterable[str], question: str = "") -> dict[str, str]:
    """A value is echoed only when the user's own question contains it (the planner may paraphrase or invent);
    any other dropped value gets the fixed words "A filter value". Unknown and hidden values look the same."""
    q = _norm(question)
    texts = []
    for g in given:
        t = user_text(g)
        if not t:
            continue
        texts.append(t if _norm(t) and _norm(t) in q else "A filter value")
    texts = list(dict.fromkeys(texts))
    return {f"{NOTE}filter_dropped": ", ".join(texts)} if texts else {}


def snapshot_note(engine_notes: Iterable[str]) -> dict[str, str]:
    """The snapshot day used, the days of two compared sides when they differ, and the number of days of an average."""
    engine_notes, out = [n for n in engine_notes if not isinstance(n, RuleNote)], {}
    for code, pattern in (("latest_snapshot", _SNAP), ("snapshot_days_differ", _SIDES), ("snapshot_days", _DAYS)):
        found = list(dict.fromkeys(m.group(1) for n in engine_notes if (m := pattern.search(n))))
        if found:
            out[f"{NOTE}{code}"] = ", ".join(found)
    return out


def rule_note(engine_notes: Iterable[str]) -> dict[str, str]:
    """What a calculated rule means, and what its number leaves out (RUL-T1 to RUL-T5)."""
    texts = list(dict.fromkeys(str(n) for n in engine_notes if isinstance(n, RuleNote)))
    return {f"{NOTE}business_rule": " ".join(texts)} if texts else {}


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


def duplicate_note(shaped: Iterable) -> dict[str, str]:
    """How many runs of a card repeat the (shape, measure, dimension, time range) of an earlier run, so that 4d's
    visuals step dropped their chart (spec 10: no duplicates). The count is only a flag; the text is fixed."""
    from phase_b.flow import visuals                    # 4d's own key and eligibility rule: one definition
    seen, dups = set(), 0
    for sr in shaped:
        if not visuals.has_visual(sr):
            continue
        # 4d's key includes the filters (spec 10 dedupe fix); the compare is added here, as before
        key = (visuals.dedupe_key(sr), sr.run.ir.model_dump_json(include={"filters", "compare"}) if sr.run.ir else "")
        if key in seen:
            dups += 1
        seen.add(key)
    return {f"{NOTE}duplicate_chart": str(dups)} if dups else {}


def default_notes_of(resolved) -> dict[str, str]:
    """`default_notes` from a B6 ResolvedIR: what B6 applied and the period it resolved. A missing attribute gives no
    note: a note never fails a card."""
    applied = list(getattr(resolved, "applied", None) or [])
    t = getattr(resolved, "time", None)
    start, end = getattr(t, "start", None), getattr(t, "end", None)
    out = default_notes(applied, f"{start} to {end}" if start and end else "all time")
    if dated := getattr(resolved, "date_notes", None):
        out[f"{NOTE}date_notes"] = " ".join(dated)
    return out


def merged(plan_notes: dict[int, dict[str, str]], indices: Iterable[int]) -> dict[str, str]:
    """The notes of every listed plan (the sides of a combine card): values of one code are joined, once each."""
    out: dict[str, list[str]] = {}
    for i in indices:
        for k, v in plan_notes.get(i, {}).items():
            if v not in out.setdefault(k, []):
                out[k].append(v)
    return {k: (" " if k == f"{NOTE}date_notes" else ", ").join(v) for k, v in out.items()}


def side_ir_labels(irs: list[IRv1], side_indices: list[int]) -> dict[str, str]:
    """The IRs of the sides after the first, for HowMade (the cross run itself carries the first side's IR)."""
    return {f"{SIDE_IR}{j}": irs[j].model_dump_json() for j in side_indices[1:]}


def side_irs(labels: dict[str, str]) -> list[IRv1]:
    return [IRv1.model_validate_json(v) for k, v in sorted(labels.items()) if k.startswith(SIDE_IR)]
