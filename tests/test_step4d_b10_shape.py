"""Step 4d B10 tests on two synthetic worlds, using a recording real-calc delegate.
Engine statements remain fakes. Output checks exercise real calculation rules.
"""
from __future__ import annotations

import dataclasses
import importlib
import math
from datetime import date, datetime, timezone

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import Compare, Filter, Rank, Share, TimeRange
from phase_b.engine import calc as real_calc
from phase_b.flow.b6_resolve import ResolvedCompare, ResolvedRange
from phase_b.index import policy
from tests.fixtures import world4d_shape as w
from tests.fixtures.fake_calc import Derived, SpyCalc, GapFill, ShareRow
from tests.fixtures.world4d_keys import baseline_col, derived_key

LIMIT = LIMITS.max_total_warehouse_statements_per_turn
CAP = "statement_cap_exceeded"


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def b10():
    return importlib.import_module("phase_b.flow.b10_shape")


def make_shaper(name, *, calc=None, index=None, role=None, limits=None, mutations=(), source=None,
                **source_kw):
    mod = b10()
    ctx = w.ctx(name, role, *mutations)
    source = source or w.FakeEngineSource(**source_kw)
    source.bind(ctx)
    calc = calc or SpyCalc()
    kw = {"index": index}
    if limits is not None:
        kw["limits"] = limits
    return mod.Shaper(ctx, source, calc, **kw), source, calc, ctx


def shape(name, ir, rows, *, calc=None, grand_total=None, unfiltered_total=None, used=0,
          index=None, role=None, limits=None, has_rows=True, mutations=(), run_kw=None,
          resolved=None, asked_for=False, live_values=None):
    """Returns (ShapedRun, source, calc, ctx). `used`: statements already used this turn."""
    shaper, source, calc, ctx = make_shaper(
        name, calc=calc, index=index, role=role, limits=limits, mutations=mutations, rows=rows,
        grand_total=grand_total, unfiltered_total=unfiltered_total, has_rows=has_rows,
        prior=used, live_values=live_values)
    run = w.run_for(ir, rows, **(run_kw or {}))
    out = shaper.shape(run, resolved or w.resolved_of(ir), asked_for=asked_for)
    return out, source, calc, ctx


def _row(name, value=10.0, **extra):
    return {w.measure(name): value, **extra}


def _cat_rows(name, n=3):
    return [{w.dim_of(name): f"c{i}", w.measure(name): float(10 * (n - i))} for i in range(n)]


# =============== ShapedRun (shared with visuals.py) ===============
def test_shapedrun_is_a_frozen_dataclass_with_the_documented_fields(name):
    sr = b10().ShapedRun
    assert dataclasses.is_dataclass(sr)
    fields = {f.name: f for f in dataclasses.fields(sr)}
    assert list(fields) == ["run", "rows", "subtitle", "measure_label", "unit", "dimension_label",
                            "display_formats", "asked_for", "suggestions", "message", "narrate",
                            "notices", "aux_runs", "no_data_buckets", "columns",
                            "measure_labels"]      # Q13, v1.1 NAM, CMP-3: appended with a default
    out, *_ = shape(name, w.make_ir(name), [_row(name)])
    assert out.display_formats == {} and out.asked_for is False and out.suggestions == []
    assert out.message is None and out.narrate is True and out.notices == []
    assert out.aux_runs == [] and isinstance(out.measure_label, str) and out.measure_label
    with pytest.raises(dataclasses.FrozenInstanceError):
        out.subtitle = "changed"


def test_asked_for_is_passed_through(name):
    out, *_ = shape(name, w.make_ir(name), [_row(name)], asked_for=True)
    assert out.asked_for is True


# =============== shape from the IR (spec 8.3, 10; plan Q3) ===============
def test_scalar_shape(name):
    out, *_ = shape(name, w.make_ir(name), [_row(name)])
    assert out.run.shape == "scalar" and out.run.status == "ok" and out.narrate is True


def test_one_dimension_is_category_breakdown(name):
    ir = w.make_ir(name, dimensions=[w.dim_of(name)])
    out, *_ = shape(name, ir, _cat_rows(name))
    assert out.run.shape == "category_breakdown"


def test_two_dimensions_is_matrix(name):
    ir = w.make_ir(name, dimensions=[w.dim_of(name), w.W[name].other_dim])
    rows = [{w.dim_of(name): "a", w.W[name].other_dim: "b", w.measure(name): 1.0}]
    out, *_ = shape(name, ir, rows)
    assert out.run.shape == "multi_dim_matrix"


def test_time_grain_is_time_series(name):
    ir = w.make_ir(name, time=w.abs_time(), time_grain="month")
    rows = [{w.time_key(name): "2025-01-01", w.measure(name): 1.0}]
    out, *_ = shape(name, ir, rows)
    assert out.run.shape == "time_series"


def test_rank_is_ranking(name):
    ir = w.make_ir(name, dimensions=[w.dim_of(name)], rank=Rank(by=w.measure(name), n=3))
    out, *_ = shape(name, ir, _cat_rows(name))
    assert out.run.shape == "ranking"


def test_share_is_share_of_total(name):
    ir = w.make_ir(name, dimensions=[w.dim_of(name)],
                   share=Share(measure=w.measure(name), by=w.dim_of(name)))
    out, *_ = shape(name, ir, _cat_rows(name), grand_total={w.measure(name): 60.0})
    assert out.run.shape == "share_of_total"


def test_share_wins_over_rank_and_dimension(name):
    ir = w.make_ir(name, dimensions=[w.dim_of(name)], rank=Rank(by=w.measure(name), n=3),
                   share=Share(measure=w.measure(name), by=w.dim_of(name)))
    out, *_ = shape(name, ir, _cat_rows(name), grand_total={w.measure(name): 60.0})
    assert out.run.shape == "share_of_total"


def test_shape_comes_from_ir_not_from_purpose(name):
    ir = w.make_ir(name, dimensions=[w.dim_of(name)])
    out, *_ = shape(name, ir, _cat_rows(name), run_kw={"purpose": "headline_kpi"})
    assert out.run.shape == "category_breakdown"


def test_compare_over_time_is_time_series(name):
    m = w.measure(name)
    ir = w.make_ir(name, time=w.abs_time(), time_grain="month",
                   compare=Compare(kind="previous_period", ops=["pct_diff"]))
    rows = [{w.time_key(name): "2025-01-01", m: 1.0, baseline_col(m): 2.0}]
    out, *_ = shape(name, ir, rows)
    assert out.run.shape == "time_series"


def test_compare_on_breakdown_is_category_breakdown(name):
    m = w.measure(name)
    ir = w.make_ir(name, dimensions=[w.dim_of(name)],
                   compare=Compare(kind="previous_period", ops=["diff"]))
    rows = [{w.dim_of(name): "a", m: 1.0, baseline_col(m): 2.0}]
    out, *_ = shape(name, ir, rows)
    assert out.run.shape == "category_breakdown"


def test_scalar_compare_is_scalar(name):
    m = w.measure(name)
    ir = w.make_ir(name, compare=Compare(kind="previous_period", ops=["diff"]))
    out, *_ = shape(name, ir, [_row(name, 5.0, **{baseline_col(m): 4.0})])
    assert out.run.shape == "scalar"


def test_rows_pass_through_unchanged_without_calc(name):
    ir = w.make_ir(name, dimensions=[w.dim_of(name)])
    rows = _cat_rows(name)
    out, _, calc, _ = shape(name, ir, rows)
    assert out.rows == rows and calc.calls == []


