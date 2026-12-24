"""Step 4d, CardVisualsStep adapter (spec 10). Thin, sync, code only: no LLM, no warehouse, no I/O.
It hands the card's shaped runs (in run order) to visuals.build_card_visuals and returns a copy of
the card with kpi_cards, charts, tables and overflow_tables filled.

Values channel (spec 16 amendment 12): each VisualSpec and TableSpec gets `data` from the card's shaped rows:
the column ids and the raw values (numbers as numbers, dates as ISO text, NULL as null). Columns of members the
user may not see are dropped; rows are capped by gateway_row_limit (a cut sets `truncated`). Without a context no
values are given (fail closed). Rows are never logged; turn.py removes `data` before S4.

New chart kinds (spec block EF 6.4): the model of the context says which measures can be added. A run whose guarded
measure has no single currency or unit gets no new kind, and neither does a chart that lost one of its columns."""
from __future__ import annotations

import dataclasses
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable, Mapping

from phase_b.config import LIMITS
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import TableSpec, VisualData, VisualSpec
from phase_b.flow.b10_shape import TIME_KEY, baseline_col
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b7_validate import Dispatch
from phase_b.flow.steps import ShapedRun
from phase_b.flow.visuals import (NEW_KINDS, build_card_visuals, by_category, format_label, is_total_card, splits_of,
                                   unit_of)
from phase_b.engine.bucket_position import bucket_calendar, label_of
from phase_b.engine.hidden import Hidden, shown
from phase_b.index import policy


def _dispatch_of(runs: list[ShapedRun]) -> Dispatch | None:
    """The card does not carry the cross-view dispatch. turn.py builds ONE combined run for a cross-view
    card; cases 1 and 3 give a one-row scalar with engine derived_metrics, case 2 gives rows and no
    merge is possible with one run. So a lone scalar run with derived_metrics is treated as case 1
    (value card plus one card per derived op); anything else gets no dispatch."""
    if len(runs) == 1 and runs[0].run.shape == "scalar" and runs[0].run.derived_metrics:
        return Dispatch(case=1)
    return None


# ---------------------------------------------------------------- what the model says about the measures
def _model_facts(ctx: LoadedContext | None, runs: list[ShapedRun]) -> tuple[set[str] | None, set[str]]:
    """(ids of the measures that can be added, run ids without one currency or unit); (None, ...) without a model."""
    if ctx is None or not isinstance(ctx.manifest, (Mapping, policy.ModelInfo)):
        return None, set()
    info = policy.get_model(ctx.manifest)
    additive, mixed = set(), set()
    for sr in runs:
        for m in (sr.run.ir.measures if sr.run.ir else ()):
            if (ext := info.metric_ext(m)) is None:
                continue
            if ext.additivity == "additive":
                additive.add(m)
            if (ext.currency_column or ext.unit_column) and unit_of(sr, m) is None:
                mixed.add(sr.run.run_id)
    return additive, mixed


def _without_new_kinds(charts: list[VisualSpec], run_ids: set[str]) -> list[VisualSpec]:
    out = []
    for c in charts:
        if not run_ids.intersection(c.run_ids):
            out.append(c)
        elif c.kind not in NEW_KINDS and not (c.kind == "line" and c.dimension):   # nor lines by category
            out.append(c.model_copy(update={"alternatives": [a for a in c.alternatives if a.kind not in NEW_KINDS]}))
    return out


# ---------------------------------------------------------------- values channel
def visible_members(ctx: LoadedContext, members: Iterable[str]) -> set[str]:
    """The members of `members` the user may see (the policy seam; tests replace it)."""
    allowed = policy.allowed_members(ctx.manifest, ctx.user)
    return {m for m in members if m in allowed}


def _member_of(column: str) -> str | None:
    """The member id behind a column: `view.member`, `view.member__baseline`, `op:view.member`; None for a
    column that is no member (the time bucket)."""
    base = column.split(":", 1)[-1].split("__", 1)[0]
    return base if "." in base else None


