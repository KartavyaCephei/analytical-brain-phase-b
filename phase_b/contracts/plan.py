"""B4 output (spec 8.2)."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from phase_b.config import LIMITS
from phase_b.contracts.base import Contract
from phase_b.contracts.ir import BenchmarkUse, Filter, IRv1, RuleUse, TimeRange
from phase_b.contracts.run import Purpose

NotCoveredReason = Literal[
    "detail_list_v1_1", "dependent_question_v1_1", "no_shared_dimension", "incompatible_grain",
    "cannot_prorate_grain", "unit_mismatch", "non_additive_op", "custom_cross_fact_formula_v1_1",
    "cross_fact_truncated_v1_1", "complex_boolean_filter_v1_1", "anti_join_v1_1",
    "two_stage_agg_v1_1", "bucket_or_cohort_v1_1", "row_level_fact_filter_v1_1",
    "date_diff_not_modeled", "forecast_not_supported", "action_not_supported",
    "language_not_supported", "deferred_feature", "no_matching_member",
    "merge_key_ambiguous", "mixed_currency", "mixed_unit", "unknown_currency", "unknown_unit",
    "filter_values_unclear", "rank_incomplete"]

Route = Literal["data", "why", "explain", "catalog_overview", "distinct_values", "acknowledge",
                "clarify", "not_covered"]

# an entry of explain_members with this prefix is a glossary term, not a member id
TERM_PREFIX = "term:"


class ClarifyOption(Contract):
    label: str
    ir_patch: dict


CombineOp = Literal["diff", "abs_diff", "pct_diff", "ratio", "sum"]


# What the planner LLM fills to compare query plans; code makes the CrossFactCombine from it (flow/plan_build.py).
# No validator here: a wrong name is a contract code of B7, so the planner can be told. The docstring is part of the
# schema the LLM gets.
class CombineRequest(Contract):
    """A comparison of query plans, by their names in plan_names."""
    sides: list[str]                      # plan names
    baseline: str | None = None
    ops: list[CombineOp] = []
    missing_key_policy: Literal["keep_null", "zero_fill"] = "keep_null"


class CrossFactCombine(Contract):
    side_indices: list[int]
    shared_dimensions: list[str] = []
    ops: list[CombineOp] = []
    missing_key_policy: Literal["keep_null", "zero_fill"] = "keep_null"
    baseline_side_index: int = 1
    row_level_requested: bool = False

    @model_validator(mode="after")
    def _check(self):
        if not 2 <= len(self.side_indices) <= LIMITS.max_planned_queries_per_card:
            raise ValueError("side_indices needs 2..max_planned_queries_per_card items")
        if self.baseline_side_index not in self.side_indices:
            raise ValueError("baseline_side_index must be one of side_indices")
        return self


class DistinctValuesRequest(Contract):
    view: str
    dimension: str
    filters: list[Filter] = []


class PlannedSubQuestion(Contract):
    sub_question_id: str
    question_span: str
    route: Route
    query_plans: list[IRv1]
    # purposes and combine are made by code (flow/plan_build.py). They are not in the schema the LLM gets; the LLM
    # names its query plans (plan_names) and compares them by name (combine_request).
    purposes: SkipJsonSchema[list[Purpose]] = []
    plan_names: list[str] = []
    combine_request: CombineRequest | None = None
    combine: SkipJsonSchema[CrossFactCombine | None] = None
    distinct_values: DistinctValuesRequest | None = None
    explain_members: list[str] = []
    clarify_question: str | None = None
    clarify_options: list[ClarifyOption] = []
    not_covered_reason: NotCoveredReason | None = None
    not_covered_detail: str | None = None

    @model_validator(mode="after")
    def _check_plans(self):
        n = len(self.query_plans)
        if "purposes" in self.model_fields_set and len(self.purposes) != n:
            raise ValueError("purposes must have the same length as query_plans")
        if self.route == "data":
            if not 1 <= n <= LIMITS.max_planned_queries_per_card:
                raise ValueError("data needs 1..max_planned_queries_per_card query plans")
        elif self.route == "why":
            if n < 1:
                raise ValueError("why needs at least 1 query plan")
        elif n != 0:
            raise ValueError(f"route {self.route} takes no query plans")
        if self.route == "not_covered" and self.not_covered_reason is None:
            raise ValueError("not_covered needs not_covered_reason")
        if self.route == "clarify" and (not self.clarify_question or not self.clarify_options):
            raise ValueError("clarify needs clarify_question and at least 1 option")
        if self.route == "distinct_values" and self.distinct_values is None:
            raise ValueError("distinct_values needs the request")
        return self


class FollowUpEdit(Contract):
    op: Literal["set_grouping", "set_measure", "set_period", "period_before", "set_time_grain",
                "add_filter", "replace_filter", "remove_filter", "set_order", "set_rule", "remove_rule",
                "set_benchmark", "level_down"]
    dimensions: list[str] | None = None
    measure: str | None = None
    time: TimeRange | None = None
    unit: Literal["day", "week", "month", "quarter", "year"] | None = None
    n: int | None = Field(default=None, ge=1)
    grain: Literal["day", "week", "month", "quarter", "year"] | None = None
    filter: Filter | None = None
    member: str | None = None
    order_by: list[tuple[str, Literal["asc", "desc"]]] | None = None
    limit: int | None = Field(default=None, ge=1)
    rule: RuleUse | None = None
    benchmark: BenchmarkUse | None = None

    @model_validator(mode="after")
    def _fields(self):
        required = {"set_grouping": {"dimensions"}, "set_measure": {"measure"}, "set_period": {"time"},
                    "period_before": {"unit", "n"}, "set_time_grain": set(),
                    "add_filter": {"filter"}, "replace_filter": {"filter"},
                    "remove_filter": {"member"}, "set_order": {"order_by"},
                    "set_rule": {"rule"}, "remove_rule": set(), "set_benchmark": {"benchmark"}, "level_down": set()}[self.op]
        optional = {"set_order": {"limit"}, "set_time_grain": {"grain"}}.get(self.op, set())
        present = {name for name in type(self).model_fields if name != "op" and getattr(self, name) is not None}
        if not required <= present or present - required - optional:
            raise ValueError("invalid fields for follow-up edit")
        return self


class FollowUp(Contract):
    """Changes to an earlier answer (flow/followup.py). `card`: its sub_question_id, only when the question names it."""
    edits: list[FollowUpEdit]
    card: str | None = None


class PlanOutput(Contract):
    sub_questions: list[PlannedSubQuestion]
    overflow_clauses: list[str] = []
    follow_up: FollowUp | None = None

    @model_validator(mode="after")
    def _check_count(self):
        if self.follow_up is not None:
            if self.sub_questions or not self.follow_up.edits:
                raise ValueError("follow-up needs edits and no sub-questions")
            return self
        if not 1 <= len(self.sub_questions) <= LIMITS.max_sub_questions:
            raise ValueError("sub_questions must have 1..max_sub_questions items")
        if sum(q.route == "why" for q in self.sub_questions) > LIMITS.max_why_sub_questions:
            raise ValueError("too many why sub-questions")
        return self