# =============== derived metrics: B10 calls calc (spec 12.3) ===============
def _cmp_ir(name, *ops, **kw):
    return w.make_ir(name, compare=Compare(kind="previous_period", ops=list(ops)), **kw)


def _cmp_rows(name, cur, base):
    return [{w.measure(name): cur, baseline_col(w.measure(name)): base}]


def _key(name, op):
    return derived_key(op, w.measure(name))


def test_derived_calls_calc_once_per_op(name):
    out, _, calc, _ = shape(name, _cmp_ir(name, "diff", "pct_diff", "ratio"),
                            _cmp_rows(name, 12.0, 10.0))
    calls = calc.calls_of("apply_op")
    assert [c.args for c in calls] == [(op, 12.0, 10.0) for op in ("diff", "pct_diff", "ratio")]
    assert set(out.run.derived_metrics) == {_key(name, o) for o in ("diff", "pct_diff", "ratio")}


def test_derived_passes_negative_baseline_mode_default(name):
    _, _, calc, _ = shape(name, _cmp_ir(name, "pct_diff"), _cmp_rows(name, 1.0, 2.0))
    assert calc.calls_of("apply_op")[0].kwargs["negative_baseline_mode"] == "suppress"


def test_derived_passes_negative_baseline_mode_of_the_measure(name):
    """The measure's `negative_baseline_mode` (manifest) reaches calc.apply_op."""
    _, _, calc, _ = shape(name, _cmp_ir(name, "pct_diff"), _cmp_rows(name, -1.0, -2.0),
                          mutations=[w.m_negative_baseline("abs_denominator")])
    assert calc.calls_of("apply_op")[0].kwargs["negative_baseline_mode"] == "abs_denominator"


def test_derived_normal_value(name):
    out, *_ = shape(name, _cmp_ir(name, "pct_diff"), _cmp_rows(name, 12.0, 10.0))
    assert out.run.derived_metrics[_key(name, "pct_diff")] == pytest.approx(0.2)
    assert _key(name, "pct_diff") not in out.run.derived_labels


def test_derived_baseline_zero_is_none_and_labelled(name):
    out, *_ = shape(name, _cmp_ir(name, "pct_diff"), _cmp_rows(name, 5.0, 0.0))
    k = _key(name, "pct_diff")
    assert out.run.derived_metrics[k] is None
    assert out.run.derived_labels[k] == "new (baseline was 0)"


def test_derived_ratio_baseline_zero_is_none_without_new_label(name):
    """Spec 12.3: the 'new (baseline was 0)' label belongs to pct_diff only."""
    out, *_ = shape(name, _cmp_ir(name, "ratio"), _cmp_rows(name, 5.0, 0.0))
    k = _key(name, "ratio")
    assert out.run.derived_metrics[k] is None and k not in out.run.derived_labels


def test_derived_negative_baseline_is_none_sign_change(name):
    out, *_ = shape(name, _cmp_ir(name, "pct_diff"), _cmp_rows(name, -3.0, -5.0))
    k = _key(name, "pct_diff")
    assert out.run.derived_metrics[k] is None and out.run.derived_labels[k] == "sign change"


def test_derived_sign_change_is_none_sign_change(name):
    out, *_ = shape(name, _cmp_ir(name, "pct_diff"), _cmp_rows(name, -3.0, 5.0))
    k = _key(name, "pct_diff")
    assert out.run.derived_metrics[k] is None and out.run.derived_labels[k] == "sign change"


def test_derived_never_infinite_or_nan(name):
    out, *_ = shape(name, _cmp_ir(name, "pct_diff", "ratio"), _cmp_rows(name, 5.0, 0.0))
    for v in out.run.derived_metrics.values():
        assert v is None or math.isfinite(v)


def test_derived_results_pass_through_unchanged(name):
    calc = SpyCalc({"apply_op": lambda result: Derived(123.5, "sentinel_label")})
    out, *_ = shape(name, _cmp_ir(name, "pct_diff"), _cmp_rows(name, 5.0, 0.0), calc=calc)
    k = _key(name, "pct_diff")
    assert out.run.derived_metrics[k] == 123.5 and out.run.derived_labels[k] == "sentinel_label"


def test_no_compare_no_derived_calls(name):
    out, _, calc, _ = shape(name, w.make_ir(name), [_row(name)])
    assert calc.calls_of("apply_op") == [] and out.run.derived_metrics == {}


# =============== share before Top N, remainder row (spec 12.2) ===============
def _share_ir(name, **kw):
    return w.make_ir(name, dimensions=[w.dim_of(name)], rank=Rank(by=w.measure(name), n=3),
                     share=Share(measure=w.measure(name), by=w.dim_of(name), **kw))


def test_share_uses_full_total_not_sum_of_top_n(name):
    m = w.measure(name)
    rows = _cat_rows(name)                                  # 30 + 20 + 10 = 60
    out, _, calc, _ = shape(name, _share_ir(name), rows, grand_total={m: 100.0},
                            run_kw={"truncated": True})
    c = calc.calls_of("share_top_n")[0]
    assert c.args == ([(r[w.dim_of(name)], r[m]) for r in rows], 100.0, 3)
    assert c.kwargs["truncated"] is True
    # calc.py: no dropped input rows means no inferred remainder.
    assert len(out.rows) == 3
    assert [r["share"] for r in out.rows] == pytest.approx([0.3, 0.2, 0.1])


# owner Q4 / Q5: share + rank on a NOT truncated run, no SQL grand total: the denominator is
# still the FULL engine total (one counted grand-total statement), never the sum of the Top N.
def test_share_rank_not_truncated_uses_one_counted_grand_total_statement(name):
    m = w.measure(name)
    out, source, calc, _ = shape(name, _share_ir(name), _cat_rows(name),
                                 grand_total={m: 100.0}, run_kw={"truncated": False})
    assert source.calls.count("grand_total") == 1 and source.statements == 1
    assert source.scopes == ["filtered"]
    assert calc.calls_of("share_top_n")[0].args[1] == 100.0       # not 60.0
    assert len(out.rows) == 3 and out.rows[-1][m] == 10.0
    assert [r.purpose for r in out.aux_runs] == ["grand_total"]            # owner Q11 (provisional)
    assert out.aux_runs[0].statements == 1


# owner Q5: share_scope="unfiltered" -> the denominator is the UNFILTERED-scope total.
def test_share_scope_unfiltered_uses_unfiltered_scope_total(name):
    m = w.measure(name)
    _, source, calc, _ = shape(name, _share_ir(name, share_scope="unfiltered"), _cat_rows(name),
                               grand_total={m: 100.0}, unfiltered_total={m: 500.0})
    assert source.scopes == ["unfiltered"] and source.statements == 1
    assert calc.calls_of("share_top_n")[0].args[1] == 500.0


def test_share_scope_unfiltered_ignores_sql_grand_total_of_the_filtered_scope(name):
    m = w.measure(name)
    _, source, calc, _ = shape(name, _share_ir(name, share_scope="unfiltered"), _cat_rows(name),
                               unfiltered_total={m: 500.0},
                               run_kw={"grand_total": {m: 80.0}})
    assert source.scopes == ["unfiltered"]
    assert calc.calls_of("share_top_n")[0].args[1] == 500.0


