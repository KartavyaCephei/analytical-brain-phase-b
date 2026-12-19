"""Step 3c: the 4-case dispatch, grain roll-up and unit rules of crossview.dispatch (spec 7A.2, 7A.3, 14.3 #1, #5,
#6, #7, #10 3-view, R1). Pure: no database, no Cube. The manifests are the synthetic beta model (a fresh clone per
test, mutated in the test where the fixture lacks a case). Conventions used by every test:
- side 0 = a, the side at `baseline_side_index` (default 1) = b;
- a compound ratio unit reads "<unit of a> / <unit of b>";
- a grouped time bucket (time_grain) counts as a grouping key, so two sides with the same time_grain and no other
  dimension are case 2 with `time_grain` set."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import CrossFactCombine
from phase_b.engine import crossview
from phase_b.engine.crossview import CrossViewRefusal, dispatch
from tests.fixtures import helpers as h
from tests.step3b_common import doc

MB, MC, MD, RB = "flows_b.measure_d", "ledger_b.measure_g", "snap_b.measure_h", "flows_b.ratio_b"
ALL = TimeRange(kind="all_time")


def _ir(view: str, measure: str, dims=(), **kw) -> IRv1:
    return IRv1(**{"view": view, "measures": [measure], "dimensions": list(dims), "time": ALL, **kw})


def _combine(ops, n=2, **kw) -> CrossFactCombine:
    return CrossFactCombine(side_indices=list(range(n)), ops=ops, **kw)


def _add_metric(d: dict, ds: str, view: str, name: str, sql: str, **ext) -> str:
    """Add a metric to a clone and to a view; returns the member id."""
    h.dataset(d, ds)["metrics"].append({"name": name, "expression": {"sql": sql}, "datatype": "Decimal",
                                        "nonportable_extensions": [{"vendor_name": h.VENDOR, "data": dict(ext)}]})
    next(v for v in h.views(d) if v["name"] == view)["measures"].append(f"{ds}.{name}")
    return f"{ds}.{name}"


def _usable_d(d: dict) -> dict:
    """view_d's measure_h is `latest_snapshot` in the fixture (refused until the owner decides): make it `last`."""
    h.ext_data(h.metric(d, "snap_b", "measure_h"))["semi_additive_rule"] = "last"
    return d


def _refused(sides, combine, d, code, **kw) -> CrossViewRefusal:
    with pytest.raises(CrossViewRefusal) as exc:
        dispatch(sides, combine, d, **kw)
    assert exc.value.code == code
    return exc.value


# ---------------------------------------------------------------- 14.3 #1, case 1
def test_14_3_1_scalar_cross_view_is_case_1_and_needs_no_shared_key():
    """14.3 #1: dims = [] on every side -> case 1; shared_dimension_id is not required."""
    d = doc("beta")
    res = dispatch([_ir("view_b", MB), _ir("view_c", MC)], _combine(["diff", "pct_diff", "ratio"]), d)
    assert res.case == 1 and res.shared_keys == [] and res.grain_rollup is None


# ---------------------------------------------------------------- case 2
def test_7a3_aligned_grouping_on_the_shared_dimension_is_case_2():
    """7A.3 case 2: both sides grouped by a field with the same shared_dimension_id -> case 2, key = dim_shared."""
    d = doc("beta")
    sides = [_ir("view_b", MB, ["flows_b.entity_key"]), _ir("view_c", MC, ["ledger_b.entity_key"])]
    res = dispatch(sides, _combine(["diff"], shared_dimensions=["dim_shared"]), d)
    assert res.case == 2 and res.shared_keys == ["dim_shared"]


def test_7a4_same_view_segment_sides_on_the_same_dimension_are_case_2():
    """7A.4 / 14.3 #11 (decision flagged in the report): two sides of ONE view grouped by the same dimensions are
    aligned although entity_kind has no shared_dimension_id; the same field is the same key on both sides."""
    d = doc("beta")
    dims = ["flows_b.entity_key", "entities_b.entity_kind"]
    sides = [_ir("view_b", MB, dims), _ir("view_b", MB, dims)]
    assert dispatch(sides, _combine(["pct_diff"]), d).case == 2


