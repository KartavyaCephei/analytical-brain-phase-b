"""Owner Q13 (follow-up, decision of 19 Dec 2026): a bucket that starts after data_as_of is kept with None
("no data yet"): never 0, never dropped, never listed as gap-filled. data_as_of unknown: cut at ResolvedIR.today."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from phase_b.engine import calc
from phase_b.flow.b6_resolve import ResolvedRange
from tests.fixtures import world4d_shape as w
from tests.test_step4d_b10_shape import _ts_ir, _ts_rows, shape


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


# ---- calc.gap_fill ----
def test_calc_fill_until_keeps_future_buckets_as_none():
    rows = [(date(2025, 1, 1), 5.0), (date(2025, 3, 1), 7.0)]
    out = calc.gap_fill(rows, date(2025, 1, 1), date(2025, 8, 1), "month", additivity="additive",
                        fill_until=date(2025, 4, 15))
    assert [(d.isoformat(), v) for d, v in out.rows] == [
        ("2025-01-01", 5.0), ("2025-02-01", 0), ("2025-03-01", 7.0), ("2025-04-01", 0),
        ("2025-05-01", None), ("2025-06-01", None), ("2025-07-01", None)]
    assert out.filled == ["2025-02-01", "2025-04-01"]      # April holds as_of: it is a real (partial) bucket
    assert out.no_data == ["2025-05-01", "2025-06-01", "2025-07-01"]


def test_calc_fill_until_on_a_bucket_start_keeps_that_bucket_filled():
    out = calc.gap_fill([], date(2025, 1, 1), date(2025, 4, 1), "month", additivity="additive",
                        fill_until=date(2025, 2, 1))
    assert [(d.isoformat(), v) for d, v in out.rows] == [("2025-01-01", 0), ("2025-02-01", 0),
                                                          ("2025-03-01", None)]
    assert out.no_data == ["2025-03-01"]


def test_calc_fill_until_keeps_real_rows_after_the_cut():
    rows = [(date(2025, 6, 1), 9.0)]
    out = calc.gap_fill(rows, date(2025, 5, 1), date(2025, 8, 1), "month", additivity="additive",
                        fill_until=date(2025, 5, 10))
    assert [(d.isoformat(), v) for d, v in out.rows] == [("2025-05-01", 0), ("2025-06-01", 9.0),
                                                          ("2025-07-01", None)]
    assert out.no_data == ["2025-07-01"]


def test_calc_without_fill_until_is_unchanged():
    out = calc.gap_fill([], date(2025, 1, 1), date(2025, 4, 1), "month", additivity="additive")
    assert len(out.rows) == 3 and out.filled == ["2025-01-01", "2025-02-01", "2025-03-01"]
    assert out.no_data == []


# ---- B10 ----
def test_b10_passes_the_data_as_of_date_to_gap_fill(name):
    m = w.measure(name)
    _, _, spy, _ = shape(name, _ts_ir(name), _ts_rows(name, m))
    assert spy.calls_of("gap_fill")[0].kwargs["fill_until"] == w.AS_OF.date()


def test_b10_keeps_buckets_after_data_as_of_as_none_and_marks_them(name):
    m = w.measure(name)
    ir = _ts_ir(name)
    resolved = w.resolved_of(ir, time=ResolvedRange(date(2025, 1, 1), date(2025, 9, 1), "ir"))
    out, *_ = shape(name, ir, _ts_rows(name, m), resolved=resolved)          # as_of 15 May
    keys = [r[w.time_key(name)] for r in out.rows]
    assert keys == ["2025-01-01", "2025-02-01", "2025-03-01", "2025-04-01", "2025-05-01",
                    "2025-06-01", "2025-07-01", "2025-08-01"]
    later = {r[w.time_key(name)]: r[m] for r in out.rows if r[w.time_key(name)] > "2025-05-01"}
    assert later and all(v is None for v in later.values())                  # never 0
    assert out.no_data_buckets == ("2025-06-01", "2025-07-01", "2025-08-01")
    assert out.run.rows_meta.gap_filled_buckets == ["2025-03-01"]             # no-data buckets are not gap-filled
    assert out.run.rows_meta.partial_period_buckets == ["2025-05-01"]


def test_b10_no_data_buckets_is_empty_when_nothing_is_cut(name):
    m = w.measure(name)
    out, *_ = shape(name, _ts_ir(name), _ts_rows(name, m))
    assert out.no_data_buckets == ()


def test_b10_bucket_holding_data_as_of_is_filled_and_partial(name):
    m = w.measure(name)
    ir = _ts_ir(name)
    resolved = w.resolved_of(ir, time=ResolvedRange(date(2025, 4, 1), date(2025, 9, 1), "ir"))
    rows = [r for r in _ts_rows(name, m) if r[w.time_key(name)] == "2025-04-01"]   # May has no row yet
    out, *_ = shape(name, ir, rows, resolved=resolved)
    keys = [r[w.time_key(name)] for r in out.rows]
    assert keys[:2] == ["2025-04-01", "2025-05-01"]
    assert out.run.rows_meta.partial_period_buckets == ["2025-05-01"]
    assert out.run.rows_meta.gap_filled_buckets == ["2025-05-01"]
    assert out.no_data_buckets == ("2025-06-01", "2025-07-01", "2025-08-01")


def test_b10_unknown_data_as_of_cuts_at_today(name):
    m = w.measure(name)
    ir = _ts_ir(name)
    resolved = w.resolved_of(ir, time=ResolvedRange(date(2025, 1, 1), date(2025, 9, 1), "ir"))
    out, _, spy, _ = shape(name, ir, _ts_rows(name, m), resolved=resolved, run_kw={"data_as_of": None})
    assert spy.calls_of("gap_fill")[0].kwargs["fill_until"] == resolved.today
    cut = resolved.today.replace(day=1).isoformat()
    after = [r[m] for r in out.rows if r[w.time_key(name)] > cut]
    assert all(v is None for v in after)
    assert all(b > cut for b in out.no_data_buckets)


def test_visuals_and_narration_inputs_survive_none_values(name):
    """A None value in a time series must not crash the visuals; the line spec lists the series, not values."""
    from tests.fixtures import world4d_visuals as v
    m = w.measure(name)
    ir = _ts_ir(name)
    resolved = w.resolved_of(ir, time=ResolvedRange(date(2025, 1, 1), date(2025, 9, 1), "ir"))
    out, *_ = shape(name, ir, _ts_rows(name, m), resolved=resolved)
    assert any(r[m] is None for r in out.rows)
    card = v.build([out])
    assert card.charts and card.charts[0].kind == "line"