def test_share_remainder_label_and_flag_passed(name):
    _, _, calc, _ = shape(name, _share_ir(name), _cat_rows(name),
                          grand_total={w.measure(name): 100.0}, run_kw={"truncated": True})
    kw = calc.calls_of("share_top_n")[0].kwargs
    # each fixture's manifest label: alpha keeps the S1 default, beta sets its own
    assert kw["remainder_label"] == {"alpha": "Others", "beta": "rest_b"}[name]
    assert kw["remainder_row"] is True


def test_share_remainder_label_comes_from_the_manifest_locale(name):
    m = w.measure(name)
    out, _, calc, _ = shape(name, _share_ir(name), _cat_rows(name, 4), grand_total={m: 100.0},
                            run_kw={"truncated": False},
                            mutations=[w.m_remainder_label("Rest of all")])
    assert calc.calls_of("share_top_n")[0].kwargs["remainder_label"] == "Rest of all"
    assert out.rows[-1][w.dim_of(name)] == "Rest of all"


def test_share_remainder_row_off(name):
    _, _, calc, _ = shape(name, _share_ir(name, remainder_row=False), _cat_rows(name),
                          grand_total={w.measure(name): 100.0}, run_kw={"truncated": True})
    assert calc.calls_of("share_top_n")[0].kwargs["remainder_row"] is False


def test_share_denominator_from_sql_grand_total_already_on_run(name):
    m = w.measure(name)
    out, source, calc, _ = shape(name, _share_ir(name), _cat_rows(name),
                                 run_kw={"truncated": True, "grand_total": {m: 80.0}})
    assert source.statements == 0
    assert calc.calls_of("share_top_n")[0].args[1] == 80.0


def test_share_rows_pass_through_unchanged(name):
    sentinel = [ShareRow("sentinel", 123.5, 0.875)]
    calc = SpyCalc({"share_top_n": lambda result: sentinel})
    out, *_ = shape(name, _share_ir(name), _cat_rows(name), calc=calc,
                    grand_total={w.measure(name): 100.0}, run_kw={"truncated": True})
    assert out.rows == [{w.dim_of(name): "sentinel", w.measure(name): 123.5, "share": 0.875}]


# =============== gap fill and partial periods (spec 12.4) ===============
def _ts_ir(name, measure_id=None):
    return w.make_ir(name, measures=[measure_id or w.measure(name)], time=w.abs_time(),
                     time_grain="month")


def _ts_rows(name, m):
    k = w.time_key(name)
    return [{k: "2025-01-01", m: 5.0}, {k: "2025-02-01", m: 6.0},
            {k: "2025-04-01", m: 7.0}, {k: "2025-05-01", m: 1.0}]


def test_gap_fill_additive_is_zero(name):
    m = w.measure(name)
    out, _, calc, _ = shape(name, _ts_ir(name), _ts_rows(name, m))
    c = calc.calls_of("gap_fill")[0]
    assert c.kwargs["additivity"] == "additive"
    assert c.args[1:] == (w.START, w.END, "month")
    assert c.args[0] == [(date.fromisoformat(r[w.time_key(name)]), r[m])
                         for r in _ts_rows(name, m)]
    assert out.run.rows_meta.gap_filled_buckets == ["2025-03-01"]
    march = next(r for r in out.rows if r[w.time_key(name)] == "2025-03-01")
    assert march[m] == 0 and march[m] is not None


@pytest.mark.parametrize("cut", ["row_limit", "own_limit"])
def test_a_trend_cut_by_a_limit_is_not_filled(name, cut):
    """A month without a row may be one that the limit removed: 0 would be false."""
    m = w.measure(name)
    ir = _ts_ir(name) if cut == "row_limit" else _ts_ir(name).model_copy(update={"limit": 4})
    out, _, calc, _ = shape(name, ir, _ts_rows(name, m), run_kw={"truncated": cut == "row_limit"})
    assert calc.calls_of("gap_fill") == [] and len(out.rows) == 4 and all(r[m] for r in out.rows)


def test_gap_fill_range_comes_from_the_resolved_ir_not_the_ir(name):
    """A relative IR range: the resolved dates reach calc."""
    m = w.measure(name)
    ir = w.make_ir(name, time=TimeRange(kind="relative", unit="month", n=4, anchor="completed"),
                   measures=[m], time_grain="month")
    resolved = w.resolved_of(ir, time=ResolvedRange(date(2025, 2, 1), date(2025, 6, 1), "ir"))
    _, _, calc, _ = shape(name, ir, _ts_rows(name, m)[1:], resolved=resolved)
    c = calc.calls_of("gap_fill")[0]
    assert c.args[1:3] == (date(2025, 2, 1), date(2025, 6, 1))


def test_gap_fill_ratio_is_null(name):
    m = w.W[name].non_additive
    out, _, calc, _ = shape(name, _ts_ir(name, m), _ts_rows(name, m))
    assert calc.calls_of("gap_fill")[0].kwargs["additivity"] == "non_additive"
    march = next(r for r in out.rows if r[w.time_key(name)] == "2025-03-01")
    assert march[m] is None


def test_gap_fill_semi_additive_is_null(name):
    from tests.fixtures import world4b_validate as wv
    m = w.W[name].measure_2
    _, _, calc, _ = shape(name, _ts_ir(name, m), _ts_rows(name, m),
                          mutations=[lambda d, n: wv.v_semi_additive(d, m, "last")])
    assert calc.calls_of("gap_fill")[0].kwargs["additivity"] == "semi_additive"


# owner Q10 (19 Dec 2026): partial periods are judged against data_as_of when it is known,
# else against the turn's today (ResolvedIR.today, tenant tz).
def test_partial_period_as_of_is_data_as_of_when_known(name):
    m = w.measure(name)
    out, _, calc, _ = shape(name, _ts_ir(name), _ts_rows(name, m))
    c = calc.calls_of("partial_periods")[0]
    assert c.args[1] == "month"
    # M5: calc gets a tenant-local DATE (data_as_of converted to the resolved tz), not a datetime
    assert c.args[2] == w.AS_OF.date() and w.AS_OF.date() != w.TODAY
    assert type(c.args[2]) is date
    assert out.run.rows_meta.partial_period_buckets == ["2025-05-01"]


def test_partial_period_as_of_is_today_when_data_as_of_unknown(name):
    m = w.measure(name)
    out, _, calc, _ = shape(name, _ts_ir(name), _ts_rows(name, m), run_kw={"data_as_of": None})
    assert calc.calls_of("partial_periods")[0].args[2] == w.TODAY
    assert type(calc.calls_of("partial_periods")[0].args[2]) is date


def test_data_loaded_to_yesterday_makes_the_current_bucket_partial(name):
    """Today is 10 June; data is loaded to 9 June: the June bucket is partial, May is closed."""
    m = w.measure(name)
    ir = _ts_ir(name)
    rows = _ts_rows(name, m) + [{w.time_key(name): "2025-06-01", m: 2.0}]
    resolved = w.resolved_of(ir, today=date(2025, 6, 10),
                             time=ResolvedRange(date(2025, 1, 1), date(2025, 7, 1), "ir"))
    loaded = datetime(2025, 6, 9, 23, 0, tzinfo=timezone.utc)
    out, _, calc, _ = shape(name, ir, rows, resolved=resolved, run_kw={"data_as_of": loaded})
    assert calc.calls_of("partial_periods")[0].args[2] == loaded.date()
    assert out.run.rows_meta.partial_period_buckets == ["2025-06-01"]


