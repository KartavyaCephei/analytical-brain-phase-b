"""The ONE place, directly after a statement, that drops the key of a person, puts the masked text in the column of the
name and replaces small counts of people (spec 5: PRV-6, PRV-7, PRV-15, PRV-16, PRV-26). `CubeEngine.execute` calls
`finish` on the rows of the warehouse before anything else reads them.

A masked split sends two hidden columns in the place of the name: the key (it makes the groups) and the masked text
(made in the SQL). A number that is calculated from counts of people sends those counts as hidden columns."""
from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

from phase_b.contracts.ir import IRv1
from phase_b.engine.hidden import NOT_SHOWN, Fewer, Masked
from phase_b.s1 import personal

PREFIX = "prs"
_shuffle = random.SystemRandom().shuffle


def key_name(ds: str, name: str) -> str:
    """The hidden dimension of a view that holds the person key of a masked column."""
    return f"{PREFIX}__{ds}__{name}__key"


def mask_name(ds: str, name: str) -> str:
    """The hidden measure of a view that holds the masked text."""
    return f"{PREFIX}__{ds}__{name}__mask"


def count_name(ds: str, name: str, part: int) -> str:
    """The hidden measure of a view that holds one count of people inside a calculated measure."""
    return f"{PREFIX}__{ds}__{name}__{part}"


def _column(view_name: str) -> str:
    """The id that engine._columns gives to a member of a view."""
    ds, _, rest = view_name.partition("__")
    return f"{ds}.{rest}"


@dataclass(frozen=True)
class RowPlan:
    smallest_group: int
    masks: tuple[tuple[str, str, str], ...] = ()               # (dimension id, key column, mask column)
    counts: tuple[str, ...] = ()                               # measures that are a count of people
    calculated: tuple[tuple[str, tuple[str, ...]], ...] = ()   # measure -> its hidden counts
    order: tuple[str, ...] = ()                                # with a mask: the columns the rows are ordered by
    last: tuple[str, ...] = ()                                 # calculated measures that order the rows

    @property
    def hidden_measures(self) -> tuple[str, ...]:
        """The names in the view of the measures that the statement must read too."""
        names = [mask for _, _, mask in self.masks] + [c for _, cs in self.calculated for c in cs]
        return tuple(dict.fromkeys(n.replace(".", "__", 1) for n in names))


def plan_of(p: personal.Personal, ir: IRv1) -> RowPlan | None:
    """None: the rows of this query hold nothing that must be protected."""
    masks = tuple((d, _column(key_name(*d.split(".", 1))), _column(mask_name(*d.split(".", 1))))
                  for d in ir.dimensions if p.protected(d))
    counts, calculated = [], []
    for m in dict.fromkeys(ir.measures):
        found = p.counts(m)
        if found is None:
            continue
        if found.direct:
            counts.append(m)
        else:
            calculated.append((m, tuple(_column(count_name(*m.split(".", 1), i)) for i in found.parts)))
    if not (masks or counts or calculated):
        return None
    order = [m for m, _ in ir.order_by] or ([] if ir.time_grain else [ir.measures[0]])      # else Cube's own order
    return RowPlan(p.smallest_group, masks, tuple(counts), tuple(calculated),
                   tuple(m for m, _ in ir.order_by) if masks else (),
                   tuple(m for m, _ in calculated if m in order))


def ordered(ir: IRv1, time_dim: str | None) -> IRv1:
    """A list of masked rows always has an order of its own: the order in which the database finds the rows could follow
    the key. Dates first, else the largest value first, as without a mask."""
    if ir.order_by:
        return ir
    by = [(time_dim, "asc")] if ir.time_grain and time_dim else []
    return ir.model_copy(update={"order_by": [*by, (ir.measures[0], "desc")]})


def finish(plan: RowPlan, columns: Sequence[str], rows: Sequence[tuple]) -> tuple[list[str], list[tuple]]:
    """(columns, rows) without a key and without a small count. A row may have more cells than `columns` (the tail of a
    stock query): they stay at the end. A missing column is an error, never "nothing to protect"."""
    at = {c: i for i, c in enumerate(columns)}
    n = plan.smallest_group
    small = lambda v: v is not None and 0 < v < n                                       # noqa: E731
    key_at = {at[key]: at[mask] for _, key, mask in plan.masks}
    names = {at[key]: dim for dim, key, _ in plan.masks}
    counts = {at[m] for m in plan.counts}
    calculated = {at[m]: [at[c] for c in cs] for m, cs in plan.calculated}
    drop = set(key_at.values()) | {i for cs in calculated.values() for i in cs}
    if plan.masks:
        rows = _without_a_hint(rows, [at[c] for c in plan.order])

    def cell(row: tuple, i: int):
        if i in key_at:
            text = row[key_at[i]]
            return None if text is None else Masked(text)
        if i in counts and small(row[i]):
            return Fewer(f"fewer than {n}")
        if i in calculated and any(small(row[c]) for c in calculated[i]):
            return NOT_SHOWN
        return row[i]

    hidden_here = lambda r: any(cell(r, at[m]) is NOT_SHOWN for m in plan.last)          # noqa: E731
    if plan.last:       # the place of a hidden value between two shown ones would give a range for it
        rest = [r for r in rows if hidden_here(r)]
        _shuffle(rest)
        rows = [*(r for r in rows if not hidden_here(r)), *rest]

    keep = [i for i in range(len(columns)) if i not in drop]
    return [names.get(i, columns[i]) for i in keep], [
        (*(cell(r, i) for i in keep), *r[len(columns):]) for r in rows]


def _without_a_hint(rows: Sequence[tuple], order: list[int]) -> list[tuple]:
    """PRV-26: rows with equal order values in a random order."""
    out: list[tuple] = []
    run: list[tuple] = []
    for r in rows:
        if run and [r[i] for i in order] != [run[0][i] for i in order]:
            _shuffle(run)
            out += run
            run = []
        run.append(r)
    _shuffle(run)
    return out + run
