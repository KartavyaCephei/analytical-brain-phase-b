"""Deterministic visual rules (spec 10, 8.5, 12.2; plan Step 4d, owner answers Q3, Q7, Q9, Q14).

Shaped runs in, VisualSpec / TableSpec out. Pure code: no database, no LLM, no calculation.
Totals, shares and derived values are never computed here; they come from the shaped runs.
The subtitle is copied from ShapedRun; only the title (measure label + unit) is built here.
New chart kinds (spec block EF 6.4): only when the caller says which measures can be added (`additive`); the other
correct kinds of a chart are its `alternatives`, made of the same rows.
Single-run derived and baseline column names are shared with B10. Calc supplies values and
labels, not row column names; crossview supplies its own card-level operator keys.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from phase_b.config import LIMITS
from phase_b.engine.hidden import Hidden, Masked
from phase_b.contracts.run import TableSpec, VisualSpec
from phase_b.flow.b10_shape import TIME_KEY, baseline_col, derived_key, period_text, split_derived_key
from phase_b.flow.naming import split_side, unique_names

if TYPE_CHECKING:  # ShapedRun is owned by flow/steps.py
    from phase_b.flow.steps import ShapedRun
    from phase_b.flow.b7_validate import Dispatch

P_ASKED, P_TREND, P_DRIVER, P_SHARE = 1, 2, 3, 4
_NO_VISUAL = ("empty", "diagnostic")
_BREAKDOWN = ("ranking", "category_breakdown", "share_of_total")
_TABLE_SHAPES = ("multi_dim_matrix", "value_list")
_DIVERGING_OPS = ("diff", "pct_diff")
NEW_KINDS = ("treemap", "heatmap", "scatter", "stacked_bar")
_NOTES = {                  # CHT-8: made by code; no value, no name of a member
    "line": "Each point is one period.",
    "bar_h": "The length of each bar is its value.",
    "bar_grouped": "Each group holds one bar for each series.",
    "bar_diverging": "Each bar shows the change; its side shows the direction.",
    "donut": "Each slice is a part of the total.",
    "stacked_bar": "Each column is one period; its parts add up to the period total.",
    "treemap": "The area of each box is its part of the total.",
    "heatmap": "A stronger colour is a higher value; an empty cell has no value.",
    "scatter": "Each point is one group, placed by its two values.",
}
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
    """The measures of a run; each one gets its own cards and charts."""
    return list(sr.run.ir.measures)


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


def unit_of(sr, measure: str) -> str | None:
    """The one unit of a measure in this run; None when it has none or its rows do not share one."""
    column = next((c for c in sr.columns if c.key == measure), None)
    if column is not None:
        return column.unit
    return sr.unit if measure == _measure(sr) else None


def splits_of(sr) -> list[str]:
    """The row keys that split a result: the time bucket first, then the dimensions."""
    dims = _dims(sr)
    return [TIME_KEY, *dims] if sr.run.ir.time_grain is not None and TIME_KEY not in dims else dims


def _title(sr, measure: str | None = None) -> str:
    """Name and unit. With several measures: of `measure`, else the names of all of them."""
    if len(_measures(sr)) > 1:
        if measure is None:
            return " / ".join(sr.measure_labels.get(m, m) for m in _measures(sr))
        return _named(sr, measure)
    return f"{sr.measure_label} ({sr.unit})" if sr.unit else sr.measure_label


def _named(sr, measure: str) -> str:
    name, unit = sr.measure_labels.get(measure, measure), unit_of(sr, measure)
    return f"{name} ({unit})" if unit else name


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


def _is_number(value) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _negative(sr, m: str) -> bool:
    return any(_is_number(v := r.get(m)) and v < 0 for r in sr.rows)


def _share_kind(sr, limits, m: str, additive) -> str:
    ok = len(sr.rows) <= limits.max_share_slices and not _negative(sr, m) and (additive is None or m in additive)
    return "donut" if ok else "bar_h"


def _breakdown_kind(sr, limits, m: str, additive) -> tuple[str, list[str]]:
    if sr.run.shape == "share_of_total":
        return _share_kind(sr, limits, m, additive), []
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


# ---------- the other correct kinds (CHT-1 to CHT-7) ----------
def _plain(sr) -> bool:
    """One result on its own: no comparison and no sides."""
    return not _compare(sr) and not _sides_of(sr) and sr.run.purpose != "cross_view_side"


def _incomplete(sr) -> bool:
    """A hidden number or a masked name: a new chart would let the reader work out the missing part."""
    return _has(sr, (Hidden, Masked))


def _whole(sr, limits) -> bool:
    """The rows are the complete result: not cut, and no group left out by a limit, a rank or a group filter. A rank
    with a remainder row keeps the whole."""
    ir, meta = sr.run.ir, sr.run.rows_meta
    return not (meta and meta.truncated) and len(sr.rows) <= limits.gateway_row_limit \
        and (ir.limit is None or len(sr.rows) < ir.limit) and not ir.having \
        and (ir.rank is None or bool(ir.share and ir.share.remainder_row))


def _part_of_whole(sr, limits, m: str, additive) -> bool:
    return m in additive and not _negative(sr, m) and _whole(sr, limits)


def _one_split_kinds(sr, limits, additive, chosen: str) -> list[str]:
    if not _plain(sr) or sr.run.shape not in _BREAKDOWN or len(splits_of(sr)) != 1:
        return []
    measures, m = sr.run.ir.measures, _measure(sr)
    kinds = []
    if sr.run.shape == "share_of_total" or len(measures) == 1:
        if not _incomplete(sr) and _part_of_whole(sr, limits, m, additive):
            kinds.append("treemap")
        if chosen == "donut":
            kinds.append("bar_h")
    elif len(measures) == 2 and not _incomplete(sr) \
            and sum(all(_is_number(r.get(x)) for x in measures) for r in sr.rows) >= limits.scatter_min_points:
        kinds.append("scatter")
    return kinds


def _two_split_kinds(sr, limits, additive, m: str) -> list[str]:
    """Kinds of a result with two splits, the preferred one first."""
    splits = splits_of(sr)
    if not _plain(sr) or sr.run.shape not in ("multi_dim_matrix", "time_series") or len(splits) != 2 \
            or len(sr.rows) < 2 or _incomplete(sr) or not _whole(sr, limits):
        return []
    kinds = []
    if splits[0] == TIME_KEY and _part_of_whole(sr, limits, m, additive):
        kinds.append("stacked_bar")
    pairs = [(r.get(splits[0]), r.get(splits[1])) for r in sr.rows]
    first, second = ({p[i] for p in pairs} for i in (0, 1))
    if len(set(pairs)) == len(pairs) and len(first) <= limits.heatmap_max_columns \
            and len(second) <= limits.heatmap_max_rows:
        kinds.append("heatmap")
    return kinds


def by_category(sr) -> bool:
    """One result over time with several categories: a line has no place for the category."""
    splits = splits_of(sr)
    return sr.run.shape == "time_series" and _plain(sr) and len(splits) == 2 and len({r.get(splits[1]) for r in sr.rows}) > 1


def _category_lines(sr, limits, m: str) -> list[VisualSpec]:
    """One line for each category of a trend (step_visuals makes one named series of each). None when the rows are not
    the complete result, a value is hidden, or the categories are too many: then the table holds them."""
    pairs = [tuple(r.get(k) for k in splits_of(sr)) for r in sr.rows]
    if _incomplete(sr) or not _whole(sr, limits) or len(set(pairs)) != len(pairs) \
            or len({p[1] for p in pairs}) > limits.heatmap_max_rows:
        return []
    return [_split_spec("line", sr, _priority(sr), m)]


def _split_spec(kind, sr, pr, m: str) -> VisualSpec:
    """A chart of two splits: `dimension` is the second one; the first is the time bucket or the other dimension."""
    second = splits_of(sr)[1]
    meta = sr.run.rows_meta
    return _spec(kind, sr, pr, dimension=second, series=[m], measure=m,
                 dimension_label=next((c.name for c in sr.columns if c.key == second), None),
                 partial=meta.partial_period_buckets if meta and sr.run.ir.time_grain else ())


def _other(kind, sr, chart: VisualSpec) -> VisualSpec:
    if kind in ("heatmap", "stacked_bar"):
        return _split_spec(kind, sr, chart.priority, chart.measure)
    if kind == "scatter":
        measures = list(sr.run.ir.measures)
        return chart.model_copy(update={"kind": kind, "series": measures,
                                        "title": " / ".join(_named(sr, x) for x in measures)})
    return chart.model_copy(update={"kind": kind})


def _with_alternatives(charts: list[VisualSpec], sr, limits, additive) -> list[VisualSpec]:
    """The first chart (of the first measure) gets the other kinds of the run."""
    first = charts[0]
    kinds = _one_split_kinds(sr, limits, additive, first.kind)
    return [first.model_copy(update={"alternatives": [_other(k, sr, first) for k in kinds]}), *charts[1:]]


def _noted(chart: VisualSpec) -> VisualSpec:
    return chart.model_copy(update={"note": _NOTES[chart.kind],
                                    "alternatives": [_noted(a) for a in chart.alternatives]})


def _charts_of(sr, limits, additive) -> list[VisualSpec]:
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
                for m in _measures(sr) for kind, series in [_breakdown_kind(sr, limits, m, additive)]]
    return []


def _kpi(sr, pr, *, series=(), suffix="", subtitle=None, measure=None) -> VisualSpec:
    column = next((c for c in sr.columns if series and c.key == series[0]), None)
    if column is None:
        title = _title(sr, measure or _measure(sr)) + (f": {suffix}" if suffix else "")
    else:                       # the column's own name and unit (a percent change has no currency)
        title = f"{column.name} ({column.unit})" if column.unit else column.name
    return _spec("kpi_card", sr, pr, title=title, series=series, subtitle=subtitle, measure=measure)


def _derived_cards(sr, pr) -> list[VisualSpec]:
    """One card per op and measure; without a comparison only for the values that the run holds."""
    held = {*sr.run.derived_metrics, *(sr.rows[0] if sr.rows else ())}
    out = []
    for op in _ops(sr):
        for m in _measures(sr):
            key = derived_key(op, m)
            if not _compare(sr) and key not in held:
                continue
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


def _grand_total_card(sr) -> list[VisualSpec]:
    """One card for each measure that has a total (LEV-29)."""
    meta = sr.run.rows_meta
    if sr.run.shape not in _BREAKDOWN or not meta or not meta.grand_total:
        return []
    complete = len(sr.rows) > 1 and not _compare(sr) and not sr.run.ir.having
    if not (meta.truncated or complete):
        return []
    return [_kpi(sr, _priority(sr), suffix=_TOTAL_SUFFIX, measure=m)
            for m in _measures(sr) if meta.grand_total.get(m) is not None]


def is_total_card(spec: VisualSpec) -> bool:
    """The KPI card of the total of a list: its value is the total of the run, not a row."""
    return spec.kind == "kpi_card" and not spec.series and spec.title.endswith(f": {_TOTAL_SUFFIX}")


# ---------- assembly ----------
def _items_for(sr, limits, with_derived, additive) -> tuple[list[_Item], list[_Item]]:
    """(kpi items, chart items) of one run."""
    if sr.run.shape == "scalar":
        return [_Item(c, [sr]) for c in _scalar_cards(sr, with_derived)], []
    charts = _charts_of(sr, limits, additive)
    if charts and additive is not None:
        charts = _with_alternatives(charts, sr, limits, additive)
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
                       limits=LIMITS, additive: set[str] | None = None) -> CardVisuals:
    """Turn the shaped runs of one card into KPI cards, charts, tables and overflow tables.
    `additive`: the measure ids that can be added (CHT-6). None: the caller has no model, so no new kind."""
    case = dispatch.case if dispatch else None
    out = CardVisuals()
    runs = [s for s in shaped if has_visual(s)]
    seen: set = set()
    kpis: list[_Item] = []
    charts: list[_Item] = []
    rest = runs
    beside: list[TableSpec] = []                # tables of charts that are shown, kept with the overflow tables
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
                or (sr.run.shape == "time_series" and _has(sr, Masked)) \
                or by_category(sr):
            # a bar has one name; a line would join people with the same masked text
            lines = [c for m in _measures(sr) for c in _category_lines(sr, limits, m)] if by_category(sr) else []
            if additive is None and lines:
                charts += [_Item(c, [sr]) for c in lines]
                beside.append(_table(sr))       # the lines hold one value column per category: the table names it
                continue
            out.tables.append(_table(sr))
            if additive is not None and sr.run.shape in ("multi_dim_matrix", "time_series"):
                for m in _measures(sr):
                    if kinds := _two_split_kinds(sr, limits, additive, m):
                        chosen = _split_spec(kinds[0], sr, _priority(sr), m)
                        others = [_other(k, sr, chosen) for k in kinds[1:]]
                        charts.append(_Item(chosen.model_copy(update={"alternatives": others}), [sr]))
                    else:
                        charts += [_Item(c, [sr]) for c in lines if c.measure == m]
            continue
        if sr.run.shape in _BREAKDOWN and (_compare(sr) or _sides_of(sr)) or \
                sr.run.shape == "time_series" and _compare(sr) or sr.run.shape != "scalar" and _has(sr, Hidden):
            out.tables.append(_table(sr))       # both values and every change: a chart holds only a part of them, and no hidden number
        k, c = _items_for(sr, limits, bool(_compare(sr)) or cross_derived, additive)
        kpis += k
        charts += c
        # LEV-29: a complete list shows its totals also alone on cards; a cut one as before (case 3)
        if (totals := _grand_total_card(sr)) and (case == 3 or not sr.run.rows_meta.truncated):
            kpis += [_Item(g, [sr]) for g in totals]
    keep_c, over_c = _split(_order(charts), limits.max_charts_per_card)
    keep_k, over_k = _split(_order(kpis), limits.max_kpi_cards_per_card)
    out.charts = [i.spec if additive is None else _noted(i.spec) for i in keep_c]
    out.kpi_cards = [i.spec for i in keep_k]
    shown = {t.run_id for t in out.tables}
    overflow = {t.run_id: t for t in beside}  # one table per run_id (a scalar compare has many cards)
    for i in [*over_c, *over_k]:
        for s in i.srs:
            if s.run.run_id not in overflow and s.run.run_id not in shown:
                overflow[s.run.run_id] = _table(s)
    out.overflow_tables = list(overflow.values())
    return out
