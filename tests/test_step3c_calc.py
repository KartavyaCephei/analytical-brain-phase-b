"""Step 3c calculation rules: pure unit tests (no DB, no Cube) for phase_b/engine/calc.py.

Convention stated here: pct_diff and ratio-as-percentage values are FRACTIONS (0.5 means 50 %), never 50.
Bucket labels are the bucket start date as an ISO string."""
from __future__ import annotations

import math
from datetime import date

import pytest

from phase_b.engine import calc
from phase_b.engine.calc import (ABS_DENOMINATOR, NEW_BASELINE_ZERO, SIGN_CHANGE, Derived, apply_op, gap_fill,
                                 partial_periods, pct_diff, share_top_n)


def _finite_or_none(d: Derived) -> None:
    assert d.value is None or math.isfinite(d.value)


# ---------------------------------------------------------------------------------------------------- sign rules

def test_pct_diff_negative_baseline_suppressed():
    """14.3 #16 / 12.3: baseline -10000 -> current +20000 under suppress: None + SIGN_CHANGE, never -300."""
    d = pct_diff(20000, -10000)
    assert d.value is None
    assert d.label == SIGN_CHANGE


def test_pct_diff_zero_baseline_is_new():
    """14.3 #16 / 12.3: baseline 0 -> 50000: None + NEW_BASELINE_ZERO, never inf."""
    d = pct_diff(50000, 0)
    assert d.value is None
    assert d.label == NEW_BASELINE_ZERO


def test_pct_diff_positive_to_negative_is_sign_change():
    """14.3 #16 / 12.3: 100 -> -50 is a sign change too, not -1.5."""
    d = pct_diff(-50, 100)
    assert d.value is None
    assert d.label == SIGN_CHANGE


def test_pct_diff_normal_case_is_fraction():
    """14.3 #16 / 12.3: 100 -> 150 is the fraction 0.5 exactly (not 50), no label."""
    d = pct_diff(150, 100)
    assert d.value == 0.5
    assert d.label is None
    assert d.unit == "pct"


def test_pct_diff_decrease_is_negative_fraction():
    """14.3 #16 / 12.3: a fall between two positive values is a negative fraction, not suppressed."""
    d = pct_diff(50, 100)
    assert d.value == -0.5
    assert d.label is None


def test_pct_diff_abs_denominator_mode():
    """14.3 #16 / 12.3: abs_denominator: baseline -10000 -> 20000 is (a-b)/abs(b) = 3.0, flagged ABS_DENOMINATOR."""
    d = pct_diff(20000, -10000, negative_baseline_mode="abs_denominator")
    assert d.value == 3.0
    assert d.label == ABS_DENOMINATOR


def test_pct_diff_abs_denominator_zero_baseline_still_new():
    """14.3 #16 / 12.3: abs_denominator does not rescue a zero baseline: None + NEW_BASELINE_ZERO."""
    d = pct_diff(50000, 0, negative_baseline_mode="abs_denominator")
    assert d.value is None
    assert d.label == NEW_BASELINE_ZERO


@pytest.mark.parametrize("a,b,mode", [
    (20000, -10000, "suppress"), (50000, 0, "suppress"), (-50, 100, "suppress"), (150, 100, "suppress"),
    (20000, -10000, "abs_denominator"), (50000, 0, "abs_denominator"), (0, 100, "suppress"),
    (1e-12, 1e-300, "suppress"),
])
def test_pct_diff_never_non_finite(a, b, mode):
    """14.3 #16 / 12.3: every non-None value is finite (no inf, no nan)."""
    d = pct_diff(a, b, negative_baseline_mode=mode)
    _finite_or_none(d)


def test_pct_diff_none_side_is_none():
    """12.3 / 7A.2: a None side gives None, never treated as 0."""
    assert pct_diff(None, 100).value is None
    assert pct_diff(100, None).value is None


def test_pct_diff_pp_on_ratio_values():
    """R1 second half: change_unit pp on ratio values 0.25 -> 0.30 is 0.05 (a - b) with unit pp, not 20 %."""
    d = pct_diff(0.30, 0.25, change_unit="pp")
    assert d.value == pytest.approx(0.05)
    assert d.unit == "pp"
    assert d.label is None


def test_pct_diff_pp_via_apply_op_does_not_divide():
    """R1 second half: apply_op('pct_diff', change_unit='pp') routes to the pp rule."""
    d = apply_op("pct_diff", 0.30, 0.25, change_unit="pp")
    assert d.value == pytest.approx(0.05)
    assert d.unit == "pp"


