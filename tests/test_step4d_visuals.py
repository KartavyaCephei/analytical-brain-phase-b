"""Step 4d, visuals (plan "Step 4d detailed plan" section 4, visuals part; spec 7A.3, 8.5, 10,
12.2, 12.4). Pure code: fake already-shaped runs in, VisualSpec / TableSpec out. No database, no
warehouse, no LLM. Every test runs on F-alpha and F-beta. Limits come from config (LIMITS)."""
from __future__ import annotations

import dataclasses

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import Share
from tests.fixtures import world4d_visuals as w

CAP_CHARTS = LIMITS.max_charts_per_card
CAP_KPI = LIMITS.max_kpi_cards_per_card


def share_max():
    """Owner Q3: the share slice limit is a config key (added at code time)."""
    return LIMITS.max_share_slices


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def _share(name, rid, *, n, scope="filtered", **kw):
    m, d = w.W[name].measures[0], w.W[name].dims[0]
    return w.shaped(name, rid, "share_of_total", n=n, di=(0,),
                    share=Share(measure=m, by=d, share_scope=scope), **kw)


# ---------- caps, priority, overflow (spec 10; spec 14.4 "5 breakdowns in one card") ----------
def test_five_breakdowns_three_charts_two_overflow(name):
    runs = [w.shaped(name, f"r{i}", "category_breakdown", di=(i,)) for i in range(5)]
    card = w.build(runs)
    assert len(card.charts) == CAP_CHARTS
    assert len(card.overflow_tables) == len(runs) - CAP_CHARTS
    assert sorted(w.chart_run_ids(card) + w.names_of(card.overflow_tables)) == \
        sorted(r.run.run_id for r in runs)


def test_five_breakdowns_no_duplicate_slice_no_one_bar_chart(name):
    runs = [w.shaped(name, f"r{i}", "category_breakdown", di=(i,)) for i in range(5)]
    runs.append(w.shaped(name, "r_dup", "category_breakdown", di=(0,)))          # same key as r0
    runs.append(w.shaped(name, "r_one", "category_breakdown", di=(5,), n=1))     # 1-row breakdown
    card = w.build(runs)
    keys = [(c.kind, c.measure, c.dimension) for c in card.charts]
    assert len(keys) == len(set(keys))
    one_bar = {r.run.run_id for r in runs if len(r.rows) < 2}
    assert not one_bar & set(w.chart_run_ids(card))
    assert "r_dup" not in w.chart_run_ids(card)


def test_chart_cap_read_from_config(name):
    runs = [w.shaped(name, f"r{i}", "category_breakdown", di=(i,)) for i in range(CAP_CHARTS + 1)]
    small = w.build(runs, limits=dataclasses.replace(LIMITS, max_charts_per_card=1))
    assert len(small.charts) == 1
    assert len(small.overflow_tables) == CAP_CHARTS


def test_priority_asked_trend_driver_share_order(name):
    m = w.W[name].measures
    runs = [
        w.shaped(name, "r_share", "share_of_total", mi=0, di=(0,), n=3,
                 share=Share(measure=m[0], by=w.W[name].dims[0])),
        w.shaped(name, "r_driver", "ranking", mi=1, di=(1,)),
        w.shaped(name, "r_trend", "time_series", mi=2),
        w.shaped(name, "r_asked", "category_breakdown", mi=3, di=(2,), asked=True),
    ]
    card = w.build(runs, limits=dataclasses.replace(LIMITS, max_charts_per_card=3))   # forces the share check
    assert len(card.charts) == 3
    order = w.chart_run_ids(card)
    assert order[:3] == ["r_asked", "r_trend", "r_driver"]
    assert [c.priority for c in card.charts] == sorted(c.priority for c in card.charts)
    by_run = {c.run_ids[0]: c.priority for c in card.charts}
    assert by_run["r_asked"] < by_run["r_trend"] < by_run["r_driver"]
    assert w.names_of(card.overflow_tables) == ["r_share"]