def _raw(value: Any):
    """A raw JSON value: numbers stay numbers (Decimal -> int or float), dates become ISO text, NULL stays null."""
    if isinstance(value, Hidden):
        return str(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        if value == value.to_integral_value() and value.as_tuple().exponent >= 0:
            return int(value)
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _point(value: Any):
    """A value of a chart: a hidden number is no point (PRV-16)."""
    return None if isinstance(value, Hidden) else _raw(value)


def _derived(run) -> dict:
    return {k: shown(v, run.derived_labels.get(k)) for k, v in run.derived_metrics.items()}


class _Values:
    """Builds `data` for the specs of one card."""

    def __init__(self, ctx: LoadedContext, shaped: Mapping[str, ShapedRun], limit: int):
        self.shaped, self.limit = shaped, limit
        self.ctx = ctx
        members = {m for sr in shaped.values() for r in sr.rows for c in r if (m := _member_of(c))}
        members |= {m for sr in shaped.values() for c in sr.run.derived_metrics if (m := _member_of(c))}
        self.visible = visible_members(ctx, members)

    def _keep(self, columns: list[str]) -> list[str]:
        return [c for c in columns if (m := _member_of(c)) is None or m in self.visible]

    def _runs(self, run_ids: list[str]) -> list[ShapedRun]:
        return [self.shaped[r] for r in run_ids if r in self.shaped]

    def _column_labels(self, columns: list[str], runs: list[ShapedRun]) -> dict[str, str]:
        """Map column ids to display labels. Hidden members never get a label."""
        labels: dict[str, str] = {}
        for sr in runs:
            if sr.columns:
                labels.update({c.key: c.name for c in sr.columns if c.key in columns
                               and ((m := _member_of(c.key)) is None or m in self.visible)})
                continue
            ir = sr.run.ir
            if ir is None:
                continue
            for d in ir.dimensions:
                if d in columns and d in self.visible:
                    labels[d] = sr.dimension_label
            for m in ir.measures:
                if m in columns and m in self.visible:
                    labels[m] = sr.measure_label
        return labels

    def _value_labels(self, pairs: list[tuple[ShapedRun, dict]], columns: list[str]) -> dict[str, dict[str, str]]:
        """The fiscal name of each quarter or year in `columns`; {} for every other table."""
        labels: dict[str, dict[str, str]] = {}
        pairs = [(sr, row) for sr, row in pairs if sr.run.ir is not None and sr.run.ir.time_grain in ("quarter", "year")]
        cal = policy.get_model(self.ctx.manifest).tenant.calendar if pairs else None
        for sr, row in pairs:
            ir = sr.run.ir
            if bucket_calendar(ir, cal).type != "fiscal_month":
                continue
            for col in columns:
                grain = ir.time_grain if col in (TIME_KEY, baseline_col(TIME_KEY)) else col.rsplit(".", 1)[-1].removeprefix("fiscal_") \
                    if col.endswith((".fiscal_quarter", ".fiscal_year")) else None
                if grain not in ("quarter", "year") or row.get(col) is None:
                    continue
                raw = _raw(row[col])
                start = date.fromisoformat(raw[:10])
                labels.setdefault(col, {})[raw] = label_of(start, grain, ir, cal)
        return labels

    def _table(self, runs: list[ShapedRun], columns: list[str], cell=_raw) -> VisualData:
        cols = self._keep(columns)
        pairs = [(sr, {**_derived(sr.run), **r}) for sr in runs for r in sr.rows]
        cut = len(pairs) > self.limit
        truncated = cut or any(sr.run.rows_meta is not None and sr.run.rows_meta.truncated for sr in runs)
        return VisualData(columns=cols,
                          rows=[[cell(r.get(c)) for c in cols] for _, r in pairs[:self.limit]],
                          truncated=truncated,
                          column_labels=self._column_labels(cols, runs),
                          value_labels=self._value_labels(pairs[:self.limit], cols) or None)

    def kpi(self, spec: VisualSpec) -> VisualData:
        col = spec.series[0] if spec.series else spec.measure
        cols = self._keep([col])
        value = None
        for sr in self._runs(spec.run_ids):
            if is_total_card(spec) and sr.run.rows_meta is not None and sr.run.shape != "scalar":     # LEV-29: the total of the engine, never a row
                value = (sr.run.rows_meta.grand_total or {}).get(col)
                break
            if sr.rows and col in sr.rows[0]:
                value = sr.rows[0][col]
                break
            if col in sr.run.derived_metrics:
                value = _derived(sr.run)[col]
                break
        return VisualData(columns=cols,
                          rows=[[_raw(value)]] if cols else [],
                          column_labels=self._column_labels(cols, self._runs(spec.run_ids)))

    def chart(self, spec: VisualSpec) -> VisualData:
        runs = self._runs(spec.run_ids)
        present = {c for sr in runs for r in sr.rows for c in r}
        key = spec.dimension if spec.dimension else (TIME_KEY if TIME_KEY in present else None)
        cols = ([key] if key else []) + [c for c in (spec.series or [spec.measure]) if c in present]
        before = baseline_col(TIME_KEY)
        if key != TIME_KEY or not any(sr.run.ir is not None and sr.run.ir.compare for sr in runs):
            return self._table(runs, cols, _point)
        if before in present:                       # a trend of two periods: both dates of each pair (CMP-9)
            cols.insert(1, before)
        # a line is in time order, also when the table has another order; the longer period has the last dates
        def place(r):
            return r.get(key) is None, r.get(key) or r.get(before) or ""
        return self._table([dataclasses.replace(sr, rows=sorted(sr.rows, key=place)) for sr in runs], cols, _point)

    def _two_splits(self, spec: VisualSpec) -> VisualData:
        """Long form: first split, second split, value. A missing cell has no row. Time is in order."""
        sr = self._runs(spec.run_ids)[0]
        splits = splits_of(sr)
        if splits[0] == TIME_KEY:
            sr = dataclasses.replace(sr, rows=sorted(sr.rows, key=lambda r: (r.get(TIME_KEY) is None,
                                                                             r.get(TIME_KEY) or "")))
        return self._table([sr], [*splits, spec.measure], _point)

    def _lines(self, chart: VisualSpec) -> VisualSpec | None:
        """Lines by category: one column, and so one series, for each category, under the category's name. A period
        without a value for a category is empty, not 0."""
        long = self._two_splits(chart)
        if len(long.columns) != 3:
            return None
        sr = self._runs(chart.run_ids)[0]
        labels = long.value_labels or {}
        cells = {(t, c): v for t, c, v in long.rows}
        categories = list(dict.fromkeys(c for _, c, _ in long.rows))
        series = [f"{chart.measure}__{i}" for i in range(len(categories))]
        names = {s: labels.get(chart.dimension, {}).get(c)
                 or format_label(c, sr.display_formats.get(chart.dimension)) or "Unknown"
                 for s, c in zip(series, categories)}
        data = VisualData(columns=[TIME_KEY, *series],
                          rows=[[t, *(cells.get((t, c)) for c in categories)]
                                for t in dict.fromkeys(t for t, _, _ in long.rows)],
                          truncated=long.truncated, column_labels=names,
                          value_labels={k: v for k, v in labels.items() if k == TIME_KEY} or None)
        return chart.model_copy(update={"series": series, "data": data})

    def with_values(self, chart: VisualSpec) -> VisualSpec | None:
        """The chart and its alternatives with their values. A new kind that lost a column is not offered (None)."""
        if chart.kind == "line" and chart.dimension and all(by_category(sr) for sr in self._runs(chart.run_ids)):
            return self._lines(chart)
        data = self._two_splits(chart) if chart.kind in ("heatmap", "stacked_bar") else self.chart(chart)
        if not set(chart.series or [chart.measure]).intersection(data.columns):
            return None                             # no value the user may see: no chart of the names alone
        needed = 2 if chart.kind == "treemap" else 3
        if chart.kind in NEW_KINDS and len(data.columns) != needed:
            return None
        others = [a for alt in chart.alternatives if (a := self.with_values(alt)) is not None]
        return chart.model_copy(update={"data": data, "alternatives": others})

    def table(self, spec: TableSpec) -> TableSpec:
        data = self._table(self._runs([spec.run_id]), list(spec.columns))
        return spec.model_copy(update={"data": data, "truncated": spec.truncated or data.truncated})


class DefaultCardVisualsStep:
    """Implements CardVisualsStep."""

    def __init__(self, *, limits=LIMITS):
        self._limits = limits

    def build(self, ctx: LoadedContext, card: AnswerCard, shaped: Mapping[str, ShapedRun]) -> AnswerCard:
        runs = list(shaped.values())
        additive, mixed = _model_facts(ctx, runs)
        vis = build_card_visuals(runs, dispatch=_dispatch_of(runs), limits=self._limits, additive=additive)
        vis.charts = _without_new_kinds(vis.charts, mixed)
        update = {"kpi_cards": vis.kpi_cards, "charts": vis.charts, "tables": vis.tables,
                  "overflow_tables": vis.overflow_tables}
        if ctx is not None:
            v = _Values(ctx, shaped, self._limits.gateway_row_limit)
            update = {"kpi_cards": [k.model_copy(update={"data": v.kpi(k)}) for k in vis.kpi_cards],
                      "charts": [out for c in vis.charts if (out := v.with_values(c)) is not None],
                      "tables": [v.table(t) for t in vis.tables],
                      "overflow_tables": [v.table(t) for t in vis.overflow_tables]}
        return card.model_copy(update=update)