# ---------------------------------------------------------------- 14.3 #5, case 3 / 4
def test_14_3_5_row_level_math_on_unaligned_dimensions_is_refused_and_case_3_is_offered():
    """14.3 #5: view_b by channel_b vs view_c by zone_b, row-level math asked -> no_shared_dimension, offers case 3."""
    d = doc("beta")
    sides = [_ir("view_b", MB, ["flows_b.channel_b"]), _ir("view_c", MC, ["ledger_b.zone_b"])]
    exc = _refused(sides, _combine(["diff"], row_level_requested=True), d, "no_shared_dimension")
    assert exc.offered_alternative and "case 3" in exc.offered_alternative.lower()


def test_14_3_4_unaligned_grouping_without_row_level_math_is_case_3():
    """14.3 #4 / 7A.3 case 3: same sides, no row-level math asked -> not refused, case 3 (totals only)."""
    d = doc("beta")
    sides = [_ir("view_b", MB, ["flows_b.channel_b"]), _ir("view_c", MC, ["ledger_b.zone_b"])]
    res = dispatch(sides, _combine(["diff"]), d)
    assert res.case == 3 and res.shared_keys == []


# ---------------------------------------------------------------- 14.3 #6 grain
def test_14_3_6_a_day_view_and_a_month_view_are_rolled_up_to_month_and_disclosed():
    """14.3 #6: view_b (day grain) by month vs view_d (month grain) -> case 2, grain month, HowMade text names the
    rolled-up view and both grains."""
    d = _usable_d(doc("beta"))
    sides = [_ir("view_b", MB, time_grain="month"), _ir("view_d", MD, time_grain="month")]
    res = dispatch(sides, _combine(["diff"]), d)
    assert res.case == 2 and res.time_grain == "month"
    assert res.grain_rollup and all(t in res.grain_rollup for t in ("view_b", "day", "month"))


def test_14_3_6_an_explicit_day_grain_on_a_month_view_is_cannot_prorate_grain():
    """14.3 #6: the user asked for day; view_d only has month -> cannot_prorate_grain (never prorated down)."""
    d = _usable_d(doc("beta"))
    sides = [_ir("view_b", MB, time_grain="day"), _ir("view_d", MD, time_grain="day")]
    _refused(sides, _combine(["diff"]), d, "cannot_prorate_grain", requested_grain="day")


def test_14_3_6_fiscal_and_gregorian_ranges_at_quarter_grain_are_refused():
    """14.3 #6 stand-in (the calendar is per tenant, see the report): one side fiscal, the other gregorian, at
    quarter grain. Owner decision 19 Dec 2026 (option b): quarter/year grouping on a fiscal tenant is refused first
    (deferred_feature:fiscal_buckets); the incompatible_grain path returns when fiscal buckets are built. #6
    incompatible_grain stays covered by the time-zone stand-in."""
    d = doc("beta")

    def rng(cal):
        return TimeRange(kind="relative", unit="quarter", n=1, anchor="completed", calendar=cal)

    sides = [_ir("view_b", MB, time_grain="quarter", time=rng("fiscal")),
             _ir("view_c", MC, time_grain="quarter", time=rng("gregorian"))]
    _refused(sides, _combine(["diff"]), d, "deferred_feature:fiscal_buckets")


def test_14_3_6_two_views_with_different_time_zones_are_incompatible_grain():
    """7A.3 case 2: different ViewExt.timezone on the two sides (clone) -> incompatible_grain."""
    d = doc("beta")
    next(v for v in h.views(d) if v["name"] == "view_c")["ext"]["timezone"] = "Etc/GMT-5"
    sides = [_ir("view_b", MB, time_grain="month"), _ir("view_c", MC, time_grain="month")]
    _refused(sides, _combine(["diff"]), d, "incompatible_grain")


def test_the_same_time_zone_and_calendar_is_not_incompatible():
    """Control for the two refusals above: same calendar and zone, same grain -> case 2, no roll-up text."""
    d = doc("beta")
    sides = [_ir("view_b", MB, time_grain="month"), _ir("view_c", MC, time_grain="month")]
    res = dispatch(sides, _combine(["diff"]), d)
    assert res.case == 2 and res.time_grain == "month"


# ---------------------------------------------------------------- 14.3 #7 units
@pytest.mark.parametrize("op", ["diff", "abs_diff", "pct_diff", "sum"])
def test_14_3_7_unit_a_against_unit_b_is_unit_mismatch_for_the_same_unit_ops(op):
    """14.3 #7: diff / abs_diff / pct_diff / sum of unit_b (view_b) and unit_a (view_c clone) -> unit_mismatch."""
    d = doc("beta")
    h.ext_data(h.metric(d, "ledger_b", "measure_g"))["unit"] = "unit_a"
    _refused([_ir("view_b", MB), _ir("view_c", MC)], _combine([op]), d, "unit_mismatch")