def test_partial_period_as_of_uses_the_tenant_local_date_near_midnight(name):
    """M5: 31 May 23:30 UTC is already 1 June in a tz ahead of UTC: the June bucket is partial."""
    m = w.measure(name)
    ir = _ts_ir(name)
    rows = _ts_rows(name, m) + [{w.time_key(name): "2025-06-01", m: 2.0}]
    resolved = w.resolved_of(ir, time=ResolvedRange(date(2025, 1, 1), date(2025, 7, 1), "ir"))
    resolved = dataclasses.replace(resolved, tz="Asia/Kolkata")
    late = datetime(2025, 5, 31, 23, 30, tzinfo=timezone.utc)
    out, _, calc, _ = shape(name, ir, rows, resolved=resolved, run_kw={"data_as_of": late})
    assert calc.calls_of("partial_periods")[0].args[2] == date(2025, 6, 1)
    assert "2025-06-01" in out.run.rows_meta.partial_period_buckets


def test_partial_period_as_of_in_a_tz_behind_utc(name):
    m = w.measure(name)
    ir = _ts_ir(name)
    resolved = dataclasses.replace(w.resolved_of(ir), tz="America/Los_Angeles")
    early = datetime(2025, 5, 1, 3, 0, tzinfo=timezone.utc)          # still 30 April in LA
    _, _, calc, _ = shape(name, ir, _ts_rows(name, m), resolved=resolved,
                          run_kw={"data_as_of": early})
    assert calc.calls_of("partial_periods")[0].args[2] == date(2025, 4, 30)


def test_only_the_bucket_containing_as_of_is_partial(name):
    """Real calc flags the current bucket only; owner Q13: buckets after data_as_of are not filled."""
    m = w.measure(name)
    ir = _ts_ir(name)
    resolved = w.resolved_of(ir, time=ResolvedRange(date(2025, 1, 1), date(2025, 9, 1), "ir"))
    out, *_ = shape(name, ir, _ts_rows(name, m), resolved=resolved)      # as_of 15 May
    assert out.run.rows_meta.partial_period_buckets == ["2025-05-01"]
    assert out.run.rows_meta.gap_filled_buckets == ["2025-03-01"]


def test_gap_and_partial_results_pass_through_unchanged(name):
    m = w.measure(name)
    sentinel_rows = [(date(2025, 3, 1), 9.0)]
    calc = SpyCalc({"gap_fill": lambda result: GapFill(sentinel_rows, ["g1", "g2"]),
                    "partial_periods": lambda result: ["p1"]})
    out, *_ = shape(name, _ts_ir(name), _ts_rows(name, m), calc=calc)
    assert out.rows == [{w.time_key(name): "2025-03-01", m: 9.0}]
    assert out.run.rows_meta.gap_filled_buckets == ["g1", "g2"]
    assert out.run.rows_meta.partial_period_buckets == ["p1"]


def test_no_time_grain_no_gap_calls(name):
    _, _, calc, _ = shape(name, w.make_ir(name), [_row(name)])
    assert calc.calls_of("gap_fill") == [] and calc.calls_of("partial_periods") == []


# =============== statement counting: the SOURCE counts and refuses (owner Q4, Q6) ===============
def _bd_ir(name):
    return w.make_ir(name, dimensions=[w.dim_of(name)])


def test_truncated_issues_exactly_one_grand_total_statement(name):
    m = w.measure(name)
    out, source, _, _ = shape(name, _bd_ir(name), _cat_rows(name), grand_total={m: 77.0},
                              run_kw={"truncated": True})
    assert source.calls.count("grand_total") == 1 and source.statements == 1
    assert out.run.rows_meta.grand_total == {m: 77.0}
    assert [r.purpose for r in out.aux_runs] == ["grand_total"]            # owner Q11 (provisional)


def test_grand_total_is_the_last_statement_allowed_by_the_cap(name):
    m = w.measure(name)
    out, source, *_ = shape(name, _bd_ir(name), _cat_rows(name), grand_total={m: 1.0},
                            used=LIMIT - 1, run_kw={"truncated": True})
    assert source.statements == LIMIT and out.run.rows_meta.grand_total == {m: 1.0}
    assert out.notices == []


def test_not_truncated_has_no_grand_total_statement(name):
    out, source, _, _ = shape(name, _bd_ir(name), _cat_rows(name))
    assert source.statements == 1 and out.run.rows_meta.grand_total is None
    assert [r.purpose for r in out.aux_runs] == ["grand_total"]


def test_truncated_with_sql_grand_total_issues_no_statement(name):
    m = w.measure(name)
    out, source, _, _ = shape(name, _bd_ir(name), _cat_rows(name),
                              run_kw={"truncated": True, "grand_total": {m: 5.0}})
    assert source.statements == 0 and out.run.rows_meta.grand_total == {m: 5.0}


# owner Q6 (provisional): at the cap the breakdown stays ok without a total and the notice
# carries the gateway code.
def test_cap_hit_breakdown_stays_ok_without_total(name):
    out, source, _, _ = shape(name, _bd_ir(name), _cat_rows(name),
                              grand_total={w.measure(name): 1.0}, used=LIMIT,
                              run_kw={"truncated": True})
    assert source.statements == LIMIT                       # the refused statement is not counted
    assert out.run.status == "ok" and out.run.rows_meta.grand_total is None
    assert out.run.rows_meta.truncated is True and out.rows == _cat_rows(name)
    assert CAP in out.notices and out.aux_runs == []


# owner Q6 (provisional): a share run without a denominator is an error, never a Top-N sum.
def test_cap_hit_share_without_denominator_is_error(name):
    out, source, calc, _ = shape(name, _share_ir(name), _cat_rows(name),
                                 grand_total={w.measure(name): 100.0}, used=LIMIT)
    assert out.run.status == "error" and out.run.error_code == CAP
    assert calc.calls_of("share_top_n") == [] and source.statements == LIMIT
    assert CAP in out.notices


def test_cap_hit_share_with_sql_grand_total_still_works(name):
    m = w.measure(name)
    out, _, calc, _ = shape(name, _share_ir(name), _cat_rows(name), used=LIMIT,
                            run_kw={"grand_total": {m: 100.0}})
    assert out.run.status == "ok" and calc.calls_of("share_top_n")[0].args[1] == 100.0


# =============== empty result: one diagnostic statement, no B12 (spec 12.1) ===============
def _empty_ir(name):
    return w.make_ir(name, dimensions=[w.dim_of(name)],
                     filters=[Filter(member=w.dim_of(name), op="eq", values=["val_zzz"])])


def test_empty_result_status_no_b12_one_diagnostic_counted(name):
    # an index that hits, so no live-lookup fallback (owner Q6) adds a statement
    out, source, _, _ = shape(name, _empty_ir(name), [], index=_index(name))
    assert out.run.status == "empty" and out.run.shape == "empty" and out.rows == []
    assert out.narrate is False and out.message
    assert source.calls.count("diagnose") == 1 and source.statements == 1
    assert [r.purpose for r in out.aux_runs] == ["diagnostic"]             # owner Q11 (provisional)


def test_empty_result_no_grand_total_statement_even_if_flagged_truncated(name):
    _, source, *_ = shape(name, _empty_ir(name), [], run_kw={"truncated": True},
                          index=_index(name))
    assert source.calls.count("grand_total") == 0 and source.statements == 1


# owner Q6 (provisional)
def test_empty_result_cap_hit_skips_diagnostic_and_suggestions(name):
    idx = _index(name)
    out, source, *_ = shape(name, _empty_ir(name), [], used=LIMIT, index=idx,
                            live_values=_live_values(name))
    assert source.statements == LIMIT                    # the refused statement is not counted
    assert out.run.status == "empty" and out.narrate is False and out.suggestions == []
    assert CAP in out.notices
    assert idx.calls == [] and source.live_calls == []