# ---------------------------------------------------------------------------------------------------- 7A.2 ops

def test_apply_op_diff_keeps_unit():
    """7A.2: diff is a - b and keeps the unit of the measure."""
    d = apply_op("diff", 150, 100, unit_a="unit_a", unit_b="unit_a")
    assert d.value == 50
    assert d.unit == "unit_a"


def test_apply_op_abs_diff():
    """7A.2: abs_diff is abs(a - b), also when a < b."""
    assert apply_op("abs_diff", 100, 150, unit_a="unit_a", unit_b="unit_a").value == 50
    assert apply_op("abs_diff", 150, 100, unit_a="unit_a", unit_b="unit_a").value == 50


def test_apply_op_sum():
    """7A.2: sum is a + b."""
    d = apply_op("sum", 150, 100, unit_a="unit_a", unit_b="unit_a")
    assert d.value == 250
    assert d.unit == "unit_a"


def test_apply_op_ratio_value():
    """7A.2: ratio is a / b."""
    assert apply_op("ratio", 3, 4, unit_a="unit_a", unit_b="unit_b").value == 0.75


def test_apply_op_ratio_zero_baseline_is_none_not_inf():
    """7A.2 / 12.3: ratio with b = 0 gives None (no inf, no nan)."""
    d = apply_op("ratio", 5, 0, unit_a="unit_a", unit_b="unit_b")
    assert d.value is None


def test_apply_op_ratio_unit_across_units():
    """7A.2: ratio across units has the unit 'unit_a / unit_b'."""
    d = apply_op("ratio", 3, 4, unit_a="unit_a", unit_b="unit_b")
    assert d.unit == "unit_a / unit_b"


def test_apply_op_ratio_same_unit_is_pct():
    """7A.2: ratio with the same unit on both sides is a percentage: unit 'pct'."""
    d = apply_op("ratio", 3, 4, unit_a="unit_a", unit_b="unit_a")
    assert d.unit == "pct"
    assert d.value == 0.75


@pytest.mark.parametrize("op", ["diff", "abs_diff", "ratio", "sum", "pct_diff"])
@pytest.mark.parametrize("a,b", [(None, 100), (100, None), (None, None)])
def test_apply_op_none_side_is_none_never_zero(op, a, b):
    """7A.2: a None side gives value None (never treated as 0); sum(None, 100) is not 100."""
    d = apply_op(op, a, b, unit_a="unit_a", unit_b="unit_a")
    assert d.value is None


def test_apply_op_pct_diff_suppress_and_abs_denominator_pass_through():
    """7A.2 / 12.3: apply_op('pct_diff') honours negative_baseline_mode."""
    assert apply_op("pct_diff", 20000, -10000).label == SIGN_CHANGE
    d = apply_op("pct_diff", 20000, -10000, negative_baseline_mode="abs_denominator")
    assert d.value == 3.0
    assert d.label == ABS_DENOMINATOR


def test_apply_op_is_a_closed_set():
    """7A.2: an op outside the closed set is rejected, not silently computed."""
    with pytest.raises((ValueError, KeyError)):
        apply_op("mod", 5, 2)  # type: ignore[arg-type]


def test_calc_constants_are_distinct_text():
    """12.3: the labels are distinct non-empty strings (the agent shows them to the user)."""
    assert len({SIGN_CHANGE, NEW_BASELINE_ZERO, ABS_DENOMINATOR}) == 3
    assert calc.SIGN_CHANGE == "sign change"
    assert calc.NEW_BASELINE_ZERO == "new (baseline was 0)"


# ---------------------------------------------------------------------------------------------------- share / Top N

_ROWS = [("k1", 50), ("k2", 30), ("k3", 15), ("k4", 5)]


def test_share_top_n_share_of_full_total_with_remainder():
    """14.3 #17 / 12.2: shares are of the FULL total (0.5, 0.3), not of the kept 80; remainder row has value 20."""
    out = share_top_n(_ROWS, 100, 2, remainder_row=True, remainder_label="rest_b")
    assert [r.key for r in out] == ["k1", "k2", "rest_b"]
    assert out[0].share == pytest.approx(0.5)
    assert out[1].share == pytest.approx(0.3)
    kept = [r for r in out if not r.is_remainder]
    assert sum(r.share for r in kept) == pytest.approx(0.8)
    assert sum(r.share for r in kept) != pytest.approx(1.0)
    assert not out[0].is_remainder and not out[1].is_remainder