def test_asked_for_share_beats_unasked_trends(name):
    runs = [w.shaped(name, f"t{i}", "time_series", mi=i) for i in range(CAP_CHARTS)]
    runs.append(_share(name, "r_share", n=3, asked=True, mi=0))
    card = w.build(runs)
    assert "r_share" in w.chart_run_ids(card)
    assert len(card.charts) == CAP_CHARTS
    assert w.names_of(card.overflow_tables) == [f"t{CAP_CHARTS - 1}"]


def test_overflow_table_is_a_table_spec_of_the_run(name):
    runs = [w.shaped(name, f"r{i}", "category_breakdown", di=(i,), truncated=(i == 4),
                     grand_total={w.W[name].measures[0]: 99.0} if i == 4 else None)
            for i in range(CAP_CHARTS + 2)]
    card = w.build(runs)
    last = next(t for t in card.overflow_tables if t.run_id == f"r{CAP_CHARTS + 1}")
    d = w.W[name].dims[CAP_CHARTS + 1]
    assert d in last.columns and w.W[name].measures[0] in last.columns
    assert last.truncated == runs[CAP_CHARTS + 1].run.rows_meta.truncated
    assert last.grand_total == runs[CAP_CHARTS + 1].run.rows_meta.grand_total


# ---------- dedupe (spec 10: key = shape, measure, dimension, time range) ----------
def test_same_key_gives_one_chart(name):          # owner Q7
    card = w.build([w.shaped(name, "a", "category_breakdown"),
                    w.shaped(name, "b", "category_breakdown")])
    assert len(card.charts) == 1
    assert "b" not in w.names_of(card.overflow_tables)      # owner Q7: dropped, not overflowed


def test_different_time_range_is_not_a_duplicate(name):
    other = (w.START, w.date(2026, 7, 1))
    card = w.build([w.shaped(name, "a", "category_breakdown"),
                    w.shaped(name, "b", "category_breakdown", time=other)])
    assert len(card.charts) == 2


def test_different_measure_or_dimension_is_not_a_duplicate(name):
    card = w.build([w.shaped(name, "a", "category_breakdown", mi=0, di=(0,)),
                    w.shaped(name, "b", "category_breakdown", mi=1, di=(0,)),
                    w.shaped(name, "c", "category_breakdown", mi=0, di=(1,))])
    assert len(card.charts) == min(3, CAP_CHARTS)


def test_ranking_and_share_on_same_slice_both_kept(name):
    card = w.build([w.shaped(name, "rank", "ranking", asked=True),
                    _share(name, "share", n=4, asked=True)])
    assert sorted(w.chart_run_ids(card)) == ["rank", "share"]
    kinds = {c.run_ids[0]: c.kind for c in card.charts}
    assert kinds["rank"] == "bar_h"
    assert kinds["share"] in ("donut", "stacked_bar")


# ---------- KPI cards (spec 10 scalar; never a 1-bar chart) ----------
def test_scalar_is_kpi_card_never_chart(name):
    card = w.build([w.shaped(name, "s1", "scalar")])
    assert card.charts == []
    assert len(card.kpi_cards) == 1
    k = card.kpi_cards[0]
    assert k.kind == "kpi_card" and k.run_ids == ["s1"]
    assert k.measure == w.W[name].measures[0] and k.dimension is None


def test_one_row_breakdown_is_kpi_card_never_chart(name):
    card = w.build([w.shaped(name, "b1", "category_breakdown", n=1),
                    w.shaped(name, "b2", "ranking", di=(1,), n=1)])
    assert card.charts == []
    assert sorted(r for k in card.kpi_cards for r in k.run_ids) == ["b1", "b2"]
    assert all(k.kind == "kpi_card" for k in card.kpi_cards)


def test_kpi_cap_read_from_config_rest_to_overflow(name):          # owner Q14
    extra = 2
    runs = [w.shaped(name, f"s{i}", "scalar", mi=i) for i in range(CAP_KPI + extra)]
    card = w.build(runs)
    assert len(card.kpi_cards) == CAP_KPI
    assert card.charts == []
    assert len(card.overflow_tables) == extra
    assert w.names_of(card.overflow_tables) == [f"s{i}" for i in range(CAP_KPI, CAP_KPI + extra)]