def test_zero_value_is_not_empty(name):
    out, source, *_ = shape(name, w.make_ir(name), [_row(name, 0.0)])
    assert out.run.status == "ok" and out.run.shape == "scalar" and source.statements == 0
    assert out.rows[0][w.measure(name)] == 0 and out.rows[0][w.measure(name)] is not None


def test_null_value_is_not_zero_in_a_grouped_row(name):
    ir = w.make_ir(name, dimensions=[w.dim_of(name)])
    rows = [{w.dim_of(name): "c0", w.measure(name): None}]
    out, source, *_ = shape(name, ir, rows)
    assert out.run.status == "ok" and out.run.shape == "category_breakdown" and source.statements == 0
    assert out.rows[0][w.measure(name)] is None


# owner Q7 (19 Dec 2026): an all-NULL ungrouped scalar is empty (it supersedes "a NULL scalar is ok")
def test_q7_all_null_scalar_is_empty_and_runs_the_one_diagnostic(name):
    out, source, *_ = shape(name, w.make_ir(name), [_row(name, None)], index=_index(name))
    assert out.run.status == "empty" and out.run.shape == "empty" and out.rows == []
    assert out.narrate is False and out.message
    assert source.calls.count("diagnose") == 1 and source.statements == 1
    assert [r.purpose for r in out.aux_runs] == ["diagnostic"]


def test_q7_null_scalar_with_a_time_grain_is_not_empty(name):
    ir = w.make_ir(name, time=w.abs_time(), time_grain="month")
    out, source, *_ = shape(name, ir, [_row(name, None, bucket="2025-01-01")])
    assert out.run.status == "ok" and source.calls.count("diagnose") == 0


# =============== suggestions: visible values only, similarity floor (Q5) ===============
def _index(name):
    return w.FakeValueIndex([
        w.IndexEntry("val_zzy", w.tags_visible(name), 0.8),
        w.IndexEntry("val_hidden_x", w.tags_hidden(name), 0.9),
        w.IndexEntry("val_near", w.tags_visible(name), 0.6),
    ])


def _live_values(name):
    return [w.IndexEntry("val_live_ok", w.tags_visible(name), 1.0),
            w.IndexEntry("val_live_hidden", w.tags_hidden(name), 1.0)]


def _floor(v):
    return dataclasses.replace(LIMITS, suggestion_min_similarity=v)


def test_suggestions_never_include_hidden_value(name):
    out, *_ = shape(name, _empty_ir(name), [], index=_index(name),
                    role=w.ROLE_G, limits=_floor(0.5))
    assert "val_zzy" in out.suggestions and "val_near" in out.suggestions
    assert "val_hidden_x" not in out.suggestions
    assert "val_hidden_x" not in (out.message or "")


def test_unrestricted_user_may_see_the_same_value(name):
    out, *_ = shape(name, _empty_ir(name), [], index=_index(name),
                    limits=_floor(0.5))
    assert "val_hidden_x" in out.suggestions


def test_index_called_with_policy_predicates_and_filter_term(name):
    idx = _index(name)
    _, _, _, ctx = shape(name, _empty_ir(name), [], index=idx, role=w.ROLE_G)
    call = idx.calls[0]
    assert call["dimension_id"] == w.dim_of(name) and call["term"] == "val_zzz"
    assert call["predicates"] == policy.value_predicates(ctx.manifest, ctx.user, w.dim_of(name))
    assert call["predicates"]          # a restricted role: predicates are not empty / None


def test_similarity_floor_default_is_read_from_config(name):
    idx = _index(name)
    shape(name, _empty_ir(name), [], index=idx)
    assert idx.calls[0]["min_similarity"] == LIMITS.suggestion_min_similarity


def test_similarity_floor_override_from_limits(name):
    idx = _index(name)
    out, *_ = shape(name, _empty_ir(name), [], index=idx, role=w.ROLE_G,
                    limits=_floor(0.7))
    assert idx.calls[0]["min_similarity"] == 0.7
    assert out.suggestions == ["val_zzy"]


# changed (owner, 19 Dec 2026): the diagnostic says whether rows exist without the user's filters.
# No rows without them: the time range is empty, so there is nothing to suggest and no index call.
def test_no_rows_without_the_filters_no_index_call(name):
    idx = _index(name)
    out, source, *_ = shape(name, _empty_ir(name), [], has_rows=False, index=idx,
                            live_values=_live_values(name))
    assert idx.calls == [] and source.live_calls == [] and out.suggestions == []


def test_non_empty_result_has_no_suggestions_and_no_lookup(name):
    idx = _index(name)
    out, source, *_ = shape(name, _bd_ir(name), _cat_rows(name), index=idx)
    assert idx.calls == [] and source.live_calls == [] and out.suggestions == []


# changed (owner, 19 Dec 2026): suggestions come from S2 only. No live-lookup fallback, no extra statement.
def test_no_index_gives_no_suggestions_and_no_live_lookup(name):
    out, source, *_ = shape(name, _empty_ir(name), [], index=None, role=w.ROLE_G,
                            live_values=_live_values(name))
    assert out.suggestions == [] and source.live_calls == [] and source.statements == 1


def test_index_without_a_hit_gives_no_suggestions_and_no_live_lookup(name):
    idx = w.FakeValueIndex([w.IndexEntry("val_low", w.tags_visible(name), 0.1)])
    out, source, *_ = shape(name, _empty_ir(name), [], index=idx, role=w.ROLE_G,
                            live_values=_live_values(name))
    assert len(idx.calls) == 1 and source.live_calls == []
    assert out.suggestions == [] and source.statements == 1


def test_index_hit_needs_no_live_lookup(name):
    _, source, *_ = shape(name, _empty_ir(name), [], index=_index(name),
                          role=w.ROLE_G, limits=_floor(0.5), live_values=_live_values(name))
    assert source.live_calls == [] and source.statements == 1


def test_only_the_diagnostic_statement_is_counted(name):
    _, source, *_ = shape(name, _empty_ir(name), [], index=None, live_values=_live_values(name))
    assert source.calls.count("diagnose") == 1 and source.calls.count("live_lookup") == 0
    assert source.statements == 1


# owner decision B (19 Dec 2026): the message tells which case it is; texts are module constants.
def test_rows_without_the_filters_gives_the_filters_message_and_close_values(name):
    out, source, *_ = shape(name, _empty_ir(name), [], has_rows=True, index=_index(name),
                            role=w.ROLE_G, limits=_floor(0.5))
    assert out.message.startswith(b10().FILTERS_REMOVED_ALL_ROWS)
    assert out.suggestions and "val_zzy" in out.message and source.statements == 1


def test_no_rows_without_the_filters_gives_the_time_range_message(name):
    out, source, *_ = shape(name, _empty_ir(name), [], has_rows=False, index=_index(name))
    assert out.message == b10().NO_DATA_IN_TIME_RANGE and out.suggestions == []
    assert source.statements == 1 and [r.purpose for r in out.aux_runs] == ["diagnostic"]


def test_failed_diagnostic_gives_the_generic_message_and_no_suggestions(name):
    idx = _index(name)
    out, *_ = shape(name, _empty_ir(name), [], has_rows=None, index=idx)
    assert out.message == b10().NO_ROWS_MATCHED and out.suggestions == [] and idx.calls == []