def test_14_3_7_ratio_of_different_units_is_allowed_with_a_compound_unit():
    """14.3 #7: ratio is allowed; a = side 0 (unit_b), b = baseline side 1 (unit_a) -> "unit_b / unit_a"."""
    d = doc("beta")
    h.ext_data(h.metric(d, "ledger_b", "measure_g"))["unit"] = "unit_a"
    res = dispatch([_ir("view_b", MB), _ir("view_c", MC)], _combine(["ratio"]), d)
    assert res.case == 1 and res.op_units["ratio"] == "unit_b / unit_a"


def test_14_3_7_ratio_of_the_same_unit_is_a_percentage():
    """7A.2: ratio with the same unit is a percentage; diff keeps the unit."""
    d = doc("beta")
    res = dispatch([_ir("view_b", MB), _ir("view_c", MC)], _combine(["ratio", "diff"]), d)
    assert res.op_units["ratio"] == "pct" and res.op_units["diff"] == "unit_b"


# ---------------------------------------------------------------- R1
def test_r1_sum_of_two_non_additive_measures_is_non_additive_op_and_diff_is_allowed():
    """R1: sum of ratio_b (non_additive, no unit) and a cloned non_additive measure of view_c -> non_additive_op;
    diff of the same two is allowed."""
    d = doc("beta")
    ratio_c = _add_metric(d, "ledger_b", "view_c", "ratio_c", "SUM(value_c) / NULLIF(COUNT(ledger_id), 0)",
                          additivity="non_additive")
    sides = [_ir("view_b", RB), _ir("view_c", ratio_c)]
    _refused(sides, _combine(["sum"]), d, "non_additive_op")
    assert dispatch(sides, _combine(["diff"]), d).case == 1


# ---------------------------------------------------------------- 14.3 #10 three views, closed op set
def test_14_3_10_three_sides_are_allowed_up_to_the_planned_query_limit():
    """14.3 #10: a 3-view compare (view_b, view_c, view_d) is dispatched (case 1 scalar); 3 <= max_planned."""
    d = _usable_d(doc("beta"))
    sides = [_ir("view_b", MB), _ir("view_c", MC), _ir("view_d", MD)]
    assert 3 <= LIMITS.max_planned_queries_per_card
    assert dispatch(sides, _combine(["diff"], n=3), d).case == 1


def test_already_green_an_op_outside_the_closed_set_and_too_many_sides_are_impossible_by_contract():
    """ALREADY GREEN (contract, Step 1): a custom formula cannot be expressed, CrossFactCombine rejects an op outside
    the set and more sides than max_planned_queries_per_card."""
    with pytest.raises(ValidationError):
        CrossFactCombine(side_indices=[0, 1], ops=["multiply"])
    with pytest.raises(ValidationError):
        CrossFactCombine(side_indices=list(range(LIMITS.max_planned_queries_per_card + 1)))
    assert crossview.CrossViewRefusal("custom_cross_fact_formula_v1_1").code == "custom_cross_fact_formula_v1_1"


# ================================================================ final-review fixes (Step 3c)
from phase_b.contracts.ir import Rank  # noqa: E402

EKB, EKC = "flows_b.entity_key", "ledger_b.entity_key"


def _rank_sides(rank_by, unit_c="unit_b", extra_measure=False):
    d = doc("beta")
    h.ext_data(h.metric(d, "ledger_b", "measure_g"))["unit"] = unit_c
    a = _ir("view_b", MB, [EKB], rank=Rank(by=rank_by, n=3))
    if extra_measure:
        a = a.model_copy(update={"measures": [MB, "flows_b.measure_e"]})
    return d, [a, _ir("view_c", MC, [EKC])]


@pytest.mark.parametrize("by", ["diff", "abs_diff", "pct_diff"])
def test_review_s1_a_rank_on_a_derived_op_across_units_is_unit_mismatch_even_with_no_combine_ops(by):
    """Review S1: Rank(by=<derived op>) is validated like combine.ops: unit_b (view_b) against unit_a (view_c clone) with
    combine.ops = [] -> unit_mismatch (today the rank is not validated and the dispatch returns case 2)."""
    d, sides = _rank_sides(by, unit_c="unit_a")
    _refused(sides, _combine([], shared_dimensions=["dim_shared"]), d, "unit_mismatch")