def test_kpi_cards_do_not_use_the_chart_budget(name):
    runs = [w.shaped(name, f"s{i}", "scalar", mi=i) for i in range(CAP_KPI)]
    runs += [w.shaped(name, f"r{i}", "category_breakdown", di=(i,)) for i in range(CAP_CHARTS)]
    card = w.build(runs)
    assert len(card.kpi_cards) == CAP_KPI and len(card.charts) == CAP_CHARTS
    assert card.overflow_tables == []


# ---------- share (spec 10, 12.2; spec 14.4 negative share) ----------
@pytest.mark.parametrize("at_max", [False, True])
def test_share_up_to_max_slices_is_donut_or_stacked(name, at_max):
    n = share_max() if at_max else 3
    card = w.build([_share(name, "sh", n=n)])
    assert [c.kind for c in card.charts][0] in ("donut", "stacked_bar")


def test_share_eight_slices_is_bar_h(name):
    card = w.build([_share(name, "sh", n=share_max() + 1)])
    assert [c.kind for c in card.charts] == ["bar_h"]


def test_share_with_remainder_row_counts_toward_the_max(name):
    d, m = w.W[name].dims[0], w.W[name].measures[0]
    rows = [{d: f"v{i}", m: 10.0} for i in range(share_max() - 1)]
    rows.append({d: "Other", m: 5.0})                       # remainder row: the last allowed slice
    ok = w.build([_share(name, "sh", n=0, rows=rows)])
    assert ok.charts[0].kind in ("donut", "stacked_bar")
    rows8 = rows + [{d: "Extra", m: 1.0}]
    over = w.build([_share(name, "sh", n=0, rows=rows8)])
    assert over.charts[0].kind == "bar_h"


def test_negative_share_value_is_bar_h_never_donut(name):
    d, m = w.W[name].dims[0], w.W[name].measures[0]
    rows = [{d: "v0", m: 60.0}, {d: "v1", m: 50.0}, {d: "v2", m: -10.0}]
    card = w.build([_share(name, "sh", n=0, rows=rows)])
    assert [c.kind for c in card.charts] == ["bar_h"]
    assert "donut" not in {c.kind for c in card.charts}


# ---------- shape to visual kind (spec 10; plan Q3 mapping) ----------
def test_time_series_is_line_one_series(name):
    card = w.build([w.shaped(name, "ts", "time_series", n=5)])
    c = card.charts[0]
    assert c.kind == "line" and len(c.series) <= 1 and c.measure == w.W[name].measures[0]


def test_compare_over_time_is_line_with_two_series(name):
    card = w.build([w.shaped(name, "ts", "time_series", n=5, compare=w.cmp_prev())])
    c = card.charts[0]
    assert c.kind == "line" and len(c.series) == 2 and len(set(c.series)) == 2


def test_partial_buckets_marked_dashed(name):
    rows = w.default_rows("time_series", name, w.W[name].measures[0], [], 4)
    last = rows[-1][w.time_key_of(name)]
    card = w.build([w.shaped(name, "ts", "time_series", rows=rows, partial=[last])])
    assert card.charts[0].partial_buckets == [last]


def test_no_partial_buckets_none_marked(name):
    card = w.build([w.shaped(name, "ts", "time_series")])
    assert card.charts[0].partial_buckets == []


@pytest.mark.parametrize("shape", ["ranking", "category_breakdown"])
def test_ranking_and_breakdown_are_bar_h(name, shape):
    card = w.build([w.shaped(name, "r", shape)])
    assert [c.kind for c in card.charts] == ["bar_h"]
    assert card.charts[0].dimension == w.W[name].dims[0]


def test_compare_on_breakdown_is_grouped_bars(name):
    card = w.build([w.shaped(name, "r", "category_breakdown", compare=w.cmp_prev())])
    c = card.charts[0]
    assert c.kind == "bar_grouped" and len(c.series) == 2