def test_suggestions_cover_in_filters_and_skip_other_operators_and_default_filters(name):
    d = w.dim_of(name)
    ir = w.make_ir(name, dimensions=[d], filters=[
        Filter(member=d, op="in", values=["val_a", "val_b"]),
        Filter(member=d, op="neq", values=["val_c"])])
    idx = _index(name)
    shape(name, ir, [], index=idx)
    assert [c["term"] for c in idx.calls] == ["val_a", "val_b"]
    locked = Filter(member=d, op="eq", values=["val_locked"])
    ir2 = w.make_ir(name, dimensions=[d], filters=[locked])
    idx2 = _index(name)
    shape(name, ir2, [], index=idx2, mutations=[w.m_locked_default(locked)],
          resolved=w.resolved_of(ir2, applied=[f"default_filter:{d}"]))
    assert idx2.calls == []                       # a default filter is not the user's filter


def test_dimension_not_in_allowed_members_no_lookup_at_all(name):
    idx = _index(name)
    out, source, _, ctx = shape(name, _empty_ir(name), [], index=idx,
                                role=w.ROLE_BLK, mutations=[w.m_role_blk],
                                live_values=_live_values(name))
    assert w.dim_of(name) not in policy.allowed_members(ctx.manifest, ctx.user)
    assert idx.calls == [] and source.live_calls == []
    assert out.suggestions == []


# =============== raw_id, subtitle from resolved dates, no connection ===============
def test_raw_id_dimension_keeps_leading_zeros_and_format_is_filled(name):
    rows = [{w.dim_of(name): "00042", w.measure(name): 1.0},
            {w.dim_of(name): "00007", w.measure(name): 2.0}]
    out, *_ = shape(name, _bd_ir(name), rows, mutations=[w.m_raw_id])
    assert [r[w.dim_of(name)] for r in out.rows] == ["00042", "00007"]
    assert all(isinstance(r[w.dim_of(name)], str) for r in out.rows)
    assert out.display_formats[w.dim_of(name)] == "raw_id"


# owner Q2 (provisional): the end date is the INCLUSIVE last day (resolved [start, end) minus 1).
def test_subtitle_has_exact_iso_dates_inclusive_end_and_data_as_of(name):
    out, *_ = shape(name, w.make_ir(name, time=w.abs_time()), [_row(name)])
    assert "2025-01-01 to 2025-05-31" in out.subtitle
    assert "2025-06-01" not in out.subtitle
    assert w.AS_OF.date().isoformat() in out.subtitle


def test_subtitle_relative_range_shows_the_resolved_dates(name):
    ir = w.make_ir(name, time=TimeRange(kind="relative", unit="quarter", n=1, anchor="completed"))
    resolved = w.resolved_of(ir, time=ResolvedRange(date(2026, 1, 1), date(2026, 4, 1), "ir"))
    out, *_ = shape(name, ir, [_row(name)], resolved=resolved)
    assert "2026-01-01 to 2026-03-31" in out.subtitle


def test_subtitle_kpi_card_has_the_resolved_dates(name):
    ir = w.make_ir(name, time=w.abs_time())
    out, *_ = shape(name, ir, [_row(name)], run_kw={"purpose": "headline_kpi"})
    assert out.run.shape == "scalar" and "2025-01-01 to 2025-05-31" in out.subtitle


def test_subtitle_compare_shows_current_and_previous_ranges_and_mode(name):
    m = w.measure(name)
    ir = w.make_ir(name, time=TimeRange(kind="relative", unit="month", n=1, anchor="completed"),
                   compare=Compare(kind="previous_period", compare_mode="full_prior_period",
                                   ops=["diff"]))
    resolved = w.resolved_of(
        ir, time=ResolvedRange(date(2025, 4, 1), date(2025, 5, 1), "ir"),
        compare=ResolvedCompare(kind="previous_period", mode="full_prior_period",
                                current=(date(2025, 4, 1), date(2025, 5, 1)),
                                previous=(date(2025, 3, 1), date(2025, 4, 1))))
    out, *_ = shape(name, ir, _cmp_rows(name, 2.0, 1.0), resolved=resolved)
    assert "2025-04-01 to 2025-04-30" in out.subtitle
    assert "2025-03-01 to 2025-03-31" in out.subtitle
    assert "full_prior_period" not in out.subtitle


# The wording "all time" / "default time range" is a test-writer proposal (see the report).
def test_subtitle_all_time_source(name):
    ir = w.make_ir(name)
    resolved = w.resolved_of(ir, time=ResolvedRange(None, None, "all_time_default"))
    out, *_ = shape(name, ir, [_row(name)], resolved=resolved)
    assert "all time" in out.subtitle.lower()


def test_subtitle_default_time_range_source(name):
    ir = w.make_ir(name)
    resolved = w.resolved_of(
        ir, time=ResolvedRange(date(2025, 4, 1), date(2025, 5, 1), "default_time_range"),
        applied=["default_time_range"])
    out, *_ = shape(name, ir, [_row(name)], resolved=resolved)
    assert "2025-04-01 to 2025-04-30" in out.subtitle
    assert "default time range" in out.subtitle.lower()


def test_subtitle_has_share_scope(name):
    ir = w.make_ir(name, time=w.abs_time(), dimensions=[w.dim_of(name)],
                   share=Share(measure=w.measure(name), by=w.dim_of(name),
                               share_scope="unfiltered"))
    out, *_ = shape(name, ir, _cat_rows(name), grand_total={w.measure(name): 60.0},
                    unfiltered_total={w.measure(name): 60.0})
    assert "unfiltered" in out.subtitle


def test_subtitle_plain_run_has_no_compare_or_share_text(name):
    out, *_ = shape(name, w.make_ir(name, time=w.abs_time()), [_row(name)])
    assert "same_elapsed_days" not in out.subtitle and "filtered" not in out.subtitle


def test_b10_opens_no_connection(name, monkeypatch):
    import psycopg

    def boom(*a, **k):
        raise AssertionError("B10 opened a connection")

    monkeypatch.setattr(psycopg, "connect", boom)
    shape(name, _bd_ir(name), _cat_rows(name), grand_total={w.measure(name): 1.0},
          run_kw={"truncated": True})
    shape(name, _empty_ir(name), [])


# =============== Opus review fixes (H1, H2, M3, L1, L2, L5) ===============
NO_DENOM = "share_denominator_missing"           # provisional name (owner: name)


def _no_donut_or_stacked(out):
    from phase_b.flow import visuals
    card = visuals.build_card_visuals([out])
    assert card.charts == [] and card.kpi_cards == []
    assert not {c.kind for c in card.charts} & {"donut", "stacked_bar"}


# H1: a total dict whose share measure is None is NOT a denominator.
def test_h1_share_run_total_with_none_measure_is_error_not_ok(name):
    m = w.measure(name)
    out, _, calc, _ = shape(name, _share_ir(name), _cat_rows(name),
                            run_kw={"truncated": True, "grand_total": {m: None}})
    assert out.run.status == "error" and out.run.error_code == NO_DENOM
    assert calc.calls_of("share_top_n") == [] and CAP not in out.notices
    _no_donut_or_stacked(out)


def test_h1_fetched_total_with_none_measure_is_not_a_cap_error(name):
    m = w.measure(name)
    out, source, calc, _ = shape(name, _share_ir(name), _cat_rows(name), grand_total={m: None})
    assert out.run.status == "error" and out.run.error_code == NO_DENOM
    assert out.run.error_code != CAP and CAP not in out.notices
    assert calc.calls_of("share_top_n") == [] and source.statements == 1
    _no_donut_or_stacked(out)


