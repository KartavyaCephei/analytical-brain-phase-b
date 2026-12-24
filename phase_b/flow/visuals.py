"""Deterministic visual rules (spec 10, 8.5, 12.2; plan Step 4d, owner answers Q3, Q7, Q9, Q14).

Shaped runs in, VisualSpec / TableSpec out. Pure code: no database, no LLM, no calculation.
Totals, shares and derived values are never computed here; they come from the shaped runs.
The subtitle is copied from ShapedRun; only the title (measure label + unit) is built here.
Single-run derived and baseline column names are shared with B10. Calc supplies values and
labels, not row column names; crossview supplies its own card-level operator keys.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from phase_b.config import LIMITS
from phase_b.engine.hidden import Hidden, Masked
from phase_b.contracts.run import TableSpec, VisualSpec
from phase_b.flow.b10_shape import baseline_col, derived_key, period_text, split_derived_key
from phase_b.flow.naming import split_side, unique_names

if TYPE_CHECKING:  # ShapedRun is owned by flow/steps.py
    from phase_b.flow.steps import ShapedRun
    from phase_b.flow.b7_validate import Dispatch

P_ASKED, P_TREND, P_DRIVER, P_SHARE = 1, 2, 3, 4
_NO_VISUAL = ("empty", "diagnostic")
_BREAKDOWN = ("ranking", "category_breakdown", "share_of_total")
_TABLE_SHAPES = ("multi_dim_matrix", "value_list")
_DIVERGING_OPS = ("diff", "pct_diff")
_TOTAL_SUFFIX = "total"


@dataclass
class CardVisuals:
    """Visual output of one card."""
    kpi_cards: list[VisualSpec] = field(default_factory=list)
    charts: list[VisualSpec] = field(default_factory=list)
    tables: list[TableSpec] = field(default_factory=list)
    overflow_tables: list[TableSpec] = field(default_factory=list)


@dataclass
class _Item:
    """A candidate visual and the run it came from (for overflow)."""
    spec: VisualSpec
    srs: list


def format_label(value: Any, display_format: str | None) -> str:
    """Label text of a category value. raw_id keeps leading zeros and adds no separators."""
    if value is None:
        return ""
    if display_format == "raw_id":
        return value if isinstance(value, str) else str(value)      # never any separator
    return str(value)


# ---------- small readers ----------
def _measure(sr) -> str:
    return sr.run.ir.measures[0]


def _measures(sr) -> list[str]:
    """The measures that get their own cards and charts: all of a comparison, else the first one."""
    return list(sr.run.ir.measures) if _compare(sr) else [_measure(sr)]


def _dims(sr) -> list[str]:
    return list(sr.run.ir.dimensions)


def _compare(sr):
    return sr.run.ir.compare


def _sides_of(sr) -> list:
    """The columns of the side values of a joined run ("a:<measure>", "b:<measure>")."""
    return [c for c in sr.columns if split_side(c.key)[0]]


def _ops(sr) -> list[str]:
    """The ops of the run, the changes first: as asked, else (default ops, or a joined run) those that have a value."""
    ops = list(_compare(sr).ops) if _compare(sr) else []
    if not ops:
        keys = dict.fromkeys([*sr.run.derived_metrics, *(sr.rows[0] if sr.rows else ())])
        ops = [op for op, m in map(split_derived_key, keys)
               if m == _measure(sr) and not split_side(derived_key(op, m))[0]]
    return sorted(ops, key=lambda op: _DIVERGING_OPS.index(op) if op in _DIVERGING_OPS else len(_DIVERGING_OPS))


def _title(sr, measure: str | None = None) -> str:
    """Name and unit. In a comparison of several measures: of `measure`, else the names of all of them."""
    if len(_measures(sr)) > 1:
        if measure is None:
            return " / ".join(sr.measure_labels.get(m, m) for m in _measures(sr))
        name = sr.measure_labels.get(measure, measure)
        unit = next((c.unit for c in sr.columns if c.key == measure), None)
        return f"{name} ({unit})" if unit else name
    return f"{sr.measure_label} ({sr.unit})" if sr.unit else sr.measure_label


def _time_range(sr):
    t = sr.run.ir.time
    return (t.start, t.end) if t else None


def _filters_key(sr) -> tuple:
    return tuple(sorted(f.model_dump_json() for f in sr.run.ir.filters))


def dedupe_key(sr):
    """Spec 10 "no duplicates": (shape, measure, dimension, time range) plus the filters and the comparison, so the same
    slice with different filters is two charts, not one."""
    compare = _compare(sr)
    return (sr.run.shape, tuple(_measures(sr)), tuple(_dims(sr)), _time_range(sr), _filters_key(sr),
            compare and compare.model_dump_json())


def _priority(sr) -> int:
    if sr.asked_for:
        return P_ASKED
    if sr.run.shape == "share_of_total":
        return P_SHARE
    if sr.run.shape == "time_series" or _compare(sr):
        return P_TREND
    return P_DRIVER


def has_visual(sr) -> bool:
    r = sr.run
    return r.status == "ok" and r.shape is not None and r.shape not in _NO_VISUAL


# ---------- spec builders ----------
def _spec(kind, sr, priority, *, dimension=None, dimension_label=None, series=(), partial=(),
          run_ids=None, title=None, subtitle=None, measure=None) -> VisualSpec:
    return VisualSpec(kind=kind, run_ids=run_ids or [sr.run.run_id], title=title or _title(sr, measure or _measure(sr)),
                      subtitle=sr.subtitle if subtitle is None else subtitle,
                      measure=measure or _measure(sr), dimension=dimension,
                      dimension_label=dimension_label or sr.dimension_label,
                      series=list(series), partial_buckets=list(partial), priority=priority)


def _has(sr, kind) -> bool:
    return any(isinstance(v, kind) for r in sr.rows for v in r.values())


def _table(sr, title: str | None = None) -> TableSpec:
    cols: list[str] = []
    for row in sr.rows:
        cols += [k for k in row if k not in cols]
    if not cols:
        cols = [*_dims(sr), *sr.run.ir.measures]
    cols += [k for k in sr.run.derived_metrics if k not in cols]
    meta = sr.run.rows_meta
    return TableSpec(run_id=sr.run.run_id, title=title or _title(sr), columns=cols,
                     truncated=bool(meta and meta.truncated),
                     grand_total=meta.grand_total if meta else None)


def _share_kind(sr, limits) -> str:
    m = _measure(sr)
    negative = any(isinstance(r.get(m), (int, float)) and r[m] < 0 for r in sr.rows)
    ok = len(sr.rows) <= limits.max_share_slices and not negative
    return "donut" if ok else "bar_h"


def _breakdown_kind(sr, limits, m: str) -> tuple[str, list[str]]:
    if sr.run.shape == "share_of_total":
        return _share_kind(sr, limits), []
    if not _compare(sr):
        return "bar_h", []
    delta = [derived_key(op, m) for op in _ops(sr) if op in _DIVERGING_OPS]
    if delta:                           # one of them: an amount and a percent do not fit on one axis
        return "bar_diverging", delta[:1]
    return "bar_grouped", [m, baseline_col(m)]


def _side_charts(sr, pr, dim) -> list[VisualSpec]:
    """A joined breakdown or trend: the sides of one unit in one chart."""
    trend = sr.run.shape == "time_series"
    partial = sr.run.rows_meta.partial_period_buckets if trend and sr.run.rows_meta else ()
    units: dict[str, list] = {}
    for c in _sides_of(sr):
        units.setdefault(c.unit or c.member_id, []).append(c)
    out = []
    for cols in units.values():
        title = None if len({c.member_id for c in _sides_of(sr)}) == 1 else " / ".join(c.name for c in cols) \
            + (f" ({cols[0].unit})" if cols[0].unit else "")
        out.append(_spec("line" if trend else "bar_grouped" if len(cols) > 1 else "bar_h", sr, pr, title=title,
                         dimension=None if trend else dim, series=[c.key for c in cols], measure=cols[0].member_id,
                         partial=partial))
    return out


def _charts_of(sr, limits) -> list[VisualSpec]:
    """The charts of one run: one, one per unit of a joined run, or one per measure of a comparison (never two units on one
    axis); none when the shape gets no chart."""
    shape, pr = sr.run.shape, _priority(sr)
    if len(sr.rows) < 2:
        return []
    dim = _dims(sr)[0] if _dims(sr) else None
    if shape == "time_series":
        if _sides_of(sr):
            return _side_charts(sr, pr, dim)
        if _compare(sr) and dim:
            return []                   # one line for each side cannot show several categories: the table has them
        return [_spec("line", sr, pr, series=[m, baseline_col(m)] if _compare(sr) else [m], measure=m,
                      partial=sr.run.rows_meta.partial_period_buckets if sr.run.rows_meta else ()) for m in _measures(sr)]
    if shape in _BREAKDOWN:
        if _sides_of(sr):
            return _side_charts(sr, pr, dim)
        return [_spec(kind, sr, pr, dimension=dim, series=series, measure=m)
                for m in _measures(sr) for kind, series in [_breakdown_kind(sr, limits, m)]]
    return []


def _kpi(sr, pr, *, series=(), suffix="", subtitle=None, measure=None) -> VisualSpec:
    column = next((c for c in sr.columns if series and c.key == series[0]), None)
    if column is None:
        title = _title(sr, measure or _measure(sr)) + (f": {suffix}" if suffix else "")
    else:                       # the column's own name and unit (a percent change has no currency)
        title = f"{column.name} ({column.unit})" if column.unit else column.name
    return _spec("kpi_card", sr, pr, title=title, series=series, subtitle=subtitle, measure=measure)


def _derived_cards(sr, pr) -> list[VisualSpec]:
    out = []
    for op in _ops(sr):
        for m in _measures(sr):
            key = derived_key(op, m)
            label = sr.run.derived_labels.get(key)
            sub = f"{sr.subtitle}; {label}" if label else sr.subtitle
            out.append(_kpi(sr, pr, series=[key], suffix=op, subtitle=sub, measure=m))
    return out


def _side_cards(sr, pr) -> list[VisualSpec]:
    """One card per side total of a joined run ("a:<measure>", "b:<measure>"), each with its own period
    when the periods differ."""
    periods = {c.key: period_text(c.period) for c in _sides_of(sr)}
    if len(set(periods.values())) < 2:
        periods = {}                    # the subtitle of the run is right for every side
    sides = [(key, *split_side(key)) for key in (sr.rows[0] if sr.rows else ())]
    return [_kpi(sr, pr, series=[key], suffix=f"side {side}", subtitle=periods.get(key), measure=member)
            for key, side, member in sides if side]


def _scalar_cards(sr, with_derived: bool) -> list[VisualSpec]:
    """Current card (or one per side), baseline card for a compare, one card per derived op. With several measures:
    the current card of each, then the baseline of each, then the ops. The first max_kpi_cards_per_card are shown; the
    overflow table holds every value."""
    pr = _priority(sr)
    cards = _side_cards(sr, pr) or [_kpi(sr, pr, series=[m] if _compare(sr) else (), measure=m) for m in _measures(sr)]
    if _compare(sr):
        cards += [_kpi(sr, pr, series=[baseline_col(m)], suffix="baseline", measure=m) for m in _measures(sr)]
    if with_derived:
        cards += _derived_cards(sr, pr)
    return cards


# ---------- cross-view ----------
def _sides(shaped):
    return [s for s in shaped if s.run.purpose == "cross_view_side"]


def _all_sides_ok(shaped) -> bool:
    return all(s.run.status == "ok" for s in _sides(shaped))


def _merge_case2(group) -> VisualSpec | None:
    """Same-unit sides of cross-view case 2 as one multi-series chart."""
    first = group[0]
    kind = "line" if first.run.shape == "time_series" else "bar_grouped"
    subs: list[str] = []
    for s in group:
        if s.subtitle not in subs:
            subs.append(s.subtitle)
    partial: list[str] = []
    for s in group:
        for b in (s.run.rows_meta.partial_period_buckets if s.run.rows_meta else []):
            if b not in partial:
                partial.append(b)
    dim = _dims(first)[0] if _dims(first) else None
    return _spec(kind, first, min(_priority(s) for s in group), dimension=dim,
                 series=[_measure(s) for s in group], partial=partial,
                 run_ids=[s.run.run_id for s in group],
                 title=" / ".join(unique_names([(s.measure_label, s.run.ir.view, _measure(s)) for s in group]))
                 + (f" ({first.unit})" if first.unit else ""),
                 subtitle=" | ".join(subs))


def _case2_groups(shaped):
    """(merged groups, remaining runs): same shape, unit, dimension and grain, 2+ rows each."""
    buckets: dict[tuple, list] = {}
    for s in _sides(shaped):
        if has_visual(s) and len(s.rows) >= 2 and s.run.shape in ("time_series",
                                                                    "category_breakdown", "ranking"):
            key = (s.run.shape, s.unit, tuple(_dims(s)), s.run.ir.time_grain)
            buckets.setdefault(key, []).append(s)
    merged = [g for g in buckets.values() if len(g) > 1]
    used = {id(s) for g in merged for s in g}
    return merged, [s for s in shaped if id(s) not in used]


def _grand_total_card(sr) -> VisualSpec | None:
    meta = sr.run.rows_meta
    if sr.run.shape not in _BREAKDOWN or not meta or not meta.grand_total:
        return None
    complete = (len(sr.rows) > 1 and not _compare(sr) and not sr.run.ir.having         # LEV-29
                and meta.grand_total.get(_measure(sr)) is not None)
    return _kpi(sr, _priority(sr), suffix=_TOTAL_SUFFIX) if meta.truncated or complete else None


def is_total_card(spec: VisualSpec) -> bool:
    """The KPI card of the total of a list: its value is the total of the run, not a row."""
    return spec.kind == "kpi_card" and not spec.series and spec.title.endswith(f": {_TOTAL_SUFFIX}")


# ---------- assembly ----------
def _items_for(sr, limits, with_derived) -> tuple[list[_Item], list[_Item]]:
    """(kpi items, chart items) of one run."""
    if sr.run.shape == "scalar":
        return [_Item(c, [sr]) for c in _scalar_cards(sr, with_derived)], []
    charts = _charts_of(sr, limits)
    if not charts and sr.run.shape == "time_series" and _compare(sr) and len(sr.rows) > 1:
        return [], []                   # a card would show the first bucket only
    if not charts:
        return [_Item(c, [sr]) for c in _scalar_cards(sr, _compare(sr) is not None)], []
    return [], [_Item(c, [sr]) for c in charts]


def _order(items: list[_Item]) -> list[_Item]:
    return sorted(items, key=lambda i: i.spec.priority)


def _split(items: list[_Item], cap: int):
    return items[:cap], items[cap:]


def build_card_visuals(shaped: "list[ShapedRun]", *, dispatch: "Dispatch | None" = None,
                       limits=LIMITS) -> CardVisuals:
    """Turn the shaped runs of one card into KPI cards, charts, tables and overflow tables."""
    case = dispatch.case if dispatch else None
    out = CardVisuals()
    runs = [s for s in shaped if has_visual(s)]
    seen: set = set()
    kpis: list[_Item] = []
    charts: list[_Item] = []
    rest = runs
    if case == 2:
        groups, rest = _case2_groups(runs)
        charts += [_Item(_merge_case2(g), g) for g in groups]
    cross_derived = case in (1, 3) and _all_sides_ok(shaped)
    for sr in rest:
        key = dedupe_key(sr)
        if key in seen:
            continue
        seen.add(key)
        keys = len(_dims(sr)) + (sr.run.ir.time_grain is not None)
        if sr.run.shape in _TABLE_SHAPES or (sr.run.shape == "ranking" and keys > 1) \
                or (sr.run.shape == "time_series" and _has(sr, Masked)):
            # a bar has one name; a line would join people with the same masked text
            out.tables.append(_table(sr))
            continue
        if sr.run.shape in _BREAKDOWN and (_compare(sr) or _sides_of(sr)) or \
                sr.run.shape == "time_series" and _compare(sr) or sr.run.shape != "scalar" and _has(sr, Hidden):
            out.tables.append(_table(sr))       # both values and every change: a chart holds only a part of them, and no hidden number
        k, c = _items_for(sr, limits, bool(_compare(sr)) or cross_derived)
        kpis += k
        charts += c
        # LEV-29: a complete list shows its total also alone on a card; a cut one as before (case 3)
        if (g := _grand_total_card(sr)) is not None and (case == 3 or not sr.run.rows_meta.truncated):
            kpis.append(_Item(g, [sr]))
    keep_c, over_c = _split(_order(charts), limits.max_charts_per_card)
    keep_k, over_k = _split(_order(kpis), limits.max_kpi_cards_per_card)
    out.charts = [i.spec for i in keep_c]
    out.kpi_cards = [i.spec for i in keep_k]
    shown = {t.run_id for t in out.tables}
    overflow: dict[str, TableSpec] = {}       # one table per run_id (a scalar compare has many cards)
    for i in [*over_c, *over_k]:
        for s in i.srs:
            if s.run.run_id not in overflow and s.run.run_id not in shown:
                overflow[s.run.run_id] = _table(s)
    out.overflow_tables = list(overflow.values())
    return out
