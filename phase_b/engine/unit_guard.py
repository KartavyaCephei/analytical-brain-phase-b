"""Currency and unit guard (v1.1, CUR-1 to CUR-8): one number is never made from two currencies or two units.

A measure may name a `currency_column` and / or a `unit_column` of its own dataset. The engine adds three hidden Cube
measures for each such column (smallest value, largest value, rows where it is blank), reads them with every result row
inside the same row security, checks them here and removes them. Text is compared without case and outer spaces."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from phase_b.contracts.ir import IRv1
from phase_b.flow.naming import display_name

Kind = Literal["currency", "unit"]
PREFIX = "grd"
PARTS = ("lo", "hi", "blank")
CODES = frozenset({"mixed_currency", "mixed_unit", "unknown_currency", "unknown_unit"})
Units = Mapping[tuple[str, str], frozenset[str]]        # (measure id, kind) -> the guard values of the whole result


class GuardRefusal(Exception):
    """An extra statement of a run (a share denominator, a grand total) was refused by the guard: the run is refused."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class GuardValue:
    low: str | None
    high: str | None
    blanks: int


@dataclass(frozen=True)
class GuardResult:
    code: str | None                          # mixed_currency | mixed_unit | unknown_currency | unknown_unit
    row_units: tuple[str | None, ...] = ()


@dataclass(frozen=True)
class GuardColumn:
    """One guard column of a query and the selected measures it protects."""
    kind: Kind
    dataset: str
    column: str
    measures: tuple[str, ...]

    def ids(self) -> tuple[str, ...]:
        """The member id of each hidden output column, in the form engine._columns gives."""
        return tuple(f"{PREFIX}.{self.dataset}__{self.column}__{p}" for p in PARTS)


@dataclass(frozen=True)
class GuardPlan:
    columns: tuple[GuardColumn, ...]
    one_for_all: bool


def guard_name(column: str, part: str) -> str:
    """The hidden measure in the Cube of the dataset."""
    return f"{PREFIX}__{column}__{part}"


def view_name(dataset: str, column: str, part: str) -> str:
    """The same measure inside a Cube view."""
    return f"{PREFIX}__{dataset}__{column}__{part}"


def _norm(value) -> str | None:
    return None if value is None else str(value).strip().upper()


def check_rows(kind: Kind, rows: Sequence[GuardValue], *, one_for_all: bool) -> GuardResult:
    """`one_for_all`: the complete result needs one currency (a rank, a share, an order by value, ...). A row with no
    guard value and no blanks read no data (a total over no rows): it has no unit and is not refused."""
    units: list[str | None] = []
    blank = False
    for r in rows:
        low, high = _norm(r.low), _norm(r.high)
        if low and high and low != high:
            return GuardResult(f"mixed_{kind}")
        blank = blank or bool(r.blanks) or low == "" or high == ""
        units.append(low or None)
    if one_for_all and len({u for u in units if u}) > 1:
        return GuardResult(f"mixed_{kind}")
    if blank:
        return GuardResult(f"unknown_{kind}")
    return GuardResult(None, tuple(units))


def needs_one_unit(ir: IRv1) -> bool:
    """CUR-5: the rows are compared or added with each other. A limit without an order counts: Cube then orders by
    the first measure, so the cut compares values."""
    names_measure = any(m in ir.measures or "." not in m for m, _ in ir.order_by)
    return bool(ir.share is not None or ir.rank is not None or ir.having or ir.compare is not None or names_measure
                or (ir.limit is not None and not ir.order_by and ir.dimensions))


def columns_of(info, measures: Sequence[str]) -> tuple[GuardColumn, ...]:
    """The guard columns of `measures`, one entry for each (kind, dataset, column)."""
    found: dict[tuple, list[str]] = {}
    for mid in measures:
        ext = info.metric_ext(mid)
        if ext is None:
            continue
        ds = mid.split(".", 1)[0]
        for kind, col in (("currency", ext.currency_column), ("unit", ext.unit_column)):
            if col:
                found.setdefault((kind, ds, col), []).append(mid)
    return tuple(GuardColumn(k, ds, c, tuple(ms)) for (k, ds, c), ms in found.items())