@pytest.mark.parametrize("ops", [["diff"], ["pct_diff"], ["diff", "pct_diff"]])
def test_compare_with_diff_or_pct_diff_is_diverging_bars(name, ops):      # owner Q8
    card = w.build([w.shaped(name, "r", "category_breakdown", compare=w.cmp_prev(ops=ops))])
    assert card.charts[0].kind == "bar_diverging"


@pytest.mark.parametrize("ops", [[], ["ratio"], ["abs_diff"], ["ratio", "abs_diff"]])
def test_compare_without_diff_ops_or_with_ratio_abs_diff_is_grouped(name, ops):   # owner Q8
    card = w.build([w.shaped(name, "r", "category_breakdown", compare=w.cmp_prev(ops=ops))])
    assert card.charts[0].kind == "bar_grouped"


def test_scalar_compare_is_current_baseline_and_one_card_per_op(name):     # owner Q9
    m = w.W[name].measures[0]
    runs = [w.shaped(name, "s", "scalar", compare=w.cmp_prev(ops=["diff", "pct_diff"]),
                     rows=[{m: 120.0, w.baseline_col(m): 0.0}],
                     derived={"diff": 120.0, "pct_diff": None},
                     labels={"pct_diff": "new (baseline was 0)"})]
    card = w.build(runs)
    assert card.charts == []
    assert len(card.kpi_cards) == 1 + 1 + 2 <= CAP_KPI     # current + baseline + one per op
    assert all(k.kind == "kpi_card" for k in card.kpi_cards)
    assert "new (baseline was 0)" in w.all_text(card)
    assert "inf" not in w.all_text(card).lower()


def test_scalar_compare_cards_over_the_cap_go_to_overflow_tables(name):    # owner Q14
    m = w.W[name].measures[0]
    ops = ["diff", "abs_diff", "pct_diff", "ratio"]
    runs = [w.shaped(name, "s", "scalar", compare=w.cmp_prev(ops=ops),
                     rows=[{m: 120.0, w.baseline_col(m): 60.0}],
                     derived={"diff": 60.0, "abs_diff": 60.0, "pct_diff": 1.0, "ratio": 2.0})]
    card = w.build(runs)
    assert len(card.kpi_cards) == CAP_KPI
    # L4: the cards over the cap all come from ONE run: one overflow table for that run_id
    # (was one duplicate table per overflowing card).
    assert (1 + 1 + len(ops)) > CAP_KPI
    assert w.names_of(card.overflow_tables) == ["s"]


@pytest.mark.parametrize("shape", ["multi_dim_matrix", "value_list"])
def test_matrix_and_value_list_are_tables(name, shape):
    card = w.build([w.shaped(name, "t", shape, dims=[w.W[name].dims[0], w.W[name].dims[1]])])
    assert card.charts == [] and card.kpi_cards == []
    assert w.names_of(card.tables) == ["t"]
    assert card.tables[0].columns


@pytest.mark.parametrize("shape", ["empty", "diagnostic"])
def test_empty_and_diagnostic_have_no_chart(name, shape):
    card = w.build([w.shaped(name, "e", shape)])
    assert card.charts == [] and card.kpi_cards == []
    assert card.tables == [] and card.overflow_tables == []


# ---------- raw_id (spec 10, 14.4 #15) ----------
def test_raw_id_label_keeps_leading_zeros_and_no_separators(name):
    f = w.visuals().format_label
    assert f("000123", "raw_id") == "000123"
    assert f("0012345678", "raw_id") == "0012345678"
    assert f(1234567, "raw_id") == "1234567"


# ---------- code-built titles and subtitles (spec 8.5) ----------
def test_title_holds_label_and_unit(name):
    card = w.build([w.shaped(name, "s", "scalar", unit=w.W[name].unit),
                    w.shaped(name, "b", "category_breakdown", unit=w.W[name].unit)])
    for v in [*card.kpi_cards, *card.charts]:
        assert f"Label of {v.measure}" in v.title
        assert w.W[name].unit in v.title

