"""v1.1 Task 9 (TXT-1 to TXT-4): typed facts from a complete result. Pure: no database, no engine.

`ShapedRun.columns` is built by flow/naming.py (Task 8); here a small stand-in with the same attributes is used.
All names are synthetic. Expected numbers are written by hand."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import Compare, IRv1, Rank, Share
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.contracts.s1_ext import MeasureExt
from phase_b.flow.facts import build_facts

M, M2, DIM, DIM2, TIME = "ds.m", "ds.n", "ds.cat", "ds.cur", "ds.day"
YEAR = (date(2030, 1, 1), date(2030, 4, 1))
PREV = (date(2029, 1, 1), date(2029, 4, 1))

ADDITIVE = dict(additivity="additive", unit="u")
TYPES = {
    "additive": ADDITIVE,
    "semi_additive": dict(additivity="semi_additive", semi_additive_rule="latest_snapshot", unit="u"),
    "ratio": dict(additivity="non_additive", ratio=("ds.x", "ds.y"), unit="pct", change_unit="pp"),
    "average": dict(additivity="non_additive", unit="u"),
    "distinct_count": dict(additivity="non_additive"),
}


@dataclass(frozen=True)
class Col:
    key: str
    member_id: str | None
    name: str
    unit: str | None
    kind: str
    side: str | None = None
    period: tuple | None = None
    baseline: bool = False


@dataclass
class Shaped:
    run: QueryRun
    rows: list
    columns: list
    no_data_buckets: tuple = ()


def info(**exts):
    built = {M: MeasureExt(**exts.get("m", ADDITIVE)), M2: MeasureExt(**exts.get("n", ADDITIVE))}
    return SimpleNamespace(metric_ext=built.get, _m=SimpleNamespace(metric_ext=built),
                           tenant=SimpleNamespace(locale=SimpleNamespace(null_display_label="(blank)")))


def measure(key=M, *, member=M, name="Amount", unit="u", side=None, period=YEAR, baseline=False):
    return Col(key, member, name, unit, "measure", side, period, baseline)


CAT = Col(DIM, DIM, "Group", None, "dimension")
BUCKET = Col("bucket", TIME, "Date", None, "time", period=YEAR)
BASE = Col(f"{M}__baseline", M, "Amount (baseline)", "u", "derived", period=PREV)
SHARE = Col("share", None, "Share", None, "derived")


def run_of(rows, columns, *, ir=None, meta=None, run_id="r1", status="ok", derived=None, no_data=()):
    ir = IRv1(**{"view": "v", "measures": [M], "dimensions": [DIM], **(ir or {})})
    run = QueryRun(run_id=run_id, sub_question_id="q1", purpose="breakdown", ir=ir, sql=None, params=None,
                   statements=1, shape=None, status=status, derived_metrics=derived or {},
                   rows_meta=RowsMeta(**{"row_count": len(rows), "truncated": False, "grand_total": None, **(meta or {})}))
    return Shaped(run, rows, columns, tuple(no_data))


def cats(*pairs, columns=None, **kw):
    return run_of([{DIM: c, M: v} for c, v in pairs], columns or [CAT, measure()], **kw)


def scalar(columns, row, *, ir=None, **kw):
    return run_of([row], columns, ir={"dimensions": [], **(ir or {})}, **kw)


def facts(*shaped, limit=1000, **exts):
    return build_facts(info(**exts), list(shaped), limit=limit)


def of(found, kind):
    """(first category or None, value) of every fact of one kind."""
    return [(f.subject[0][1] if f.subject else None, f.value) for f in found if f.kind == kind]


def kinds(found):
    return {f.kind for f in found}


THREE = (("A", D(60)), ("B", D(30)), ("C", D(10)))


def compared(**kw):
    rows = [{DIM: "A", M: D(60), f"{M}__baseline": D(50)}, {DIM: "B", M: D(30), f"{M}__baseline": D(40)},
            {DIM: "C", M: D(10), f"{M}__baseline": D(0)}]
    return run_of(rows, [CAT, measure(), BASE], ir={"compare": Compare(kind="previous_period")}, **kw)


# ---------- the table: every kind for every measure type ----------
ALWAYS = {"value": [("A", D(60)), ("B", D(30)), ("C", D(10))],
          "rank": [("A", D(1)), ("B", D(2)), ("C", D(3))],
          "gap_to_next": [("A", D(30)), ("B", D(20))],
          "largest": [("A", D(60))], "smallest": [("C", D(10))], "row_count": [(None, D(3))]}
ADDITIVE_ONLY = {"total": [(None, D(100))], "share": [("A", D("0.6")), ("B", D("0.3")), ("C", D("0.1"))]}


@pytest.mark.parametrize("mtype", list(TYPES))
def test_breakdown_by_measure_type(mtype):
    found = facts(cats(*THREE), m=TYPES[mtype])
    for kind, expected in ALWAYS.items():
        assert of(found, kind) == expected, kind
    for kind, expected in ADDITIVE_ONLY.items():
        # not made: the values of a semi-additive, ratio, average or distinct count measure cannot be added
        assert of(found, kind) == (expected if mtype == "additive" else []), kind
    assert not kinds(found) & {"diff", "pct_change", "biggest_rise", "biggest_fall"}   # nothing is compared


@pytest.mark.parametrize("mtype", list(TYPES))
def test_comparison_by_measure_type(mtype):
    found = facts(compared(), m=TYPES[mtype])
    assert of(found, "diff") == [("A", D(10)), ("B", D(-10)), ("C", D(10))]
    # not made: a ratio changes in points (the difference itself); C has a zero baseline
    assert of(found, "pct_change") == ([] if mtype == "ratio" else [("A", D("0.2")), ("B", D("-0.25"))])
    unit = {"ratio": "pp", "distinct_count": "u"}.get(mtype, "u")        # the column unit of this table is "u"
    assert {f.unit for f in found if f.kind in ("diff", "biggest_rise", "biggest_fall")} == {unit}
    assert of(found, "biggest_rise") == [("A", D(10)), ("C", D(10))]
    assert of(found, "biggest_fall") == [("B", D(-10))]
    base = [f for f in found if f.kind == "value" and f.label == "baseline"]
    assert [(f.value, f.period) for f in base] == [(D(50), PREV), (D(40), PREV), (D(0), PREV)]


def test_a_sign_change_gives_a_difference_and_no_percent():
    found = facts(scalar([measure(), BASE], {M: D(5), f"{M}__baseline": D(-5)},
                         ir={"compare": Compare(kind="previous_period")}))
    assert of(found, "diff") == [(None, D(10))] and of(found, "pct_change") == []


def test_fact_fields():
    first = facts(cats(*THREE, columns=[CAT, measure(side="v")]))[0]
    total = next(f for f in facts(cats(*THREE)) if f.kind == "total")
    assert (total.value, total.unit, total.measure, total.subject, total.period, total.run_id) == \
        (D(100), "u", "Amount", (), YEAR, "r1")
    assert first.side == "v"
    value = next(f for f in facts(cats(*THREE)) if f.kind == "value")
    assert value.subject == (("Group", "A"),) and value.period == YEAR


def test_numbers_are_decimal_and_floats_do_not_pass_through_binary():
    found = facts(cats(("A", 0.1), ("B", 0.2)))
    assert of(found, "total") == [(None, D("0.3"))]
    assert all(f.value is None or isinstance(f.value, D) for f in found)


# ---------- edge results ----------
def test_ties_share_a_rank_and_both_are_extremes():
    found = facts(cats(("A", D(5)), ("B", D(5)), ("C", D(2)), ("E", D(2))))
    assert of(found, "rank") == [("A", D(1)), ("B", D(1)), ("C", D(3)), ("E", D(3))]
    assert of(found, "gap_to_next") == [("A", D(3)), ("B", D(3))]
    assert of(found, "largest") == [("A", D(5)), ("B", D(5))]
    assert of(found, "smallest") == [("C", D(2)), ("E", D(2))]


def test_all_equal_values_have_no_largest_or_smallest():
    found = facts(cats(("A", D(5)), ("B", D(5))))
    assert not kinds(found) & {"largest", "smallest", "gap_to_next"}


def test_one_row():
    assert kinds(facts(cats(("A", D(5))))) == {"value", "row_count"}


@pytest.mark.parametrize("status", ["empty", "error", "policy_denied", "not_covered"])
def test_no_rows_or_no_result_gives_no_facts(status):
    assert facts(run_of([], [CAT, measure()], status=status)) == []


def test_no_rows_and_null_values():
    assert facts(cats()) == []
    assert of(facts(cats(("A", None), ("B", D(5)))), "value") == [("B", D(5))]


def test_blank_categories_get_the_null_label():
    found = facts(cats((None, D(5)), ("", D(1))))
    assert of(found, "value") == [("(blank)", D(5)), ("(blank)", D(1))]


def test_negative_values_have_a_total_and_no_share():
    found = facts(cats(("A", D(10)), ("B", D(-4))))
    assert of(found, "total") == [(None, D(6))] and of(found, "share") == []
    assert of(found, "smallest") == [("B", D(-4))]


def test_zero_total_has_no_share():
    assert of(facts(cats(("A", D(0)), ("B", D(0)))), "share") == []


# ---------- cut results ----------
NOT_ON_A_CUT = {"total", "smallest", "share", "row_count"}


def test_a_truncated_result_in_no_known_order_has_values_only():
    assert kinds(facts(cats(*THREE, meta={"truncated": True}))) == {"value"}


@pytest.mark.parametrize("extra", [{"ir": {"order_by": [(M, "desc")]}, "meta": {"truncated": True}},
                                   {"ir": {"rank": Rank(by=M, n=3)}}])
def test_a_result_cut_from_the_top_keeps_rank_and_largest(extra):
    found = facts(cats(*THREE, **extra))
    assert not kinds(found) & NOT_ON_A_CUT
    assert of(found, "largest") == [("A", D(60))] and of(found, "rank")[0] == ("A", D(1))
    assert of(found, "gap_to_next") == [("A", D(30)), ("B", D(20))]


def test_a_bottom_n_has_no_rank_and_no_largest():
    found = facts(cats(("C", D(10)), ("B", D(30)), ir={"rank": Rank(by=M, n=2, direction="asc")}))
    assert kinds(found) == {"value"}


def test_a_top_n_that_cut_nothing_is_complete():
    assert of(facts(cats(*THREE, ir={"rank": Rank(by=M, n=5)})), "total") == [(None, D(100))]


@pytest.mark.parametrize("ir", [{"limit": 3}, {"rank": Rank(by=M, n=3, partition_by=[DIM])}])
def test_a_limit_or_a_partition_stops_order_facts(ir):
    assert kinds(facts(cats(*THREE, ir=ir))) == {"value"}


def test_a_stitched_rank_column_means_cut():
    rows = [{DIM: "A", M: D(3), "rank": 1}, {DIM: "B", M: D(2), "rank": 2}]
    assert kinds(facts(run_of(rows, [CAT, measure()]))) == {"value"}


# ---------- share runs ----------
def share_run(*, total=D(200), meta=None, rows=None, columns=None, n=2):
    rows = rows or [{DIM: "Others", M: D(100), "share": D("0.5")}, {DIM: "B", M: D(60), "share": D("0.3")},
                    {DIM: "Others", M: D(40), "share": D("0.2")}]       # first: a real category of that name
    return run_of(rows, columns or [CAT, measure(), SHARE], ir={"rank": Rank(by=M, n=n), "share": Share(measure=M, by=DIM)},
                  meta={"grand_total": {M: total}, **(meta or {})})


def test_share_run_uses_the_engine_total_and_leaves_the_remainder_out_of_the_order():
    found = facts(share_run())
    assert of(found, "share") == [("Others", D("0.5")), ("B", D("0.3")), ("Others", D("0.2"))]
    assert of(found, "total") == [(None, D(200))]
    assert of(found, "rank") == [("Others", D(1)), ("B", D(2))]
    assert of(found, "largest") == [("Others", D(100))] and of(found, "smallest") == []
    assert [f.label for f in found if f.kind == "value"] == [None, None, "remainder"]
    assert kinds(found[:8]) == {"share", "value", "rank"}                  # asked for: first


@pytest.mark.parametrize("mtype", [t for t in TYPES if t != "additive"])
def test_share_run_of_a_measure_that_does_not_add_has_no_share_and_no_total(mtype):
    found = facts(share_run(), m=TYPES[mtype])
    assert not kinds(found) & {"share", "total"}


def test_truncated_share_run_has_no_share_and_no_total():
    assert not kinds(facts(share_run(meta={"truncated": True}))) & {"share", "total", "smallest"}


def test_one_row_share_of_an_unfiltered_total():
    share = Share(measure=M, by=DIM, share_scope="unfiltered")
    found = facts(run_of([{DIM: "A", M: D(5), "share": D("0.25")}], [CAT, measure(), SHARE], ir={"share": share}))
    assert of(found, "share") == [("A", D("0.25"))] and of(found, "total") == []
    assert next(f.label for f in found if f.kind == "share") == "of unfiltered total"


def test_top_one_share_without_a_remainder():
    ir = {"rank": Rank(by=M, n=1), "share": Share(measure=M, by=DIM, remainder_row=False)}
    found = facts(run_of([{DIM: "A", M: D(5), "share": D("0.25")}], [CAT, measure(), SHARE], ir=ir,
                         meta={"grand_total": {M: D(20)}}))
    assert of(found, "share") == [("A", D("0.25"))] and of(found, "total") == [(None, D(20))]


# ---------- percentage points ----------
def test_percentages_differ_in_points():
    found = facts(cats(("A", D("0.6")), ("B", D("0.5"))), m=TYPES["ratio"])
    assert [(f.value, f.unit) for f in found if f.kind == "gap_to_next"] == [(D("0.1"), "pp")]
    found = two_sides(m={**TYPES["ratio"]}, n={**TYPES["ratio"]})
    assert [(f.value, f.unit) for f in found if f.kind == "diff"] == [(D("4.0"), "pp")]
    assert of(found, "pct_change") == []


# ---------- currencies and units ----------
GUARDED = dict(additivity="additive", currency_column="cur")
CUR = Col(DIM2, DIM2, "Currency", None, "dimension")


def test_mixed_currency_has_no_amount_facts():
    found = facts(cats(*THREE, columns=[CAT, measure(unit=None)]), m=GUARDED)
    assert kinds(found) == {"row_count"}


def test_mixed_currency_grouped_by_currency_has_values_with_their_own_unit():
    rows = [{DIM2: "eur", M: D(5)}, {DIM2: "USD", M: D(9)}]
    found = facts(run_of(rows, [CUR, measure(unit=None)], ir={"dimensions": [DIM2]}), m=GUARDED)
    assert [(f.value, f.unit) for f in found if f.kind == "value"] == [(D(5), "EUR"), (D(9), "USD")]
    assert kinds(found) == {"value", "row_count"}


def test_a_guarded_measure_with_one_currency_is_normal_and_an_unguarded_one_needs_no_unit():
    assert of(facts(cats(*THREE, columns=[CAT, measure(unit="EUR")]), m=GUARDED), "total") == [(None, D(100))]
    found = facts(cats(*THREE, columns=[CAT, measure(unit=None)]), m=TYPES["distinct_count"])
    assert of(found, "largest") == [("A", D(60))]


def test_comparison_across_two_currencies_is_not_made():
    rows = [{DIM: "A", M: D(2), f"{M}__baseline": D(1)}]
    base = Col(f"{M}__baseline", M, "Amount (baseline)", "USD", "derived", period=PREV)
    found = facts(run_of(rows, [CAT, measure(unit="EUR"), base]), m=GUARDED)
    assert not kinds(found) & {"diff", "pct_change"}


# ---------- derived values of the engine (two sides) ----------
def two_sides(unit_b="u", **exts):
    cols = [measure(side="v"), measure(M2, member=M2, unit=unit_b, side="w", name="Cost")]
    derived = {f"diff:{M}": 4.0, f"pct_diff:{M}": 0.4, f"ratio:{M}": 1.4, f"sum:{M}": 24.0}
    return facts(scalar(cols, {M: D(14), M2: D(10)}, ir={"measures": [M]}, derived=derived), **exts)


def test_engine_derived_values_are_reused():
    found = two_sides()
    assert of(found, "diff") == [(None, D("4.0"))] and of(found, "pct_change") == [(None, D("0.4"))]
    ratio = next(f for f in found if f.label == "ratio")
    assert (ratio.kind, ratio.value, ratio.unit, ratio.measure) == ("value", D("1.4"), "pct", "Amount / Cost")
    assert of(found, "total") == [(None, D("24.0"))]
    assert [f.side for f in found if f.kind == "value" and f.label is None] == ["v", "w"]


def test_two_units_give_only_a_ratio():
    found = two_sides("h", n={"additivity": "additive", "unit": "h"})
    assert not kinds(found) & {"diff", "pct_change", "total"}
    assert [f.unit for f in found if f.label == "ratio"] == [None]       # the direction of "u / h" is not known


def test_two_currencies_give_no_ratio_either():
    found = two_sides("USD", n={**GUARDED, "unit": "USD"})
    assert kinds(found) == {"value"} and not [f for f in found if f.label == "ratio"]


def test_no_sum_of_a_measure_that_does_not_add():
    assert of(two_sides(n=TYPES["average"]), "total") == []


def test_two_sides_with_the_same_measure_give_a_value_each():
    """Each side total has its own column, also with the same view and period (two segments)."""
    cols = [measure(f"a:{M}", name="Amount (Side a)", side="v"), measure(f"b:{M}", name="Amount (Side b)", side="v")]
    found = facts(scalar(cols, {f"a:{M}": D(14), f"b:{M}": D(10)}, derived={f"diff:{M}": 4}))
    assert [(f.value, f.measure) for f in found if f.kind == "value"] == [
        (D(14), "Amount (Side a)"), (D(10), "Amount (Side b)")]
    assert of(found, "diff") == [(None, D(4))]


def test_a_known_baseline_gives_the_direction_of_a_derived_value():
    """The baseline is the first column here: the names and the units are "compared side / baseline"."""
    cols = [measure(side="v", baseline=True), measure(M2, member=M2, unit="h", side="w", name="Cost")]
    ratio, = [f for f in facts(scalar(cols, {M: D(10), M2: D(20)}, derived={f"ratio:{M}": 2.0}),
                               n={"additivity": "additive", "unit": "h"}) if f.label == "ratio"]
    assert (ratio.measure, ratio.unit) == ("Cost / Amount", "h / u")


def test_stitched_rows_use_the_engine_columns():
    cols = [CAT, measure(f"a:{M}", side="v"), measure(f"b:{M2}", member=M2, name="Cost", side="w"),
            Col("diff", None, "Diff", "u", "derived")]
    rows = [{DIM: "A", f"a:{M}": D(9), f"b:{M2}": D(4), "in_a": 1, "diff": 5.0},
            {DIM: "B", f"a:{M}": D(1), f"b:{M2}": D(4), "in_a": 1, "diff": -3.0}]
    found = facts(run_of(rows, cols))
    assert of(found, "diff") == [("A", D("5.0")), ("B", D("-3.0"))]
    assert of(found, "biggest_rise") == [("A", D("5.0"))] and of(found, "biggest_fall") == [("B", D("-3.0"))]
    assert [(f.side, f.value) for f in found if f.kind == "total"] == [("v", D(10)), ("w", D(8))]


def test_sides_without_an_op_give_only_their_values():
    cols = [measure(f"a:{M}", side="v"), measure(f"b:{M}", side="v", period=PREV)]
    found = facts(scalar(cols, {f"a:{M}": D(14), f"b:{M}": D(10)}))
    assert [(f.kind, f.value, f.period) for f in found] == [("value", D(14), YEAR), ("value", D(10), PREV)]


def test_three_sides_give_no_derived_fact():
    cols = [measure(side="v"), measure(M2, member=M2, name="Cost", side="w"),
            measure("ds.k", member=M, name="Other", side="x")]
    found = facts(scalar(cols, {M: D(3), M2: D(2), "ds.k": D(1)}, derived={f"diff:{M}": 1}))
    assert kinds(found) == {"value"}


# ---------- time series ----------
def series(*values, partial=(), no_data=(), **kw):
    months = ["2030-01-01", "2030-02-01", "2030-03-01"]
    rows = [{"bucket": b, M: v} for b, v in zip(months, values)]
    return run_of(rows, [BUCKET, measure()], ir={"dimensions": [], "time_grain": "month"},
                  meta={"partial_period_buckets": list(partial)}, no_data=no_data, **kw)


FEB, MAR = (date(2030, 2, 1), date(2030, 3, 1)), (date(2030, 3, 1), date(2030, 4, 1))


def test_time_series_rise_and_fall_between_buckets():
    found = facts(series(D(10), D(25), D(5)))
    rise, = [f for f in found if f.kind == "biggest_rise"]
    fall, = [f for f in found if f.kind == "biggest_fall"]
    assert (rise.value, rise.period, rise.subject) == (D(15), FEB, (("Date", "2030-02-01"),))
    assert (fall.value, fall.period) == (D(-20), MAR)
    assert of(found, "largest") == [("2030-02-01", D(25))] and of(found, "total") == [(None, D(40))]
    assert not kinds(found) & {"rank", "share", "gap_to_next"}


def test_a_partial_bucket_is_not_a_fall_or_a_smallest():
    found = facts(series(D(10), D(25), D(5), partial=["2030-03-01"]))
    assert of(found, "biggest_fall") == [] and of(found, "smallest") == []
    assert of(found, "largest") == [("2030-02-01", D(25))]
    assert [f.label for f in found if f.kind == "value"] == [None, None, "partial period"]


def test_a_partial_bucket_above_the_others_stops_the_largest():
    found = facts(series(D(10), D(25), D(30), partial=["2030-03-01"]))
    assert of(found, "largest") == [] and of(found, "smallest") == [("2030-01-01", D(10))]


def test_no_change_is_bridged_over_a_bucket_without_a_value():
    assert not kinds(facts(series(D(10), None, D(30)))) & {"biggest_rise", "biggest_fall"}


def test_the_first_bucket_is_clipped_to_the_range():
    shaped = series(D(1), D(2))
    clipped = (date(2030, 1, 15), date(2030, 4, 1))
    shaped.columns = [Col("bucket", TIME, "Date", None, "time", period=clipped), measure(period=clipped)]
    first = next(f for f in facts(shaped) if f.kind == "value")
    assert first.period == (date(2030, 1, 15), date(2030, 2, 1)) and first.label == "partial period"
    # half a month against a full one is no rise, and half a month is not the smallest
    assert not kinds(facts(shaped)) & {"biggest_rise", "smallest"}


# ---------- order, ids and the limit ----------
def test_same_input_gives_the_same_ids_and_order():
    assert facts(cats(*THREE), compared(run_id="r2")) == facts(cats(*THREE), compared(run_id="r2"))
    found = facts(cats(*THREE), compared(run_id="r2"))
    assert len({f.id for f in found}) == len(found)
    assert next(f.id for f in found if f.kind == "total") == "r1:total:1"


def test_order_is_asked_then_totals_extremes_changes_and_others():
    found = facts(cats(*THREE), compared(run_id="r2"))
    order = [f.kind for f in found]
    assert set(order[:5]) == {"diff", "pct_change"}                       # asked for: the comparison
    assert order[5:7] == ["total", "total"]
    assert set(order[7:11]) == {"largest", "smallest"}
    assert order[11:14] == ["biggest_rise", "biggest_rise", "biggest_fall"]


def test_the_limit_cuts_after_the_order_and_keeps_the_ids():
    everything = facts(cats(*THREE))
    assert facts(cats(*THREE), limit=3) == everything[:3]
    assert [f.kind for f in everything[:3]] == ["total", "largest", "smallest"]
    assert LIMITS.max_facts_per_card > 0


# ---------- the change over the whole trend ----------
def overall(found):
    return [(f.value, f.period, f.subject) for f in found if f.kind == "diff" and f.label == "first to last bucket"]


def test_overall_change_uses_the_first_and_the_last_complete_bucket():
    assert overall(facts(series(D(10), D(25), D(5)))) == [(D(-5), YEAR, ())]
    assert overall(facts(series(D(10), D(25), D(30), partial=["2030-03-01"]))) == [(D(15), (YEAR[0], FEB[1]), ())]
    assert overall(facts(series(D(10), D(25), None, no_data=["2030-03-01"]))) == [(D(15), (YEAR[0], FEB[1]), ())]


def test_no_overall_change_without_two_complete_buckets_or_on_a_cut_result():
    assert overall(facts(series(D(10), D(25), partial=["2030-02-01"]))) == []
    assert overall(facts(series(D(10), D(25), D(5), partial=["2030-01-01", "2030-03-01"]))) == []
    cut = series(D(10), D(25), D(5))
    cut.run = cut.run.model_copy(update={"rows_meta": RowsMeta(row_count=3, truncated=True, grand_total=None)})
    assert overall(facts(cut)) == []