def test_h1_unfiltered_total_with_none_measure_is_error(name):
    m = w.measure(name)
    out, _, calc, _ = shape(name, _share_ir(name, share_scope="unfiltered"), _cat_rows(name),
                            unfiltered_total={m: None})
    assert out.run.status == "error" and out.run.error_code == NO_DENOM
    assert calc.calls_of("share_top_n") == []


def test_h1_share_total_without_the_measure_key_is_error(name):
    out, _, calc, _ = shape(name, _share_ir(name), _cat_rows(name), grand_total={"other": 1.0})
    assert out.run.status == "error" and out.run.error_code == NO_DENOM
    assert calc.calls_of("share_top_n") == []


def test_h1_cap_error_code_stays_the_cap_code(name):
    out, *_ = shape(name, _share_ir(name), _cat_rows(name),
                    grand_total={w.measure(name): 100.0}, used=LIMIT)
    assert out.run.error_code == CAP


def test_h1_share_run_ok_only_when_calc_share_ran(name):
    out, _, calc, _ = shape(name, _share_ir(name), _cat_rows(name),
                            grand_total={w.measure(name): 100.0})
    assert out.run.status == "ok" and len(calc.calls_of("share_top_n")) == 1


# H2: a run that is not ok is returned unchanged.
@pytest.mark.parametrize("status", ["policy_denied", "error", "schema_drift", "not_covered"])
def test_h2_non_ok_run_is_returned_unchanged(name, status):
    idx = _index(name)
    out, source, calc, _ = shape(name, _empty_ir(name), [], index=idx,
                                 live_values=_live_values(name),
                                 run_kw={"status": status, "error_code": f"code_{status}"})
    assert out.run.status == status and out.run.error_code == f"code_{status}"
    assert out.run.shape is None
    assert source.statements == 0 and "diagnose" not in source.calls
    assert idx.calls == [] and source.live_calls == []
    assert out.narrate is False and out.suggestions == [] and out.aux_runs == []
    assert out.notices == [] and calc.calls == []


# L2: a run without rows_meta must not crash B10.
def test_l2_rows_meta_none_scalar(name):
    out, *_ = shape(name, w.make_ir(name), [_row(name)], run_kw={"no_rows_meta": True})
    assert out.run.status == "ok" and out.run.shape == "scalar"


def test_l2_rows_meta_none_breakdown(name):
    out, source, *_ = shape(name, _bd_ir(name), _cat_rows(name), run_kw={"no_rows_meta": True})
    assert out.run.status == "ok" and out.rows == _cat_rows(name) and source.statements == 1


def test_l2_rows_meta_none_share(name):
    m = w.measure(name)
    out, source, calc, _ = shape(name, _share_ir(name), _cat_rows(name), grand_total={m: 100.0},
                                 run_kw={"no_rows_meta": True})
    assert out.run.status == "ok" and calc.calls_of("share_top_n")[0].args[1] == 100.0


def test_l2_rows_meta_none_time_series(name):
    m = w.measure(name)
    out, *_ = shape(name, _ts_ir(name), _ts_rows(name, m), run_kw={"no_rows_meta": True})
    assert out.run.status == "ok" and out.run.rows_meta.gap_filled_buckets == ["2025-03-01"]


# L5: one cap-code constant, owned by the gateway.
def test_l5_cap_code_is_exported_by_the_gateway_and_used_by_b10():
    # main (4c) raises the cap refusal in gateway/turn_counter.py, so the one constant lives there
    from phase_b.gateway import turn_counter
    assert turn_counter.CAP_CODE == CAP
    assert b10().CAP_CODE is turn_counter.CAP_CODE


# Duplicates: one definition of the key helpers.
def test_split_derived_key_inverts_derived_key(name):
    mod = b10()
    m = w.measure(name)
    assert mod.split_derived_key(mod.derived_key("pct_diff", m)) == ("pct_diff", m)
    assert mod.baseline_col(m) == f"{m}__baseline"
    assert w.time_key(name) == mod.TIME_KEY



# Real-calc integration regressions: defaults, units, calendars and output preservation.
def test_default_calc_is_the_real_module_and_executes_all_four_apis(name, monkeypatch):
    calls = []
    for api in ("apply_op", "share_top_n", "gap_fill", "partial_periods"):
        original = getattr(real_calc, api)

        def record(*args, _api=api, _original=original, **kwargs):
            calls.append(_api)
            return _original(*args, **kwargs)

        monkeypatch.setattr(real_calc, api, record)
    ctx = w.ctx(name)
    m = w.measure(name)
    cases = [(_cmp_ir(name, "pct_diff"), _cmp_rows(name, 12.0, 10.0)),
             (_share_ir(name), _cat_rows(name)), (_ts_ir(name), _ts_rows(name, m))]
    for ir, rows in cases:
        source = w.FakeEngineSource(rows=rows, grand_total={m: 100.0})
        source.bind(ctx)
        shaper = b10().Shaper(ctx, source)
        assert shaper.calc is real_calc
        assert shaper.shape(w.run_for(ir, rows), w.resolved_of(ir)).run.status == "ok"
    assert calls == ["apply_op", "share_top_n", "gap_fill", "partial_periods"]


@pytest.mark.parametrize("change_unit,expected", [("pct", 0.5), ("pp", 0.2)])
def test_apply_op_receives_measure_units_and_change_unit(name, change_unit, expected):
    from tests.fixtures import helpers as h

    m = w.W[name].non_additive
    def metric_settings(doc, fixture):
        ds, metric = m.split(".", 1)
        h.ext_data(h.metric(doc, ds, metric))["change_unit"] = change_unit

    ir = _cmp_ir(name, "pct_diff", measures=[m])
    out, _, calc, ctx = shape(name, ir, [{m: 0.6, baseline_col(m): 0.4}],
                              mutations=[metric_settings])
    ext = policy.get_model(ctx.manifest).metric_ext(m)
    assert calc.calls_of("apply_op")[0].kwargs == dict(
        unit_a=ext.unit, unit_b=ext.unit, change_unit=ext.change_unit,
        negative_baseline_mode=ext.negative_baseline_mode)
    assert out.run.derived_metrics[derived_key("pct_diff", m)] == pytest.approx(expected)


def test_abs_denominator_value_and_label_come_from_real_calc(name):
    out, *_ = shape(name, _cmp_ir(name, "pct_diff"), _cmp_rows(name, -1.0, -2.0),
                    mutations=[w.m_negative_baseline("abs_denominator")])
    assert out.run.derived_metrics[_key(name, "pct_diff")] == pytest.approx(0.5)
    assert out.run.derived_labels[_key(name, "pct_diff")] == real_calc.ABS_DENOMINATOR


@pytest.mark.parametrize("truncated", [False, True])
def test_share_remainder_uses_dropped_rows_and_truncation_rule(name, truncated):
    m, d = w.measure(name), w.dim_of(name)
    out, _, calc, _ = shape(name, _share_ir(name), _cat_rows(name, 4),
                            grand_total={m: 200.0}, run_kw={"truncated": truncated})
    assert len(out.rows) == 4
    assert out.rows[-1][d] == {"alpha": "Others", "beta": "rest_b"}[name]
    assert out.rows[-1][m] == (None if truncated else 10.0)
    assert out.rows[-1]["share"] == (None if truncated else 0.05)
    assert calc.calls_of("share_top_n")[0].kwargs["additive"] is True