def test_chart_subtitle_is_copied_from_the_shaped_run(name):
    card = w.build([w.shaped(name, "ts", "time_series", subtitle="sub for ts"),
                    w.shaped(name, "b", "category_breakdown", subtitle="sub for b")])
    assert {c.run_ids[0]: c.subtitle for c in card.charts} == {"ts": "sub for ts", "b": "sub for b"}


def test_kpi_subtitle_is_copied_from_the_shaped_run(name):
    card = w.build([w.shaped(name, "s", "scalar", subtitle="sub for s")])
    assert card.kpi_cards[0].subtitle == "sub for s"


# ---------- cross-view, against a B7 Dispatch (spec 7A.3, 10; plan Q2) ----------
def _dispatch(case, **kw):
    from phase_b.flow.b7_validate import Dispatch
    return Dispatch(case=case, **kw)


def _side(name, rid, shape, side, **kw):
    w_ = w.W[name]
    m = w_.measures[0] if side == 0 else w_.measures_b[0]
    view = w_.view if side == 0 else w_.view_b
    unit = kw.pop("unit", w_.unit)
    d = kw.pop("dims", None)
    purpose = kw.pop("purpose", "cross_view_side")
    if d is None and shape not in ("scalar", "time_series"):
        d = [w_.dims[0] if side == 0 else w_.dims_b[0]]
    return w.shaped(name, rid, shape, measure=m, view=view, dims=d, unit=unit,
                    purpose=purpose, **kw)


def test_cross_view_case1_kpi_cards_for_sides_and_derived_ops(name):
    a = _side(name, "a", "scalar", 0, derived={"diff": 4.0, "pct_diff": 0.5})
    b = _side(name, "b", "scalar", 1)
    card = w.build([a, b], dispatch=_dispatch(1))
    assert card.charts == []
    assert len(card.kpi_cards) == 2 + 2 <= CAP_KPI
    assert {r for k in card.kpi_cards for r in k.run_ids} >= {"a", "b"}


def test_cross_view_case1_derived_label_shown_never_infinity(name):
    a = _side(name, "a", "scalar", 0, derived={"pct_diff": None},
              labels={"pct_diff": "sign change"})
    b = _side(name, "b", "scalar", 1)
    card = w.build([a, b], dispatch=_dispatch(1))
    assert "sign change" in w.all_text(card)
    assert "inf" not in w.all_text(card).lower()


def test_cross_view_case2_same_unit_is_one_multi_series_line(name):
    a = _side(name, "a", "time_series", 0, grain="month")
    b = _side(name, "b", "time_series", 1, grain="month")
    card = w.build([a, b], dispatch=_dispatch(2, shared_keys=("shared_time",)))
    assert len(card.charts) == 1
    c = card.charts[0]
    assert c.kind == "line" and sorted(c.run_ids) == ["a", "b"] and len(c.series) == 2


def test_cross_view_case2_same_unit_breakdown_is_grouped_bar(name):
    a = _side(name, "a", "category_breakdown", 0, dims=[w.W[name].dims[0]])
    b = _side(name, "b", "category_breakdown", 1, dims=[w.W[name].dims[0]])
    card = w.build([a, b], dispatch=_dispatch(2, shared_keys=("shared_dim",)))
    assert len(card.charts) == 1
    assert card.charts[0].kind == "bar_grouped" and len(card.charts[0].series) == 2


def test_cross_view_case2_different_units_never_share_an_axis(name):
    a = _side(name, "a", "time_series", 0, grain="month", unit=w.W[name].unit)
    b = _side(name, "b", "time_series", 1, grain="month", unit=w.W[name].unit_b)
    card = w.build([a, b], dispatch=_dispatch(2, shared_keys=("shared_time",)))
    assert len(card.charts) == 2
    assert all(len(c.run_ids) == 1 for c in card.charts)
    assert {c.run_ids[0] for c in card.charts} == {"a", "b"}