def test_share_top_n_remainder_row_uses_given_label():
    """14.3 #17 / 12.2: the remainder key is the given remainder_label (locale), never a hard-coded 'Others'."""
    out = share_top_n(_ROWS, 100, 2, remainder_row=True, remainder_label="rest_b")
    rem = out[-1]
    assert rem.key == "rest_b"
    assert rem.value == 20
    assert rem.share == pytest.approx(0.2)
    assert rem.is_remainder is True
    out2 = share_top_n(_ROWS, 100, 2, remainder_row=True, remainder_label="other_label")
    assert out2[-1].key == "other_label"
    assert all(r.key != "Others" for r in out + out2)


def test_share_top_n_all_shares_sum_to_one_with_remainder():
    """12.2: kept shares plus the remainder share sum to 1 of the full total."""
    out = share_top_n(_ROWS, 100, 2, remainder_row=True, remainder_label="rest_b")
    assert sum(r.share for r in out) == pytest.approx(1.0)


def test_share_top_n_no_remainder_row_when_disabled():
    """12.2: remainder_row=False gives only the kept rows."""
    out = share_top_n(_ROWS, 100, 2, remainder_row=False, remainder_label="rest_b")
    assert [r.key for r in out] == ["k1", "k2"]
    assert not any(r.is_remainder for r in out)
    assert out[0].share == pytest.approx(0.5)


@pytest.mark.parametrize("n", [None, 4, 5, 100])
def test_share_top_n_no_cut_no_remainder(n):
    """12.2: n None or n >= len(rows) means no cut, so no remainder row (even with remainder_row=True)."""
    out = share_top_n(_ROWS, 100, n, remainder_row=True, remainder_label="rest_b")
    assert [r.key for r in out] == ["k1", "k2", "k3", "k4"]
    assert not any(r.is_remainder for r in out)
    assert sum(r.share for r in out) == pytest.approx(1.0)


def test_share_top_n_negative_value_keeps_sign():
    """12.2: a negative value row keeps its sign in the share (-10 of 100 is -0.1)."""
    rows = [("k1", 50), ("k2", -10), ("k3", 60)]
    out = share_top_n(rows, 100, None, remainder_row=False, remainder_label="rest_b")
    by_key = {r.key: r for r in out}
    assert by_key["k2"].share == pytest.approx(-0.1)
    assert by_key["k2"].value == -10
    assert by_key["k3"].share == pytest.approx(0.6)


@pytest.mark.parametrize("total", [0, None])
def test_share_top_n_total_zero_or_none_gives_none_share(total):
    """14.3 #17 / 12.2: total 0 or None gives share None (never inf, never nan, never 0)."""
    out = share_top_n(_ROWS, total, 2, remainder_row=True, remainder_label="rest_b")
    assert out
    assert all(r.share is None for r in out)


def test_share_top_n_none_value_row_has_none_share():
    """12.2: a None value row has a None share and does not break the others."""
    out = share_top_n([("k1", 50), ("k2", None)], 100, None, remainder_row=False, remainder_label="rest_b")
    assert out[0].share == pytest.approx(0.5)
    assert out[1].share is None


# ---------------------------------------------------------------------------------------------------- gap fill

_MONTH_ROWS = [(date(2025, 1, 1), 10.0), (date(2025, 3, 1), 30.0), (date(2025, 4, 1), 40.0)]


def test_gap_fill_additive_gives_zero():
    """12.4: additive measure, missing 2025-02 in [2025-01-01, 2025-05-01) -> 0 and filled lists it."""
    res = gap_fill(_MONTH_ROWS, date(2025, 1, 1), date(2025, 5, 1), "month", additivity="additive")
    assert res.filled == ["2025-02-01"]
    got = dict(res.rows)
    assert got[date(2025, 2, 1)] == 0
    assert got[date(2025, 2, 1)] is not None
    assert got[date(2025, 1, 1)] == 10.0
    assert got[date(2025, 3, 1)] == 30.0


def test_gap_fill_rows_cover_range_in_order():
    """12.4: after the fill the rows hold every bucket of [start, end) once, ascending."""
    res = gap_fill(_MONTH_ROWS, date(2025, 1, 1), date(2025, 5, 1), "month", additivity="additive")
    assert [d for d, _ in res.rows] == [date(2025, 1, 1), date(2025, 2, 1), date(2025, 3, 1), date(2025, 4, 1)]


