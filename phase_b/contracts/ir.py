"""IR v1 (spec 8.3)."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from phase_b.contracts.base import Contract

Derived = Literal["diff", "abs_diff", "pct_diff", "ratio"]
TimeUnit = Literal["day", "week", "month", "quarter", "half", "year"]


class TimeRange(Contract):
    kind: Literal["relative", "absolute", "all_time"]
    unit: TimeUnit | None = None
    n: int | None = None
    anchor: Literal["completed", "to_date", "rolling"] | None = None
    offset: int = 0
    start: date | None = None
    end: date | None = None
    calendar: Literal["gregorian", "fiscal"] = "gregorian"
    time_dim: str | None = None

    @model_validator(mode="after")
    def _check_kind(self):
        if self.kind == "relative":
            if self.unit is None or self.n is None or self.anchor is None:
                raise ValueError("relative needs unit, n and anchor")
        elif self.kind == "absolute":
            if self.start is None or self.end is None or not self.start < self.end:
                raise ValueError("absolute needs start < end")
        elif any(v is not None for v in (self.unit, self.n, self.anchor, self.start, self.end)):
            raise ValueError("all_time takes no unit, n, anchor, start or end")
        return self


class Filter(Contract):
    member: str
    op: Literal["eq", "neq", "in", "not_in", "gt", "gte", "lt", "lte", "between",
                "contains", "is_null", "is_not_null"]
    values: list[str | int | float | date] = []
    null_policy: Literal["include", "exclude"] | None = None

    @model_validator(mode="after")
    def _check_values(self):
        if self.op == "between" and len(self.values) != 2:
            raise ValueError("between needs exactly 2 values")
        if self.op in ("is_null", "is_not_null") and self.values:
            raise ValueError(f"{self.op} takes no values")
        return self


class Having(Contract):
    measure: str | Derived
    op: Literal["gt", "gte", "lt", "lte", "between", "eq", "neq"]
    values: list[float]

    @model_validator(mode="after")
    def _check(self):
        if self.measure == "sum":
            raise ValueError("a sum is a normal measure; only derived columns are allowed")
        if self.op == "between" and len(self.values) != 2:
            raise ValueError("between needs exactly 2 values")
        return self


class Compare(Contract):
    kind: Literal["previous_period", "same_period_last_year", "arbitrary_periods", "segments"]
    compare_mode: Literal["same_elapsed_days", "full_prior_period"] = "same_elapsed_days"
    period_a: TimeRange | None = None
    period_b: TimeRange | None = None
    filter_left: list[Filter] = []
    filter_right: list[Filter] = []
    ops: list[Literal["diff", "abs_diff", "pct_diff", "ratio", "sum"]] = []


class Rank(Contract):
    by: str | Derived
    direction: Literal["desc", "asc"] = "desc"
    n: int
    rank_mode: Literal["rank", "dense_rank", "row_number"] = "rank"
    partition_by: list[str] = []

    @model_validator(mode="after")
    def _no_sum(self):
        if self.by == "sum":
            raise ValueError("Rank.by may use only a measure or a derived column, not sum")
        return self


class Share(Contract):
    measure: str
    by: str
    share_scope: Literal["filtered", "unfiltered"] = "filtered"
    remainder_row: bool = True


# The planner writes only names; the limit, the period and the target come from the model (SHR-3). No docstrings here:
# they would become part of the schema the LLM gets.
class RuleUse(Contract):
    name: str                              # the name of a calculated rule, as the AI context shows it
    keep: Literal["yes", "no"] = "yes"     # yes: those the rule holds for; no: the others


class BenchmarkUse(Contract):
    kind: Literal["benchmark", "usual_change"] = "benchmark"
    asked: Literal["any", "target", "threshold", "earlier_period"] = "any"     # what the question asks for
    name: str | None = None                # only when the question gives the name


class IRv1(Contract):
    ir_version: Literal["1"] = "1"
    view: str
    measures: list[str] = Field(min_length=1)
    dimensions: list[str] = []
    time: TimeRange | None = None
    time_grain: Literal["day", "week", "month", "quarter", "year"] | None = None
    time_grain_calendar: Literal["gregorian", "fiscal"] | None = None
    filters: list[Filter] = []
    having: list[Having] = []
    compare: Compare | None = None
    rank: Rank | None = None
    share: Share | None = None
    order_by: list[tuple[str, Literal["asc", "desc"]]] = []
    limit: int | None = None
    rules: list[RuleUse] = []
    benchmark: BenchmarkUse | None = None