def test_cross_view_case3_separate_breakdowns_plus_total_kpi_cards(name):
    a = _side(name, "a", "category_breakdown", 0)
    b = _side(name, "b", "category_breakdown", 1)
    ta = _side(name, "ta", "scalar", 0, purpose="scalar_total", derived={"ratio": 2.0})
    tb = _side(name, "tb", "scalar", 1, purpose="scalar_total")
    card = w.build([a, b, ta, tb], dispatch=_dispatch(3))
    assert sorted(w.chart_run_ids(card)) == ["a", "b"]
    assert all(c.kind == "bar_h" and len(c.run_ids) == 1 for c in card.charts)
    assert len(card.kpi_cards) == 2 + 1 <= CAP_KPI
    assert {r for k in card.kpi_cards for r in k.run_ids} >= {"ta", "tb"}


def test_cross_view_case3_total_from_grand_total_still_a_kpi_card(name):
    m = w.W[name].measures[0]
    a = _side(name, "a", "category_breakdown", 0, truncated=True, grand_total={m: 500.0})
    b = _side(name, "b", "category_breakdown", 1)
    card = w.build([a, b], dispatch=_dispatch(3))
    assert len(card.charts) == 2
    assert any("a" in k.run_ids for k in card.kpi_cards)      # the SQL grand total, not a sum


def test_cross_view_case2_merged_chart_one_subtitle_when_equal(name):
    a = _side(name, "a", "time_series", 0, grain="month", subtitle="same sub")
    b = _side(name, "b", "time_series", 1, grain="month", subtitle="same sub")
    card = w.build([a, b], dispatch=_dispatch(2, shared_keys=("shared_time",)))
    assert card.charts[0].subtitle == "same sub"


def test_cross_view_case2_merged_chart_joins_different_subtitles(name):
    a = _side(name, "a", "time_series", 0, grain="month", subtitle="sub of a")
    b = _side(name, "b", "time_series", 1, grain="month", subtitle="sub of b")
    card = w.build([a, b], dispatch=_dispatch(2, shared_keys=("shared_time",)))
    sub = card.charts[0].subtitle
    assert "sub of a" in sub and "sub of b" in sub and sub.count("sub of a") == 1


def test_cross_view_case1_one_side_policy_denied_gives_no_derived_card(name):
    a = _side(name, "a", "scalar", 0, derived={"diff": 4.0, "pct_diff": 0.5})
    card = w.build([a, w.denied(name, "b")], dispatch=_dispatch(1))
    assert len(card.kpi_cards) == 1
    assert card.kpi_cards[0].run_ids == ["a"]
    assert card.charts == []


def test_cross_view_case3_no_grand_total_and_no_scalar_total_gives_no_total_card(name):
    a = _side(name, "a", "category_breakdown", 0)
    b = _side(name, "b", "category_breakdown", 1)
    card = w.build([a, b], dispatch=_dispatch(3))
    assert sorted(w.chart_run_ids(card)) == ["a", "b"]
    assert card.kpi_cards == []


# =============== Opus review fixes (M7, L4, duplicates) ===============
def test_m7_case2_different_grain_is_not_merged(name):
    a = _side(name, "a", "time_series", 0, grain="month")
    b = _side(name, "b", "time_series", 1, grain="week")
    card = w.build([a, b], dispatch=_dispatch(2, shared_keys=("shared_time",)))
    assert len(card.charts) == 2 and all(len(c.run_ids) == 1 for c in card.charts)


def test_m7_case2_different_dimension_is_not_merged(name):
    a = _side(name, "a", "category_breakdown", 0, dims=[w.W[name].dims[0]])
    b = _side(name, "b", "category_breakdown", 1, dims=[w.W[name].dims[1]])
    card = w.build([a, b], dispatch=_dispatch(2, shared_keys=("shared_dim",)))
    assert len(card.charts) == 2 and all(len(c.run_ids) == 1 for c in card.charts)


def test_m7_case2_same_unit_dimension_and_grain_still_merges(name):
    a = _side(name, "a", "category_breakdown", 0, dims=[w.W[name].dims[0]])
    b = _side(name, "b", "category_breakdown", 1, dims=[w.W[name].dims[0]])
    c = _side(name, "c", "category_breakdown", 1, dims=[w.W[name].dims[1]])
    card = w.build([a, b, c], dispatch=_dispatch(2, shared_keys=("shared_dim",)))
    merged = [x for x in card.charts if len(x.run_ids) > 1]
    assert len(merged) == 1 and sorted(merged[0].run_ids) == ["a", "b"]