@pytest.mark.parametrize("additivity", ["non_additive", "semi_additive"])
def test_gap_fill_non_additive_and_semi_additive_give_none(additivity):
    """12.4: ratios (non_additive) and snapshots (semi_additive) are filled with None, never 0."""
    res = gap_fill(_MONTH_ROWS, date(2025, 1, 1), date(2025, 5, 1), "month", additivity=additivity)
    got = dict(res.rows)
    assert date(2025, 2, 1) in got
    assert got[date(2025, 2, 1)] is None
    assert res.filled == ["2025-02-01"]


def test_gap_fill_nothing_missing_lists_nothing():
    """12.4: no missing bucket -> filled == [] and rows unchanged."""
    rows = [(date(2025, 1, 1), 10.0), (date(2025, 2, 1), 20.0)]
    res = gap_fill(rows, date(2025, 1, 1), date(2025, 3, 1), "month", additivity="additive")
    assert res.filled == []
    assert res.rows == rows


def test_gap_fill_existing_null_is_not_filled():
    """12.4: a present bucket whose measure is NULL stays None and is NOT listed as filled."""
    rows = [(date(2025, 1, 1), 10.0), (date(2025, 2, 1), None), (date(2025, 3, 1), 30.0)]
    res = gap_fill(rows, date(2025, 1, 1), date(2025, 4, 1), "month", additivity="additive")
    assert res.filled == []
    assert dict(res.rows)[date(2025, 2, 1)] is None


def test_gap_fill_range_edges_filled():
    """12.4: buckets missing at the start and at the end of the range are filled too."""
    rows = [(date(2025, 2, 1), 20.0)]
    res = gap_fill(rows, date(2025, 1, 1), date(2025, 4, 1), "month", additivity="additive")
    assert res.filled == ["2025-01-01", "2025-03-01"]
    assert len(res.rows) == 3


def test_gap_fill_week_grain_sunday_start():
    """12.4: week grain with week_start 'sun': buckets start on Sundays (2025-03-02 is a Sunday)."""
    rows = [(date(2025, 3, 2), 1.0), (date(2025, 3, 16), 3.0), (date(2025, 3, 23), 4.0)]
    res = gap_fill(rows, date(2025, 3, 2), date(2025, 3, 30), "week", additivity="additive", week_start="sun")
    assert res.filled == ["2025-03-09"]
    assert [d for d, _ in res.rows] == [date(2025, 3, 2), date(2025, 3, 9), date(2025, 3, 16), date(2025, 3, 23)]
    assert all(d.weekday() == 6 for d, _ in res.rows)


def test_gap_fill_week_grain_monday_start():
    """12.4: week grain with the default week_start 'mon': buckets start on Mondays (2025-03-03)."""
    rows = [(date(2025, 3, 3), 1.0), (date(2025, 3, 17), 3.0)]
    res = gap_fill(rows, date(2025, 3, 3), date(2025, 3, 24), "week", additivity="additive")
    assert res.filled == ["2025-03-10"]
    assert all(d.weekday() == 0 for d, _ in res.rows)


def test_gap_fill_fiscal_quarter_start_april():
    """12.4: quarter grain, fiscal_year_start_month 4: quarters start Apr/Jul/Oct/Jan; missing 2024-07-01 filled."""
    rows = [(date(2024, 4, 1), 1.0), (date(2024, 10, 1), 3.0), (date(2025, 1, 1), 4.0)]
    res = gap_fill(rows, date(2024, 4, 1), date(2025, 4, 1), "quarter", additivity="additive",
                   fiscal_year_start_month=4)
    assert res.filled == ["2024-07-01"]
    assert [d for d, _ in res.rows] == [date(2024, 4, 1), date(2024, 7, 1), date(2024, 10, 1), date(2025, 1, 1)]


def test_gap_fill_fiscal_quarter_start_february_differs_from_gregorian():
    """12.4: with fiscal_year_start_month 2 quarters start Feb/May/Aug/Nov (not Jan/Apr/Jul/Oct)."""
    rows = [(date(2024, 2, 1), 1.0), (date(2024, 8, 1), 3.0)]
    res = gap_fill(rows, date(2024, 2, 1), date(2024, 11, 1), "quarter", additivity="additive",
                   fiscal_year_start_month=2)
    assert res.filled == ["2024-05-01"]
    assert [d for d, _ in res.rows] == [date(2024, 2, 1), date(2024, 5, 1), date(2024, 8, 1)]