def test_review_s1_a_rank_on_a_derived_op_needs_one_measure_per_side():
    """Review S1: Rank(by="pct_diff") with two measures on side a, combine.ops = [] -> the same one-measure-per-side
    refusal as ops (custom_cross_fact_formula_v1_1)."""
    d, sides = _rank_sides("pct_diff", extra_measure=True)
    _refused(sides, _combine([], shared_dimensions=["dim_shared"]), d, "custom_cross_fact_formula_v1_1")


@pytest.mark.parametrize("by", ["pct_diff", "ratio"])
def test_review_s1_control_a_rank_on_a_derived_op_with_matching_units_is_case_2(by):
    """Review S1 control (already green: same unit on both sides is valid; the fix must not over-refuse)."""
    d, sides = _rank_sides(by)
    assert dispatch(sides, _combine([], shared_dimensions=["dim_shared"]), d).case == 2


def test_review_s1_a_rank_by_ratio_across_units_is_allowed():
    """Review S1: ratio is the one op that may cross units (7A.2), so Rank(by="ratio") across unit_b / unit_a is not
    refused (already green: guards against an over-broad fix)."""
    d, sides = _rank_sides("ratio", unit_c="unit_a")
    assert dispatch(sides, _combine([], shared_dimensions=["dim_shared"]), d).case == 2


def test_rereview_r3_ratio_of_two_measures_without_a_unit_has_no_unit():
    """Re-review R3: ratio of two measures that both have no unit -> op_units["ratio"] is None (as calc.apply_op), not
    "pct"."""
    d = doc("beta")
    for ds, name in (("flows_b", "measure_d"), ("ledger_b", "measure_g")):
        h.ext_data(h.metric(d, ds, name)).pop("unit", None)
    res = dispatch([_ir("view_b", MB), _ir("view_c", MC)], _combine(["ratio"]), d)
    assert res.op_units["ratio"] is None


# ================================================================ owner must-fix M1 (having)
from phase_b.contracts.ir import Having  # noqa: E402


@pytest.mark.parametrize("measure", ["flows_b.measure_d", "pct_diff"], ids=["measure", "derived"])
@pytest.mark.parametrize("on_side", [0, 1])
def test_must_m1_dispatch_refuses_a_side_with_having(measure, on_side):
    """Owner M1: IRv1.having is never applied, so any side IR with having is refused: CrossViewRefusal
    deferred_feature:having (either side, measure or derived column)."""
    sides = [_ir("view_b", MB, dims=["flows_b.entity_key"]), _ir("view_c", MC, dims=["ledger_b.entity_key"])]
    sides[on_side] = sides[on_side].model_copy(update={"having": [Having(measure=measure, op="gt", values=[0])]})
    _refused(sides, _combine(["diff"], shared_dimensions=["dim_shared"]), doc("beta"), "deferred_feature:having")


# ================================================================ fiscal buckets refused until built (owner decision b)
@pytest.mark.parametrize("grain", ["quarter", "year"])
def test_fiscalb_dispatch_refuses_quarter_or_year_grain_on_the_fiscal_tenant(grain):
    """Owner decision 19 Dec 2026 (option b): beta (fiscal start month 4) with time_grain quarter/year on the sides ->
    CrossViewRefusal deferred_feature:fiscal_buckets."""
    sides = [_ir("view_b", MB, time_grain=grain), _ir("view_c", MC, time_grain=grain)]
    _refused(sides, _combine(["diff"]), doc("beta"), "deferred_feature:fiscal_buckets")


def test_fiscalb_dispatch_control_month_grain_and_start_month_1_are_not_refused():
    """Owner decision 19 Dec 2026 (option b) control: month grain on beta is case 2; quarter grain on a beta clone with
    fiscal_year_start_month 1 is case 2."""
    sides_m = [_ir("view_b", MB, time_grain="month"), _ir("view_c", MC, time_grain="month")]
    assert dispatch(sides_m, _combine(["diff"]), doc("beta")).case == 2
    d = doc("beta")
    d["nonportable_extensions"][0]["data"]["tenant"]["calendar"]["fiscal_year_start_month"] = 1
    sides_q = [_ir("view_b", MB, time_grain="quarter"), _ir("view_c", MC, time_grain="quarter")]
    assert dispatch(sides_q, _combine(["diff"]), d).case == 2
