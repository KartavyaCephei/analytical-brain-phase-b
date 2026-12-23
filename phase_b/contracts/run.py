"""QueryRun, visual and table specs (spec 8.4, 8.5)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal


from phase_b.contracts.base import Contract
from phase_b.contracts.ir import IRv1

Purpose = Literal["headline_kpi", "trend", "breakdown", "comparison", "share", "grand_total",
                  "scalar_total", "cross_view_side", "diagnostic", "rca_step", "distinct_values"]


class RowsMeta(Contract):
    row_count: int
    truncated: bool
    grand_total: dict[str, float | None] | None
    ties_extend_beyond_n: bool = False
    partial_period_buckets: list[str] = []
    gap_filled_buckets: list[str] = []


class VisualData(Contract):
    """Values channel (spec 16 amendment 12): column ids in order and the raw row values (numbers as numbers,
    labels as text, NULL as null), policy-filtered and capped by gateway_row_limit. Only in the live TurnResponse:
    never stored in S4 or written to traces, logs or audit rows."""
    columns: list[str]
    rows: list[list[str | int | float | bool | None]]
    truncated: bool = False
    column_labels: dict[str, str] | None = None       # column id -> display label; hidden members are omitted
    value_labels: dict[str, dict[str, str]] | None = None  # raw bucket date -> fiscal display label


class VisualSpec(Contract):
    kind: Literal["kpi_card", "line", "bar_h", "bar_grouped", "bar_diverging", "donut",
                  "stacked_bar"]
    run_ids: list[str]
    title: str
    subtitle: str
    measure: str
    dimension: str | None = None
    dimension_label: str | None = None      # display label of the dimension (from the model)
    series: list[str] = []
    partial_buckets: list[str] = []
    priority: int
    data: VisualData | None = None


class TableSpec(Contract):
    run_id: str
    title: str
    columns: list[str]
    truncated: bool
    grand_total: dict[str, float | None] | None
    data: VisualData | None = None


class QueryRun(Contract):
    run_id: str
    sub_question_id: str
    purpose: Purpose
    ir: IRv1 | None
    sql: str | None
    params: list | None
    statements: int
    rows_meta: RowsMeta | None
    shape: Literal["scalar", "time_series", "ranking", "category_breakdown", "share_of_total",
                   "multi_dim_matrix", "value_list", "empty", "diagnostic"] | None
    derived_metrics: dict[str, float | None] = {}
    derived_labels: dict[str, str] = {}
    visual: VisualSpec | None = None
    status: Literal["ok", "empty", "error", "policy_denied", "schema_drift", "not_covered"]
    error_code: str | None = None
    cache_hit: bool = False
    data_as_of: datetime | None = None
    stale_from: datetime | None = None          # HON-55: with data_as_of from a freshness statement
