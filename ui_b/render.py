"""Pure display logic of the test client (no streamlit import): formats a visual's `data` with the tenant's
LocaleConfig (Babel + compact_scales via phase_b.flow.fmt). Chart frames keep the raw values for the axes; tables
and KPI text are formatted text. Without a locale the values are shown as plain str (no Babel guess)."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from phase_b.contracts.run import TableSpec, VisualData, VisualSpec
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow import fmt
from phase_b.flow.b10_shape import TIME_KEY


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
    rows = [[value_text(v, locale) for v in r] for r in data.rows]
    return pd.DataFrame(rows, columns=data.columns), _caption(data)


@dataclass
class ChartPlan:
    kind: str
    frame: pd.DataFrame      # raw values (None stays missing)
    x: str | None
    y: list[str]
    caption: str | None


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
    y = [c for c in d.columns if c != x]
    if not y:                                                       # no value column left: nothing to draw
        return None
    return ChartPlan(spec.kind, frame, x, y, _caption(d))


def kpi_text(spec: VisualSpec, locale: LocaleConfig | None) -> tuple[str, str] | None:
    d = spec.data
    if d is None or not d.rows or not d.rows[0]:
        return None
    return spec.title, value_text(d.rows[0][0], locale, compact=True)
