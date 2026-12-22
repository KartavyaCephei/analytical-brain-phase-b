"""CEPHEI extension contracts (spec 4.3, rev 3)."""
from __future__ import annotations

from typing import Literal

from pydantic import StrictInt, field_validator, model_validator


from phase_b.contracts.base import Contract, check_timezone
from phase_b.contracts.ident import Ident
from phase_b.contracts.ir import Filter, TimeRange


class LocaleConfig(Contract):
    babel_locale: str = "en_US"
    decimal_places: int = 2
    null_display_label: str = "(no value)"
    remainder_label: str = "Others"
    currency_symbol: str | None = None
    currency_placement: Literal["prefix", "suffix"] = "prefix"
    negative_format: Literal["minus", "parentheses"] = "minus"
    compact_scales: list[tuple[float, str]] = [(1e3, "K"), (1e6, "M"), (1e9, "B")]


class CalendarConfig(Contract):
    type: Literal["gregorian", "fiscal_month", "4-4-5", "4-5-4", "5-4-4"] = "gregorian"
    fiscal_year_start_month: int = 1
    fiscal_year_label: Literal["end_year", "start_year"] = "end_year"
    week_start: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] = "mon"
    timezone: str = "UTC"

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        return check_timezone(v)

    @field_validator("fiscal_year_start_month")
    @classmethod
    def _month(cls, v):
        if not 1 <= v <= 12:
            raise ValueError("fiscal_year_start_month must be 1..12")
        return v


class WarehousePolicy(Contract):
    load_windows: list[str] = []
    max_bytes_scanned: int | None = None
    loader_query_budget: int = 200
    loader_sampling: bool = False
    statement_timeout_seconds: int = 10
    min_join_overlap: float = 0.90          # share of many-side keys found on the one side

    @field_validator("min_join_overlap")
    @classmethod
    def _overlap(cls, v):
        if not 0 < v <= 1:
            raise ValueError("min_join_overlap must be > 0 and <= 1")
        return v


class RowGrant(Contract):
    role: str
    dataset: Ident
    column: str
    op: Literal["eq", "in", "neq", "not_in", "gte", "lte", "between"]
    value_source: Literal["literal", "user_attribute", "entitlement_table"]
    values: list[str] = []
    attribute: str | None = None
    entitlement: Ident | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.value_source == "literal" and not self.values:
            raise ValueError("a literal grant needs values")
        if self.op == "between" and len(self.values) != 2:
            raise ValueError("between needs exactly 2 values")
        if self.value_source == "user_attribute" and not self.attribute:
            raise ValueError("user_attribute needs an attribute")
        if self.entitlement is not None and self.value_source != "entitlement_table":
            raise ValueError("entitlement is only for value_source entitlement_table")
        return self


class Role(Contract):
    name: str
    access_scope: Literal["grants", "all_rows"] = "grants"
    allowed_views: list[str] | None = None
    can_view_sql: bool = False
    deny_rules: list[RowGrant] = []
    column_blocks: list[str] = []
    column_masks: list[str] = []


class TenantExt(Contract):
    locale: LocaleConfig
    calendar: CalendarConfig
    warehouse_policy: WarehousePolicy
    min_group_size: int = 1
    default_view: str | None = None
    stale_after_hours: int = 48
    # ASK-4: a word that fits several measures takes the approved default, or the user is always asked
    ambiguity_mode: Literal["use_default", "always_ask"] = "use_default"
    roles: list[Role]
    row_grants: list[RowGrant]


class DatasetExt(Contract):
    ident: Ident
    grain_keys: list[str] = []         # required (non-empty) when the dataset carries a measure
    freshness_source: Literal["metadata", "column_max", "none"] = "none"
    freshness_column: str | None = None
    stale_after_hours: int | None = None
    row_policy_governed: bool = False
    # Surplus rows (rows - distinct grain keys) that the owner accepted: rows beyond the first
    # per grain key. Needs grain_keys (the loader refuses otherwise).
    accepted_repeated_grain_rows: StrictInt | None = None

    @field_validator("accepted_repeated_grain_rows")
    @classmethod
    def _copies(cls, v):
        if v is not None and v < 1:
            raise ValueError("accepted_repeated_grain_rows must be >= 1")
        return v


class FieldExt(Contract):
    row_filterable: bool = False


class MeasureExt(Contract):
    additivity: Literal["additive", "semi_additive", "non_additive"]
    semi_additive_rule: Literal["last", "first", "avg", "latest_snapshot"] | None = None
    null_policy: Literal["include", "exclude"] | None = None
    unit: str | None = None
    unit_column: str | None = None
    currency_column: str | None = None
    ratio: tuple[str, str] | None = None
    change_unit: Literal["pct", "pp", "bps"] = "pct"
    negative_baseline_mode: Literal["suppress", "abs_denominator"] = "suppress"
    higher_is_better: bool | None = None
    format: str | None = None
    drivers: list[str] = []
    benchmarks: list[str] = []

    @model_validator(mode="after")
    def _check(self):
        if self.additivity == "semi_additive" and self.semi_additive_rule is None:
            raise ValueError("semi_additive needs semi_additive_rule")
        return self


class DimensionExt(Contract):
    pii: Literal["allow", "mask", "hide"] = "allow"
    lookup_mode: Literal["indexed", "live"] = "indexed"
    cardinality_cap: int = 50000
    dirty_value_map: dict[str, list[str]] = {}
    shared_dimension_id: str | None = None
    allow_short_codes: bool = False
    display_format: Literal["auto", "raw_id"] = "auto"
    is_primary_role: bool = False

    @field_validator("cardinality_cap")
    @classmethod
    def _cap(cls, v):
        if v <= 0:
            raise ValueError("cardinality_cap must be > 0")
        return v


class TimeDimExt(Contract):
    grain: Literal["day", "week", "month", "quarter", "year"] = "day"


class DefaultFilter(Contract):
    filter: Filter
    overridable: bool


class ViewExt(Contract):
    default_time_dim: str
    alternate_time_dims: list[str] = []
    default_filters: list[DefaultFilter] = []
    default_time_range: TimeRange | None = None
    default_kpis: list[str] = []
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        return check_timezone(v)


class ViewSpec(Contract):
    """One view = one business line. Ossie has no views, so it lives in the model-level CEPHEI
    extension. Member ids are "<dataset>.<name>" for fields and metrics."""
    name: str
    datasets: list[str]
    measures: list[str]
    dimensions: list[str]
    time_dimensions: list[str]
    ext: ViewExt


for _m in (DefaultFilter, ViewExt):
    _m.model_rebuild()
