"""Known data problems on a data card (HON-10 to HON-24). No database, no log, no trace: the text of a record goes
to the card only."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Sequence

from phase_b.contracts.beside import DataProblem
from phase_b.contracts.ir import IRv1
from phase_b.contracts.response import CardProblem
from phase_b.contracts.user import UserContext
from phase_b.engine import calculated_rules
from phase_b.flow import fmt
from phase_b.flow.naming import display_name
from phase_b.index import policy
from phase_b.index.cards import _synonyms
from phase_b.s1 import value_meaning
from phase_b.s1.lineage import Lineage

SHOWN_STATES = frozenset({"open", "accepted", "handled"})
_ORDER = {"critical": 0, "warning": 1, "info": 2}
NEUTRAL = "Part of the data behind this answer has a known problem."
LATE = "Data may be late. The newest data is from {day}."


@dataclass
class Used:
    members: set[str]                  # members of the plans and every column that they read
    tables: dict[str, set[str]]        # table -> the business lines in which the card reads it


def _known(info, member: str) -> bool:
    return info.is_field(member) or info.is_metric(member)


def _planned(info, ir: IRv1) -> set[str]:
    compare = ir.compare
    filters = [*ir.filters, *((*compare.filter_left, *compare.filter_right) if compare else ())]
    ext = info.views[ir.view].ext
    out = {*ir.measures, *ir.dimensions, *(f.member for f in filters), *(m for m, _ in ir.order_by),
           *(df.filter.member for df in ext.default_filters),
           *(h.measure for h in ir.having if isinstance(h.measure, str))}
    for rule in filter(None, (calculated_rules.find(info, r.name) for r in ir.rules)):      # a business rule reads its own data
        out |= {*calculated_rules.members(info, rule, ir.view)}
    if ir.rank is not None:
        out |= {*ir.rank.partition_by, *([ir.rank.by] if isinstance(ir.rank.by, str) else [])}
    if ir.share is not None:
        out |= {ir.share.measure, ir.share.by}
    periods = [ir.time, *((compare.period_a, compare.period_b) if compare else ())]
    dated = ir.time_grain is not None or (compare is not None and compare.kind != "segments") \
        or any(p is not None and p.kind != "all_time" for p in periods) \
        or any((e := info.metric_ext(m)) is not None and e.additivity == "semi_additive" for m in ir.measures)
    if dated:                                                  # the date column of the period
        out |= {(p.time_dim if p is not None else None) or ext.default_time_dim for p in periods}
    return {m for m in out if _known(info, m)}


def _chain(info, start: str, end: str) -> list[str]:
    """The tables on the shortest chain of links from `start` to `end`."""
    links: dict[str, list[str]] = {}
    for r in info.doc.get("relationships") or []:
        links.setdefault(r["from"], []).append(r["to"])
        links.setdefault(r["to"], []).append(r["from"])
    paths, queue = {start: [start]}, [start]
    for table in queue:
        for other in links.get(table, []):
            if other not in paths:
                paths[other] = [*paths[table], other]
                queue.append(other)
    return paths.get(end, [end])


def used(info, irs: Sequence[IRv1]) -> Used:
    """HON-11, HON-12."""
    lineage = Lineage(info._m)
    members: set[str] = set()
    tables: dict[str, set[str]] = {}
    for ir in irs:
        if ir is None or ir.view not in info.views:
            continue
        found = _planned(info, ir)
        pending = list(found)
        while pending:
            for source in lineage.inputs.get(pending.pop(), ()):
                if _known(info, source) and source not in found:
                    found.add(source)
                    pending.append(source)
        members |= found
        own = {info.dataset_of(m) for m in found}
        for start in {info.dataset_of(m) for m in ir.measures if _known(info, m)}:
            for table in list(own):
                own |= set(_chain(info, start, table))
        for table in own:
            tables.setdefault(table, set()).add(ir.view)
    return Used(members, tables)


def _periods(resolved: Sequence) -> list[tuple[date | None, date | None]]:
    """The period of each plan, or the two sides of its comparison."""
    out = []
    for r in resolved:
        c = r.compare
        if c is not None and c.current is not None:
            out += [p for p in (c.current, c.previous) if p is not None]
        else:
            out.append((r.time.start, r.time.end))
    return out


def _overlaps(record: DataProblem, start: date | None, end: date | None) -> bool:
    """HON-14: a common day; a missing bound is open."""
    return (start is None or record.affected_end is None or start < record.affected_end) and \
        (end is None or record.affected_start is None or record.affected_start < end)


def _visible(info, user: UserContext) -> set[str]:
    """HON-23: a member of a business line by its policy views; a plain column by table access and column blocks."""
    out = set(policy.member_views(info, user))
    for view in policy.allowed_views(info, user):
        for member in info._m.fields:
            if member not in info.member_views and info.dataset_of(member) in info.views[view].datasets:
                access = policy.resolve(info, user, view, info.dataset_of(member))
                if access.kind != "DENIED" and member not in access.blocked:
                    out.add(member)
    return {m for m in out if (ext := info.dim_ext.get(m)) is None or ext.pii != "hide"}


def _hidden_names(info, hidden: set[str]) -> re.Pattern | None:
    """Business names, synonyms, column names and values with a meaning of the members that this user may not see."""
    names: set[str] = set()
    for member in hidden:
        names |= {display_name(info, member), member.split(".", 1)[1], *_synonyms(info.field(member) or {}),
                  *info.glossary_names(member)}
        for word, stored in value_meaning.of(info, member).items():         # VAL-23
            names |= {word, *stored}
    words = sorted((n.strip() for n in names if n.strip()), key=len, reverse=True)
    return re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, words))})(?!\w)", re.IGNORECASE) if words else None


def _sentence(info, record: DataProblem) -> str:
    """HON-21."""
    body = record.text.strip()
    out = f"Known problem ({record.severity}): {body}" + ("" if body.endswith((".", "!", "?")) else ".")
    day = lambda d: fmt.local_date(d, info.tenant.locale)                    # noqa: E731
    first = None if record.affected_start is None else day(record.affected_start)
    last = None if record.affected_end is None else day(record.affected_end - timedelta(days=1))
    if first and last:
        return f"{out} Affected: {first} to {last}."
    if first:
        return f"{out} Affected: from {first}."
    return f"{out} Affected: until {last}." if last else out


def unknown(model, records: Sequence[DataProblem]) -> int:
    """HON-05: records whose target the served version does not have."""
    info = policy.get_model(model)
    return sum(1 for r in records if r.target not in info.datasets and not _known(info, r.target))


def for_card(model, user: UserContext, records: Sequence[DataProblem], irs: Sequence[IRv1],
             resolved: Sequence) -> list[CardProblem]:
    """The problems of one data card: each once, critical first, then by start (HON-15)."""
    if not records:
        return []
    info = policy.get_model(model)
    reads = used(info, irs)
    periods = _periods(resolved)
    matched = [r for r in records
               if r.state in SHOWN_STATES and not r.repaired
               and (r.target in reads.tables or r.target in reads.members)
               and any(_overlaps(r, *p) for p in periods)]
    if not matched:
        return []
    matched.sort(key=lambda r: (_ORDER[r.severity], r.affected_start or date.min))
    visible = _visible(info, user)
    names = _hidden_names(info, (set(info._m.fields) | set(info._m.metrics)) - visible)
    out: list[CardProblem] = []
    seen: set[tuple[str, str]] = set()
    neutral = False
    for r in matched:
        table = r.target if r.target in info.datasets else info.dataset_of(r.target)
        access = [policy.resolve(info, user, view, table) for view in reads.tables.get(table, ())]
        hidden = (r.target not in info.datasets and r.target not in visible) \
            or any(a.kind == "DENIED" for a in access) \
            or any(a.kind == "GRANTS" or a.denies for a in access) \
            or (names is not None and names.search(r.text) is not None)
        if hidden:                                             # HON-22: one line, with the highest severity
            if not neutral:
                neutral = True
                out.append(CardProblem(severity=r.severity, text=NEUTRAL))
            continue
        line = _sentence(info, r)
        if (r.severity, line) not in seen:
            seen.add((r.severity, line))
            out.append(CardProblem(severity=r.severity, text=line))
    return out


def with_late_warning(model, problems: Sequence[CardProblem], day: date) -> list[CardProblem]:
    """HON-56."""
    info = policy.get_model(model)
    late = CardProblem(severity="warning", text=LATE.format(day=fmt.local_date(day, info.tenant.locale)))
    return sorted([*problems, late], key=lambda p: _ORDER[p.severity])