def test_gap_fill_year_grain_fiscal():
    """12.4: year grain, fiscal_year_start_month 4: a missing fiscal year starts on 1 April."""
    rows = [(date(2022, 4, 1), 1.0), (date(2024, 4, 1), 3.0)]
    res = gap_fill(rows, date(2022, 4, 1), date(2025, 4, 1), "year", additivity="additive",
                   fiscal_year_start_month=4)
    assert res.filled == ["2023-04-01"]


# ---------------------------------------------------------------------------------------------------- partial periods

def test_partial_periods_month_grain():
    """12.4 / 14.4 #13: today 2025-03-18, month grain: only the bucket 2025-03-01 is open."""
    got = partial_periods([date(2025, 1, 1), date(2025, 2, 1), date(2025, 3, 1)], "month", date(2025, 3, 18))
    assert got == ["2025-03-01"]


def test_partial_periods_first_day_of_month_is_still_partial():
    """12.4 / 14.4 #13: today on the first day of a month still marks that month partial."""
    got = partial_periods([date(2025, 2, 1), date(2025, 3, 1)], "month", date(2025, 3, 1))
    assert got == ["2025-03-01"]


def test_partial_periods_week_grain_sunday():
    """12.4 / 14.4 #13: week_start sun, today Tuesday 2025-03-18: the bucket from Sunday 2025-03-16 is partial."""
    got = partial_periods([date(2025, 3, 2), date(2025, 3, 9), date(2025, 3, 16)], "week", date(2025, 3, 18),
                          week_start="sun")
    assert got == ["2025-03-16"]


def test_partial_periods_week_grain_monday_differs():
    """12.4 / 14.4 #13: with week_start mon the same Tuesday falls in the bucket from Monday 2025-03-17."""
    got = partial_periods([date(2025, 3, 10), date(2025, 3, 17)], "week", date(2025, 3, 18))
    assert got == ["2025-03-17"]


def test_partial_periods_fiscal_quarter_start_april():
    """12.4 / 14.4 #13: fiscal quarter start 4, today 2025-03-18: the bucket 2025-01-01 is partial."""
    got = partial_periods([date(2024, 7, 1), date(2024, 10, 1), date(2025, 1, 1)], "quarter", date(2025, 3, 18),
                          fiscal_year_start_month=4)
    assert got == ["2025-01-01"]


def test_partial_periods_fiscal_quarter_start_february():
    """12.4 / 14.4 #13: fiscal start 2, today 2025-03-18: the open quarter starts 2025-02-01, not 2025-01-01."""
    got = partial_periods([date(2024, 11, 1), date(2025, 2, 1)], "quarter", date(2025, 3, 18),
                          fiscal_year_start_month=2)
    assert got == ["2025-02-01"]


def test_partial_periods_no_bucket_covers_today():
    """12.4 / 14.4 #13: when no bucket covers today (all buckets complete) the result is []."""
    got = partial_periods([date(2025, 1, 1), date(2025, 2, 1)], "month", date(2025, 3, 18))
    assert got == []


def test_partial_periods_day_grain():
    """12.4 / 14.4 #13: day grain: the bucket equal to today is the open one."""
    got = partial_periods([date(2025, 3, 16), date(2025, 3, 17), date(2025, 3, 18)], "day", date(2025, 3, 18))
    assert got == ["2025-03-18"]


# ================================================================================ final-review fixes (Step 3c)
from datetime import datetime  # noqa: E402


def test_review_nit_ratio_with_no_unit_on_either_side_has_no_unit():
    """Review NIT: ratio of two measures that both have no unit gives unit None, not 'pct' (None == None is not
    'same unit'). Control: the same real unit on both sides stays 'pct'."""
    assert apply_op("ratio", 3, 4, unit_a=None, unit_b=None).unit is None
    assert apply_op("ratio", 3, 4).unit is None
    assert apply_op("ratio", 3, 4, unit_a="unit_a", unit_b="unit_a").unit == "pct"


_SHARE = [("k1", 50), ("k2", 30), ("k3", 20)]