def test_l4_format_label_raw_id_never_adds_separators(name):
    f = w.visuals().format_label
    assert f(1234567.0, "raw_id") == str(1234567.0)       # non-str: str() unchanged
    assert "," not in f(1234567, "raw_id") and " " not in f(1234567, "raw_id")
    assert f("000123", "raw_id") == "000123" and f(None, "raw_id") == ""


def test_l4_merge_case2_has_no_limits_parameter():
    import inspect
    assert list(inspect.signature(w.visuals()._merge_case2).parameters) == ["group"]


def test_l4_scalar_compare_overflow_has_one_table_per_run_id(name):
    m = w.W[name].measures[0]
    ops = ["diff", "abs_diff", "pct_diff", "ratio"]
    card = w.build([w.shaped(name, "s", "scalar", compare=w.cmp_prev(ops=ops),
                             rows=[{m: 120.0, w.baseline_col(m): 60.0}],
                             derived={"diff": 60.0, "abs_diff": 60.0, "pct_diff": 1.0,
                                      "ratio": 2.0})])
    assert len(card.kpi_cards) == CAP_KPI
    ids = w.names_of(card.overflow_tables)
    assert ids == ["s"] and len(ids) == len(set(ids))


def test_duplicates_visuals_uses_the_b10_key_helpers():
    from phase_b.flow import b10_shape
    v = w.visuals()
    assert v.derived_key is b10_shape.derived_key and v.baseline_col is b10_shape.baseline_col
    assert v.split_derived_key is b10_shape.split_derived_key

# Exercise visuals with actual B10 / real-calc output, rather than invented shaped values.
@pytest.mark.parametrize("current,baseline,mode,label", [
    (5.0, 0.0, "suppress", "NEW_BASELINE_ZERO"),
    (-3.0, 5.0, "suppress", "SIGN_CHANGE"),
    (-1.0, -2.0, "abs_denominator", "ABS_DENOMINATOR"),
])
def test_real_calc_labels_reach_visuals(name, current, baseline, mode, label):
    from phase_b.contracts.ir import Compare
    from phase_b.engine import calc
    from phase_b.flow.b10_shape import Shaper
    from tests.fixtures import world4d_shape as ws

    ctx = ws.ctx(name, None, ws.m_negative_baseline(mode))
    m = ws.measure(name)
    ir = ws.make_ir(name, compare=Compare(kind="previous_period", ops=["pct_diff"]))
    rows = [{m: current, w.baseline_col(m): baseline}]
    source = ws.FakeEngineSource(rows=rows)
    source.bind(ctx)
    shaped = Shaper(ctx, source).shape(ws.run_for(ir, rows), ws.resolved_of(ir))
    card = w.build([shaped])
    assert getattr(calc, label) in w.all_text(card)
    assert "inf" not in w.all_text(card).lower()
    assert "nan" not in w.all_text(card).lower()
    assert len(card.kpi_cards) == 3 and card.charts == []


def test_real_calc_partial_flags_reach_line_chart_without_future_flags(name):
    from datetime import date
    from phase_b.flow.b10_shape import Shaper
    from tests.fixtures import world4d_shape as ws

    ctx = ws.ctx(name)
    m, k = ws.measure(name), ws.time_key(name)
    ir = ws.make_ir(name, time=ws.abs_time(date(2025, 1, 1), date(2025, 9, 1)),
                    time_grain="month")
    rows = [{k: "2025-01-01", m: 7.0}]
    source = ws.FakeEngineSource(rows=rows)
    source.bind(ctx)
    shaped = Shaper(ctx, source).shape(ws.run_for(ir, rows), ws.resolved_of(ir))
    card = w.build([shaped])
    assert len(card.charts) == 1 and card.charts[0].kind == "line"
    assert card.charts[0].partial_buckets == ["2025-05-01"]
    assert card.charts[0].partial_buckets == shaped.run.rows_meta.partial_period_buckets
