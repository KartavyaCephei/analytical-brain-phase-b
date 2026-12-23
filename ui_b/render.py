"""Pure display logic of the test client (no streamlit import): formats a visual's `data` with the tenant's
LocaleConfig (Babel + compact_scales via phase_b.flow.fmt). Chart frames keep the raw values for the axes; tables
and KPI text are formatted text. Without a locale the values are shown as plain str (no Babel guess)."""
from __future__ import annotations

from dataclasses import dataclass

import json
import math

import pandas as pd

from phase_b.contracts.run import TableSpec, VisualData, VisualSpec
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow import fmt
from phase_b.flow.b10_shape import TIME_KEY, baseline_col


def value_text(v, locale: LocaleConfig | None, *, compact: bool = False) -> str:
    if v is None:
        return locale.null_display_label if locale is not None else ""
    if locale is None or isinstance(v, (bool, str)):
        return str(v)
    if isinstance(v, float):
        v = round(v, locale.decimal_places)
    return fmt.compact(v, locale) if compact else fmt.number(v, locale)


def _caption(data: VisualData) -> str | None:
    return f"Only the first {len(data.rows)} rows are shown" if data.truncated else None


def table_frame(data: VisualData | None, locale: LocaleConfig | None) -> tuple[pd.DataFrame, str | None] | None:
    if data is None:
        return None
    value_labels = getattr(data, "value_labels", None) or {}
    rows = [[value_labels.get(c, {}).get(str(v), value_text(v, locale)) for c, v in zip(data.columns, r)]
            for r in data.rows]
    labels = getattr(data, "column_labels", None) or {}          # VisualData.column_labels, when the reply has it
    return pd.DataFrame(rows, columns=[labels.get(c, c) for c in data.columns]), _caption(data)


@dataclass
class ChartPlan:
    kind: str
    frame: pd.DataFrame      # raw values (None stays missing)
    x: str | None
    y: list[str]
    caption: str | None
    title: str = ""                                          # the reply's measure label (never a column id)
    axis_ticks: list[tuple[float, str]] | None = None        # value-axis ticks in the tenant's number style
    tooltip: dict[str, list[str]] | None = None              # per value column: one formatted text per row
    dimension_label: str | None = None                       # VisualSpec.dimension_label, when the reply has it
    column_labels: dict[str, str] | None = None              # VisualData.column_labels, when the reply has it
    category_labels: dict[str, str] | None = None


def chart_plan(spec: VisualSpec, locale: LocaleConfig | None) -> ChartPlan | None:
    d = spec.data
    if d is None or not d.columns:
        return None
    frame = pd.DataFrame(d.rows, columns=d.columns)
    if spec.dimension in d.columns:
        x = spec.dimension
    elif spec.dimension is None and d.columns[0] == TIME_KEY:      # time series: the bucket is the axis
        x = TIME_KEY
    else:
        x = None
    before = baseline_col(TIME_KEY)
    if x == TIME_KEY and before in d.columns:       # two periods: the axis has both dates of each pair
        at = d.columns.index(x), d.columns.index(before)
        frame[x] = [f"{r[at[0]] or '-'} / {r[at[1]] or '-'}" for r in d.rows]
    y = [c for c in d.columns if c not in (x, before)]
    if not y:                                                       # no value column left: nothing to draw
        return None
    tooltip = {c: [value_text(v, locale) for v in frame[c].astype(object).where(frame[c].notna(), None)]
               for c in y}
    return ChartPlan(spec.kind, frame, x, y, _caption(d), title=spec.title,
                     axis_ticks=axis_ticks(frame, y, locale), tooltip=tooltip,
                     dimension_label=getattr(spec, "dimension_label", None),
                     column_labels=getattr(d, "column_labels", None),
                     category_labels=((getattr(d, "value_labels", None) or {}).get(x) if x else None))


def axis_ticks(frame: pd.DataFrame, y: list[str], locale: LocaleConfig | None) -> list[tuple[float, str]] | None:
    """Round tick values from the data range, labelled by fmt.compact (the model's own scales, Babel digits).
    No locale: None (the UI keeps its default axis; no format is guessed)."""
    if locale is None:
        return None
    nums = [float(v) for c in y for v in frame[c] if isinstance(v, (int, float)) and not isinstance(v, bool)
            and not math.isnan(v)]
    if not nums:
        return None
    lo, hi = min(0.0, min(nums)), max(0.0, max(nums))
    span = (hi - lo) or 1.0
    raw = span / 4
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 5, 10) if m * mag >= raw)
    first = math.floor(lo / step) * step
    ticks, v = [], first
    while v < hi + step * 0.999:
        ticks.append(v)
        v += step
    return [(t, "0" if t == 0 else fmt.compact(round(t, 6), locale)) for t in ticks]


def altair_chart(plan: ChartPlan):
    """An Altair chart from a plan: value-axis ticks and tooltips in the tenant's style. No guessed label: the
    category axis shows the reply's dimension_label, or no title when the reply has none; the value axis shows the reply's measure label."""
    import altair as alt
    n = len(plan.frame)
    names = plan.column_labels or {}
    long = pd.DataFrame([{"category": (plan.category_labels or {}).get(str(plan.frame[plan.x].iloc[i]),
                                      plan.frame[plan.x].iloc[i]) if plan.x else i,
                          "series": names.get(c, c),
                          "value": plan.frame[c].iloc[i], "shown": (plan.tooltip or {}).get(c, [None] * n)[i]}
                         for c in plan.y for i in range(n)])
    horizontal = plan.kind == "bar_h"
    axis = alt.Axis(title=plan.title or None)
    if plan.axis_ticks:
        lookup = {format(v, "g"): t for v, t in plan.axis_ticks}
        axis = alt.Axis(title=plan.title or None, values=[v for v, _ in plan.axis_ticks],
                        labelExpr=f"{json.dumps(lookup)}[format(datum.value, 'g')]")
    value = alt.Y("value:Q", axis=axis) if not horizontal else alt.X("value:Q", axis=axis)
    cat_type = "T" if plan.kind == "line" and plan.x and "time" in plan.x.lower() else "N"
    cat = (alt.X if not horizontal else alt.Y)(f"category:{cat_type}", axis=alt.Axis(title=plan.dimension_label),
                                                sort=None)
    tip = [alt.Tooltip("category:N", title=""), alt.Tooltip("series:N", title=""),
           alt.Tooltip("shown:N", title="")]
    mark = alt.Chart(long)
    mark = mark.mark_line(point=True) if plan.kind == "line" else mark.mark_bar()
    enc = {"tooltip": tip}
    if len(plan.y) > 1:
        enc["color"] = alt.Color("series:N", title=None)
    return mark.encode(x=cat if not horizontal else value, y=value if not horizontal else cat, **enc)


def kpi_text(spec: VisualSpec, locale: LocaleConfig | None) -> tuple[str, str] | None:
    d = spec.data
    if d is None or not d.rows or not d.rows[0]:
        return None
    return spec.title, value_text(d.rows[0][0], locale, compact=True)
