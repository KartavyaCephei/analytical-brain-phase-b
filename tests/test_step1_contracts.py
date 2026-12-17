"""Step 1 tests (spec 14.1): contracts, validators, Ident quoting. Synthetic names only."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from phase_b.config import LIMITS
from phase_b.contracts.ident import Ident
from phase_b.contracts.ir import Compare, Filter, Having, IRv1, Rank, TimeRange
from phase_b.contracts.plan import (
    ClarifyOption, CrossFactCombine, DistinctValuesRequest, PlanOutput, PlannedSubQuestion,
)
from phase_b.contracts.s1_ext import (
    CalendarConfig, DatasetExt, DefaultFilter, DimensionExt, FieldExt, MeasureExt, RowGrant,
    TenantExt, TimeDimExt, ViewExt, ViewSpec, WarehousePolicy,
)
from tests.fixtures import helpers as h


# ---------- Ident (spec 4.2) ----------
@pytest.mark.parametrize("parts", [[], ["a", "b", "c", "d"]])
def test_ident_rejects_0_and_4_parts(parts):
    with pytest.raises(ValidationError):
        Ident(parts=parts)


@pytest.mark.parametrize("n", [1, 2, 3])
def test_ident_accepts_1_to_3_parts(n):
    assert Ident(parts=["p"] * n).parts == ["p"] * n


@pytest.mark.parametrize("parts, dialect, expected", [
    (["t"], "tsql", "[t]"),
    (["t"], "postgres", '"t"'),
    (["c", "s", "t"], "tsql", "[c].[s].[t]"),
    (["c", "s", "t"], "postgres", '"c"."s"."t"'),
    (["s", "t"], "tsql", "[s].[t]"),
    (["s", "t"], "postgres", '"s"."t"'),
    (["MixedCase_T"], "postgres", '"MixedCase_T"'),   # case kept, never folded
    (["MixedCase_T"], "tsql", "[MixedCase_T]"),
    (["we]ird"], "tsql", "[we]]ird]"),                # embedded closing bracket doubled
    (['we"ird'], "postgres", '"we""ird"'),            # embedded quote doubled
])
def test_ident_quoting_per_dialect_no_default_schema(parts, dialect, expected):
    assert Ident(parts=parts).quoted(dialect) == expected


# ---------- Filter / Having / Rank / Compare (spec 8.3) ----------
@pytest.mark.parametrize("values", [[], [1], [1, 2, 3]])
def test_filter_between_needs_exactly_two_values(values):
    with pytest.raises(ValidationError):
        Filter(member="dim_x", op="between", values=values)
    assert Filter(member="dim_x", op="between", values=[1, 2]).values == [1, 2]


@pytest.mark.parametrize("op", ["is_null", "is_not_null"])
def test_filter_null_ops_take_no_values(op):
    with pytest.raises(ValidationError):
        Filter(member="dim_x", op=op, values=["segment_1"])
    assert Filter(member="dim_x", op=op).values == []


def test_compare_ops_accepts_sum():
    assert Compare(kind="segments", ops=["sum", "diff"]).ops == ["sum", "diff"]


def test_rank_by_rejects_sum_but_accepts_derived_and_measures():
    with pytest.raises(ValidationError):
        Rank(by="sum", n=3)
    assert Rank(by="pct_diff", n=3).by == "pct_diff"
    assert Rank(by="measure_a", n=3).by == "measure_a"


def test_having_measure_rejects_sum():
    with pytest.raises(ValidationError):
        Having(measure="sum", op="gt", values=[1.0])
    assert Having(measure="diff", op="gt", values=[1.0]).measure == "diff"


# ---------- B4 output (spec 8.2) ----------
def _ir() -> IRv1:
    return IRv1(view="view_a", measures=["measure_a"])


def _psq(route: str, n_plans: int, n_purposes: int | None = None) -> PlannedSubQuestion:
    n_purposes = n_plans if n_purposes is None else n_purposes
    extra: dict = {}
    if route == "not_covered":
        extra["not_covered_reason"] = "deferred_feature"
    if route == "clarify":
        extra.update(clarify_question="question_1?",
                     clarify_options=[ClarifyOption(label="option_1", ir_patch={})])
    if route == "distinct_values":
        extra["distinct_values"] = DistinctValuesRequest(view="view_a", dimension="dim_x")
    return PlannedSubQuestion(
        sub_question_id="q1", question_span="span_1", route=route,
        query_plans=[_ir() for _ in range(n_plans)],
        purposes=["headline_kpi"] * n_purposes, **extra,
    )


@pytest.mark.parametrize("n_plans, n_purposes", [(1, 0), (1, 2), (2, 1), (3, 0)])
def test_purposes_length_must_equal_query_plans(n_plans, n_purposes):
    with pytest.raises(ValidationError):
        _psq("data", n_plans, n_purposes)


def test_purposes_equal_length_is_accepted():
    assert len(_psq("data", 2, 2).purposes) == 2


@pytest.mark.parametrize("route, n_plans", [
    ("data", 0),
    ("data", LIMITS.max_planned_queries_per_card + 1),
    ("why", 0),
    ("explain", 1), ("clarify", 1), ("not_covered", 1),
    ("catalog_overview", 1), ("distinct_values", 1), ("acknowledge", 1),
])
def test_route_query_plan_counts_rejected(route, n_plans):
    with pytest.raises(ValidationError):
        _psq(route, n_plans)


@pytest.mark.parametrize("route, n_plans", [
    ("data", 1), ("data", LIMITS.max_planned_queries_per_card), ("why", 1), ("why", 3),
    ("explain", 0), ("clarify", 0), ("not_covered", 0),
])
def test_route_query_plan_counts_accepted(route, n_plans):
    assert len(_psq(route, n_plans).query_plans) == n_plans


def test_plan_output_sub_question_count_is_1_to_max_from_config():
    ok = _psq("acknowledge", 0)
    with pytest.raises(ValidationError):
        PlanOutput(sub_questions=[])
    with pytest.raises(ValidationError):
        PlanOutput(sub_questions=[ok] * (LIMITS.max_sub_questions + 1))
    assert len(PlanOutput(sub_questions=[ok]).sub_questions) == 1
    assert len(PlanOutput(sub_questions=[ok] * LIMITS.max_sub_questions).sub_questions) \
        == LIMITS.max_sub_questions


# ---------- CEPHEI extension contracts (spec 4.3) ----------
def test_forward_references_resolve():
    vx = ViewExt(
        default_time_dim="ds_a.date_a",
        default_filters=[DefaultFilter(
            filter=Filter(member="ds_a.dim_x", op="eq", values=["segment_1"]), overridable=True)],
    )
    assert vx.default_filters[0].filter.op == "eq"


@pytest.mark.parametrize("name", ["alpha", "beta"])
def test_fixture_models_conform_to_the_cephei_contracts(name):
    doc = h.read_doc(h.FIXTURES_DIR / name / "model.yaml")
    TenantExt.model_validate(h.tenant(doc))
    for v in h.views(doc):
        ViewSpec.model_validate(v)
    for d in doc["datasets"]:
        DatasetExt.model_validate(h.ext_data(d))
        for f in d["fields"]:
            data = h.ext_data(f)
            if "field" in data:
                FieldExt.model_validate(data["field"])
            if "dimension" in data:
                DimensionExt.model_validate(data["dimension"])
            if "time_dimension" in data:
                TimeDimExt.model_validate(data["time_dimension"])
        for m in d.get("metrics", []):
            MeasureExt.model_validate(h.ext_data(m))


def test_ident_unknown_dialect_is_a_value_error():
    with pytest.raises(ValueError):
        Ident(parts=["t"]).quoted("mysql")


# ---------- unknown keys are refused (B1) ----------
def _contract_classes():
    import importlib
    import inspect
    import pkgutil

    import phase_b.contracts as pkg
    from pydantic import BaseModel

    out = []
    for m in pkgutil.iter_modules(pkg.__path__):
        mod = importlib.import_module(f"phase_b.contracts.{m.name}")
        for _, cls in inspect.getmembers(mod, inspect.isclass):
            if issubclass(cls, BaseModel) and cls.__module__ == mod.__name__:
                out.append(cls)
    return out


def test_every_contract_forbids_unknown_keys():
    classes = _contract_classes()
    assert len(classes) > 30
    loose = [c.__name__ for c in classes if c.model_config.get("extra") != "forbid"]
    assert loose == []


def test_typo_in_an_ir_or_plan_contract_is_a_validation_error():
    with pytest.raises(ValidationError):
        IRv1(view="view_a", measures=["measure_a"], dimension=["dim_x"])
    with pytest.raises(ValidationError):
        Filter(member="dim_x", op="eq", value=["segment_1"])
    with pytest.raises(ValidationError):
        PlanOutput(sub_questions=[_psq("acknowledge", 0)], overflow_clause=[])
    with pytest.raises(ValidationError):
        Ident(parts=["t"], schema_name="s")


# ---------- more spec 8 validators ----------
def test_ir_needs_at_least_one_measure():
    with pytest.raises(ValidationError):
        IRv1(view="view_a", measures=[])


@pytest.mark.parametrize("values", [[], [1.0], [1.0, 2.0, 3.0]])
def test_having_between_needs_two_values(values):
    with pytest.raises(ValidationError):
        Having(measure="measure_a", op="between", values=values)
    assert Having(measure="measure_a", op="between", values=[1.0, 2.0]).op == "between"


@pytest.mark.parametrize("kwargs", [
    dict(kind="relative"),
    dict(kind="relative", unit="month", n=1),
    dict(kind="relative", unit="month", anchor="completed"),
    dict(kind="relative", n=1, anchor="completed"),
    dict(kind="absolute"),
    dict(kind="absolute", start="2024-01-01"),
    dict(kind="absolute", start="2024-02-01", end="2024-01-01"),
    dict(kind="absolute", start="2024-01-01", end="2024-01-01"),
    dict(kind="all_time", unit="month"),
    dict(kind="all_time", n=1),
    dict(kind="all_time", anchor="to_date"),
    dict(kind="all_time", start="2024-01-01"),
])
def test_time_range_fields_per_kind_rejected(kwargs):
    with pytest.raises(ValidationError):
        TimeRange(**kwargs)


@pytest.mark.parametrize("kwargs", [
    dict(kind="relative", unit="month", n=1, anchor="completed"),
    dict(kind="absolute", start="2024-01-01", end="2024-02-01"),
    dict(kind="all_time"),
])
def test_time_range_fields_per_kind_accepted(kwargs):
    assert TimeRange(**kwargs).kind == kwargs["kind"]


@pytest.mark.parametrize("sides, baseline", [([0], 0), ([0, 1, 2, 3, 4], 1), ([0, 1], 2), ([], 1)])
def test_cross_fact_combine_rejected(sides, baseline):
    with pytest.raises(ValidationError):
        CrossFactCombine(side_indices=sides, baseline_side_index=baseline)


def test_cross_fact_combine_accepted():
    assert CrossFactCombine(side_indices=[0, 1], baseline_side_index=1).side_indices == [0, 1]


def test_plan_output_why_count_is_limited_by_config():
    why = _psq("why", 1)
    ok = [why] * LIMITS.max_why_sub_questions + [_psq("acknowledge", 0)]
    assert len(PlanOutput(sub_questions=ok[: LIMITS.max_sub_questions]).sub_questions) >= 1
    with pytest.raises(ValidationError):
        PlanOutput(sub_questions=[why] * (LIMITS.max_why_sub_questions + 1))


def test_route_required_fields():
    with pytest.raises(ValidationError):
        PlannedSubQuestion(sub_question_id="q", question_span="s", route="not_covered",
                           query_plans=[])
    with pytest.raises(ValidationError):
        PlannedSubQuestion(sub_question_id="q", question_span="s", route="clarify",
                           query_plans=[], clarify_options=[ClarifyOption(label="o", ir_patch={})])
    with pytest.raises(ValidationError):
        PlannedSubQuestion(sub_question_id="q", question_span="s", route="clarify",
                           query_plans=[], clarify_question="q?")
    with pytest.raises(ValidationError):
        PlannedSubQuestion(sub_question_id="q", question_span="s", route="distinct_values",
                           query_plans=[])


@pytest.mark.parametrize("month", [0, 13, -1])
def test_fiscal_year_start_month_is_1_to_12(month):
    with pytest.raises(ValidationError):
        CalendarConfig(type="fiscal_month", fiscal_year_start_month=month)
    assert CalendarConfig(fiscal_year_start_month=12).fiscal_year_start_month == 12


@pytest.mark.parametrize("tz", ["Not/AZone", "", "UTC+3 wrong"])
def test_timezone_must_be_an_iana_name(tz):
    with pytest.raises(ValidationError):
        CalendarConfig(timezone=tz)
    with pytest.raises(ValidationError):
        ViewExt(default_time_dim="d.t", timezone=tz)


def test_timezone_accepts_iana_names():
    assert CalendarConfig(timezone="Etc/GMT-3").timezone == "Etc/GMT-3"


def test_semi_additive_needs_a_rule():
    with pytest.raises(ValidationError):
        MeasureExt(additivity="semi_additive")
    assert MeasureExt(additivity="semi_additive", semi_additive_rule="last").additivity \
        == "semi_additive"
    assert MeasureExt(additivity="additive").semi_additive_rule is None


def _grant(**over):
    base = dict(role="role_a", dataset=Ident(parts=["s", "t"]), column="dim_x", op="eq",
                value_source="literal", values=["segment_1"])
    base.update(over)
    return base


@pytest.mark.parametrize("over", [
    dict(values=[]),                                           # literal needs values
    dict(op="between", values=["a"]),                          # between needs exactly 2
    dict(op="between", values=["a", "b", "c"]),
    dict(value_source="user_attribute", values=[]),            # needs attribute
    dict(entitlement=Ident(parts=["s", "ent"])),               # entitlement only with its source
    dict(value_source="user_attribute", values=[], attribute="a",
         entitlement=Ident(parts=["s", "ent"])),
])
def test_row_grant_rejected(over):
    with pytest.raises(ValidationError):
        RowGrant(**_grant(**over))


@pytest.mark.parametrize("over", [
    dict(),
    dict(op="between", values=["a", "b"]),
    dict(value_source="user_attribute", values=[], attribute="attr_1"),
    dict(value_source="entitlement_table", values=[], entitlement=Ident(parts=["s", "ent"])),
])
def test_row_grant_accepted(over):
    assert RowGrant(**_grant(**over)).role == "role_a"


@pytest.mark.parametrize("x", [0, 0.0, -0.1, 1.5, 2])
def test_min_join_overlap_must_be_above_0_and_at_most_1(x):
    with pytest.raises(ValidationError):
        WarehousePolicy(min_join_overlap=x)


@pytest.mark.parametrize("x", [0.01, 0.9, 1, 1.0])
def test_min_join_overlap_accepted(x):
    assert WarehousePolicy(min_join_overlap=x).min_join_overlap == x


def test_min_join_overlap_defaults_to_0_90_per_tenant_and_is_not_a_global_limit():
    assert WarehousePolicy().min_join_overlap == 0.90
    assert not hasattr(LIMITS, "join_min_overlap")


@pytest.mark.parametrize("cap", [0, -1])
def test_cardinality_cap_must_be_positive(cap):
    with pytest.raises(ValidationError):
        DimensionExt(cardinality_cap=cap)
    assert DimensionExt(cardinality_cap=1).cardinality_cap == 1