def test_non_additive_share_remainder_is_null(name):
    m, d = w.W[name].non_additive, w.dim_of(name)
    ir = w.make_ir(name, measures=[m], dimensions=[d], rank=Rank(by=m, n=2),
                   share=Share(measure=m, by=d))
    rows = [{d: f"c{i}", m: v} for i, v in enumerate([0.6, 0.4, 0.2])]
    out, _, calc, _ = shape(name, ir, rows, grand_total={m: 0.5})
    assert calc.calls_of("share_top_n")[0].kwargs["additive"] is False
    assert out.rows[-1][m] is None and out.rows[-1]["share"] is None


@pytest.mark.parametrize("grain,start,end,first,missing,as_of", [
    ("week", date(2025, 5, 4), date(2025, 5, 18), "2025-05-04", "2025-05-11", date(2025, 5, 12)),
    ("quarter", date(2025, 2, 1), date(2025, 8, 1), "2025-02-01", "2025-05-01", date(2025, 6, 12)),
    ("year", date(2024, 2, 1), date(2026, 2, 1), "2024-02-01", "2025-02-01", date(2025, 6, 12)),
])
def test_manifest_calendar_reaches_gap_fill_and_partial_periods(name, grain, start, end,
                                                                first, missing, as_of):
    from tests.fixtures import helpers as h

    def calendar(doc, fixture):
        h.tenant(doc)["calendar"].update(type="fiscal_month", week_start="sun",
                                          fiscal_year_start_month=2)

    m, k = w.measure(name), w.time_key(name)
    ir = w.make_ir(name, time=w.abs_time(start, end), time_grain=grain)
    out, _, calc, _ = shape(name, ir, [{k: first, m: 7.0}], mutations=[calendar],
                            resolved=w.resolved_of(ir, today=as_of), run_kw={"data_as_of": None})
    assert out.rows == [{k: first, m: 7.0}, {k: missing, m: 0}]
    assert out.run.rows_meta.gap_filled_buckets == [missing]
    assert out.run.rows_meta.partial_period_buckets == [missing]
    for api in ("gap_fill", "partial_periods"):
        kw = calc.calls_of(api)[0].kwargs
        assert kw["week_start"] == "sun" and kw["fiscal_year_start_month"] == 2


def test_gap_fill_preserves_existing_compare_columns(name):
    m, k = w.measure(name), w.time_key(name)
    ir = w.make_ir(name, time=w.abs_time(), time_grain="month",
                   compare=Compare(kind="previous_period", ops=["diff"]))
    rows = [{k: "2025-01-01", m: 7.0, baseline_col(m): 3.0}]
    out, *_ = shape(name, ir, rows)
    assert out.rows[0] == rows[0]
    assert out.run.rows_meta.gap_filled_buckets == ["2025-02-01", "2025-03-01",
                                                  "2025-04-01", "2025-05-01"]


# =============== opus review fixes (gap fill, share rank, keys, subtitle) ===============
def test_gap_fill_runs_per_series_when_a_dimension_is_present(name):
    m, k, d = w.measure(name), w.time_key(name), w.dim_of(name)
    ir = w.make_ir(name, time=w.abs_time(), time_grain="month", dimensions=[d])
    rows = [{k: "2025-01-01", d: "a", m: 1.0}, {k: "2025-01-01", d: "b", m: 2.0},
            {k: "2025-03-01", d: "a", m: 3.0}]
    out, *_ = shape(name, ir, rows)
    assert out.run.status == "ok"
    series = {}
    for r in out.rows:
        series.setdefault(r[d], []).append(r)
    assert set(series) == {"a", "b"}
    for dv, rs in series.items():
        assert [r[k] for r in rs] == ["2025-01-01", "2025-02-01", "2025-03-01", "2025-04-01",
                                      "2025-05-01"]
    assert next(r for r in series["b"] if r[k] == "2025-03-01")[m] == 0
    assert next(r for r in series["a"] if r[k] == "2025-02-01")[m] == 0


def test_share_with_time_grain_does_not_gap_fill_and_does_not_crash(name):
    m, d = w.measure(name), w.dim_of(name)
    ir = w.make_ir(name, time=w.abs_time(), time_grain="month", dimensions=[d],
                   rank=Rank(by=m, n=1), share=Share(measure=m, by=d, remainder_row=True))
    out, _, calc, _ = shape(name, ir, _cat_rows(name), grand_total={m: 60.0})
    assert out.run.status == "ok" and out.run.shape == "share_of_total"
    assert calc.calls_of("gap_fill") == []


def test_gap_fill_fills_every_measure(name):
    m, m2, k = w.measure(name), w.W[name].non_additive, w.time_key(name)
    ir = w.make_ir(name, measures=[m, m2], time=w.abs_time(), time_grain="month")
    rows = [{k: "2025-01-01", m: 5.0, m2: 0.5}]
    out, _, calc, _ = shape(name, ir, rows)
    assert len(calc.calls_of("gap_fill")) == 2
    feb = next(r for r in out.rows if r[k] == "2025-02-01")
    assert feb[m] == 0 and m2 in feb and feb[m2] is None


def test_share_top_n_orders_rows_by_rank_before_the_cut(name):
    m, d = w.measure(name), w.dim_of(name)
    ir = w.make_ir(name, dimensions=[d], rank=Rank(by=m, n=2),
                   share=Share(measure=m, by=d, remainder_row=False))
    rows = [{d: "a", m: 10.0}, {d: "b", m: 30.0}, {d: "c", m: 20.0}]
    out, *_ = shape(name, ir, rows, grand_total={m: 60.0})
    assert [r[d] for r in out.rows] == ["b", "c"]
    ir = w.make_ir(name, dimensions=[d], rank=Rank(by=m, n=2, direction="asc"),
                   share=Share(measure=m, by=d, remainder_row=False))
    out, *_ = shape(name, ir, rows, grand_total={m: 60.0})
    assert [r[d] for r in out.rows] == ["a", "c"]


def test_share_rank_with_partition_is_an_error_not_a_guess(name):
    m, d = w.measure(name), w.dim_of(name)
    ir = w.make_ir(name, dimensions=[d, w.W[name].other_dim],
                   rank=Rank(by=m, n=2, partition_by=[w.W[name].other_dim]),
                   share=Share(measure=m, by=d))
    out, *_ = shape(name, ir, _cat_rows(name), grand_total={m: 60.0})
    assert out.run.status == "error" and out.run.error_code == "rank_partition_not_supported"


def test_cube_style_bucket_keys_are_accepted(name):
    m, k = w.measure(name), w.time_key(name)
    rows = [{k: "2025-01-01T00:00:00.000", m: 5.0}, {k: "2025-02-01T00:00:00.000", m: 6.0}]
    out, *_ = shape(name, _ts_ir(name), rows)
    assert out.run.status == "ok"
    assert out.rows[0][k] == "2025-01-01" and out.rows[0][m] == 5.0
    assert out.run.rows_meta.gap_filled_buckets == ["2025-03-01", "2025-04-01", "2025-05-01"]


def test_subtitle_data_as_of_is_the_tenant_local_date(name):
    ir = w.make_ir(name, time=w.abs_time())
    resolved = w.resolved_of(ir)
    resolved.tz = "Pacific/Auckland"                  # the zone of the user (16 May there) does not move the day
    late = datetime(2025, 5, 15, 20, 0, tzinfo=timezone.utc)
    out, *_ = shape(name, ir, [_row(name)], resolved=resolved, run_kw={"data_as_of": late})
    assert "data as of 2025-05-15" in out.subtitle