def check_result(plan: GuardPlan, columns: Sequence[str], rows: Sequence[tuple]
                 ) -> tuple[str | None, list[str], list[tuple], dict[str, tuple[str | None, ...]], Units]:
    """(refusal code or None, columns and rows without the hidden ones, unit of each row by measure id, all units of
    the result by measure id and kind)."""
    at = {c: i for i, c in enumerate(columns)}
    hidden: set[int] = set()
    code: str | None = None
    units: dict[str, tuple[str | None, ...]] = {}
    found: dict[tuple[str, str], frozenset[str]] = {}
    for g in plan.columns:
        lo, hi, blank = (at[c] for c in g.ids())            # a missing column is an error, never "no guard"
        hidden |= {lo, hi, blank}
        res = check_rows(g.kind, [GuardValue(r[lo], r[hi], int(r[blank] or 0)) for r in rows],
                         one_for_all=plan.one_for_all)
        code = code or res.code
        for m in g.measures:
            units.setdefault(m, res.row_units)              # currency first: it is what the number is shown with
            found[(m, g.kind)] = frozenset(u for u in res.row_units if u)
    keep = [i for i in range(len(columns)) if i not in hidden]
    return code, [columns[i] for i in keep], [tuple(r[i] for i in keep) for r in rows], units, found


def joined_code(sides: Sequence[Units], *, one_for_all: bool, each: bool = False) -> str | None:
    """CUR-5 for the sides of a joined result, each already valid on its own. `one_for_all`: the sides are combined,
    ranked or ordered by value, so all their guarded measures need one currency. Without it only a measure that is on
    several sides needs one: the same measure twice is a comparison, also when the caller does the calculation.
    `each`: every measure is combined only with itself (a comparison of several measures), so each one needs one."""
    groups: dict[tuple[str, str | None], list[frozenset[str]]] = {}
    for side in sides:
        for (measure, kind), units in side.items():
            groups.setdefault((kind, None if one_for_all and not each else measure), []).append(units)
    for (kind, _), found in groups.items():
        if (one_for_all or len(found) > 1) and len(frozenset().union(*found)) > 1:
            return f"mixed_{kind}"
    return None


def joined_units(sides: Sequence[Units], *, each: bool = False) -> dict[str, tuple[str, ...]]:
    """For `shown_unit` on a joined result: each guarded measure -> the units of ALL sides (currency before unit), so
    that a joined result shows a unit only when every guarded number in it has that unit. `each`: only the units of the
    measure itself, for a comparison that shows several measures beside each other."""
    firsts = [{m: units for (m, _), units in reversed(list(side.items()))} for side in sides]
    if each:
        return {m: tuple(sorted(frozenset().union(*(f.get(m, ()) for f in firsts)))) for one in firsts for m in one}
    every = tuple(sorted(frozenset().union(*(u for f in firsts for u in f.values()))))
    return {m: every for f in firsts for m in f}


def shown_unit(row_units: dict[str, tuple[str | None, ...]], measure: str, fixed: str | None) -> str | None:
    """CUR-6: the unit a number is shown with. The fixed unit of the model is only for a measure with no guard column;
    rows with different currencies have no common one."""
    if measure not in row_units:
        return fixed
    units = {u for u in row_units[measure] if u}
    return units.pop() if len(units) == 1 else None


def offer(code: str | None, info, visible: set[str], ir: IRv1) -> str | None:
    """CUR-7: "show it by <currency column>" after a mixed_* refusal, only for a dimension the user may see and does
    not group by yet. Never names a value or a hidden column."""
    for g in columns_of(info, ir.measures):
        mid = f"{g.dataset}.{g.column}"
        if code == f"mixed_{g.kind}" and mid in visible and info.kinds.get(mid) == "dimension" \
                and mid in info.view_members(ir.view) and mid not in ir.dimensions:
            return f"Show it by {display_name(info, mid)}."
    return None