@pytest.mark.parametrize("kw", [{"additive": False}, {"truncated": True}, {"additive": False, "truncated": True}])
def test_review_s8c_remainder_value_is_none_when_not_additive_or_truncated(kw):
    """Review S8c: share_top_n(additive=False | truncated=True): the remainder row exists but its value and share are
    None (a sum of dropped non-additive values, or of rows cut by a limit, is not a real number)."""
    out = share_top_n(_SHARE, 100, 1, remainder_row=True, remainder_label="rest_b", **kw)
    assert [r.key for r in out] == ["k1", "rest_b"]
    assert out[1].is_remainder and out[1].value is None and out[1].share is None
    assert out[0].value == 50 and out[0].share == 0.5                      # the kept rows are not touched


def test_review_s8c_remainder_value_is_none_when_every_dropped_value_is_none():
    """Review S8c: every dropped value None -> remainder value None (never a fake 0); one real dropped value is summed."""
    out = share_top_n([("k1", 50), ("k2", None), ("k3", None)], 100, 1, remainder_row=True, remainder_label="rest_b")
    assert out[1].value is None and out[1].share is None
    ok = share_top_n([("k1", 50), ("k2", None), ("k3", 20)], 100, 1, remainder_row=True, remainder_label="rest_b")
    assert ok[1].value == 20 and ok[1].share == 0.2


def test_review_s8c_defaults_keep_the_additive_remainder_sum():
    """Review S8c control: explicit additive=True, truncated=False keeps the sum (red today only because the kwargs do not exist)."""
    out = share_top_n(_SHARE, 100, 1, remainder_row=True, remainder_label="rest_b", additive=True, truncated=False)
    assert out[1].value == 50 and out[1].share == 0.5


def test_review_s7_gap_fill_normalizes_datetime_keys_to_dates():
    """Review S7: Cube returns datetimes for a time bucket: datetime(2025, 1, 1) must match the bucket date(2025, 1, 1);
    today it does not, so a real bucket is overwritten with a fill 0 and listed as filled."""
    rows = [(datetime(2025, 1, 1), 10.0), (datetime(2025, 3, 1), 30.0)]
    res = gap_fill(rows, date(2025, 1, 1), date(2025, 4, 1), "month", additivity="additive")
    assert res.filled == ["2025-02-01"]
    assert res.rows == [(date(2025, 1, 1), 10.0), (date(2025, 2, 1), 0), (date(2025, 3, 1), 30.0)]
    assert all(type(k) is date for k, _ in res.rows)


@pytest.mark.parametrize("key, grain", [(date(2025, 1, 15), "month"), (date(2025, 1, 7), "week"),
                                        (datetime(2025, 1, 1, 13, 30), "month")])
def test_review_s7_gap_fill_row_off_the_bucket_grid_raises(key, grain):
    """Review S7: a row whose key is not a bucket start of the grid (mid-month, a Tuesday for mon weeks, a datetime
    with a time of day) raises ValueError; it is never dropped silently."""
    with pytest.raises(ValueError):
        gap_fill([(key, 5.0)], date(2025, 1, 1), date(2025, 3, 1), grain, additivity="additive")


def test_review_s7_partial_periods_normalizes_datetime_and_refuses_an_off_grid_key():
    """Review S7: partial_periods takes datetime bucket starts as dates (the open bucket is found), and a key that is
    not a bucket start raises ValueError."""
    assert partial_periods([datetime(2025, 4, 1), datetime(2025, 5, 1)], "month", date(2025, 5, 20)) == ["2025-05-01"]
    with pytest.raises(ValueError):
        partial_periods([date(2025, 5, 15)], "month", date(2025, 5, 20))


# ================================================================ re-review (Step 3c)
@pytest.mark.parametrize("key", [date(2024, 12, 1), date(2025, 3, 1), date(2025, 4, 1)])
def test_rereview_r1_gap_fill_row_outside_the_range_raises(key):
    """Re-review R1: a row whose bucket is before the start bucket or >= end (end exclusive) raises ValueError; today it
    is silently dropped."""
    with pytest.raises(ValueError):
        gap_fill([(date(2025, 1, 1), 1.0), (key, 5.0)], date(2025, 1, 1), date(2025, 3, 1), "month", additivity="additive")


def test_rereview_r1_gap_fill_two_rows_on_one_bucket_raise():
    """Re-review R1: a date and a midnight datetime of the same day are one bucket twice: ValueError; today the later
    row overwrites the earlier one."""
    rows = [(date(2025, 1, 1), 10.0), (datetime(2025, 1, 1), 99.0)]
    with pytest.raises(ValueError):
        gap_fill(rows, date(2025, 1, 1), date(2025, 3, 1), "month", additivity="additive")
