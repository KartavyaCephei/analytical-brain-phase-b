"""v1.1 Task 15 (CMP-5, CMP-6, CMP-9): two periods or two segments over time, matched by position in the period.

First part: pure (B6, split, the real run_crossview over a fake engine that answers each side, shape, visuals, facts and
number check). Second part: the made-up companies through the real engine, against hand-written SQL."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import psycopg
import pytest

from phase_b import config
from phase_b.contracts.ir import Compare, Filter, Having, IRv1, Rank, TimeRange
from phase_b.contracts.s1_ext import CalendarConfig
from phase_b.engine import capabilities as cap
from phase_b.engine.base import EngineResult
from phase_b.engine.bucket_position import bucket_offset, buckets_of
from phase_b.flow.b10_shape import TIME_KEY, baseline_col
from phase_b.flow.disclosures import NOTE
from phase_b.flow.facts import build_facts
from phase_b.flow.step_narrate import _check_result
from phase_b.trace.vocabulary import ALL_CODES
from tests.fixtures import world4d_shape as w
from tests.fixtures import helpers as h
from tests.test_step4d_shape_step import gctx_of
from tests.test_v11_companies import published, warehouses       # noqa: F401  (fixtures)
from tests.test_v11_compare import (CODE, M, SEG, SOURCE, absolute, ask, compare_ir, refused, run_plans,
                                    world)        # noqa: F401  (world: fixture)

D = date
DAY = "events_a.date_a"
BEFORE = baseline_col(TIME_KEY)
BASE = f"{M}__baseline"
Q1, Q1_BEFORE = (D(2025, 1, 1), D(2025, 4, 1)), (D(2024, 1, 1), D(2024, 4, 1))
FEB, JAN = (D(2025, 2, 1), D(2025, 3, 1)), (D(2025, 1, 1), D(2025, 2, 1))


class Sides:
    """A fake engine: the rows (dimensions..., day, value) of each side, by the start of its period or its filter value."""
    dialect = "postgres"

    def __init__(self, manifest, rows, units=(), cut=()):
        self.manifest, self.rows, self.units, self.cut, self.calls = manifest, rows, dict(units), cut, []

    def _manifest(self, ctx, user):
        return self.manifest

    async def run(self, ir, user, ctx, *, today=None, **kw):
        if ir.limit is not None:                                    # the check after an empty answer
            return EngineResult([], [], "empty")
        assert not ir.having and not ir.order_by and ir.compare is None     # a complete side
        self.calls.append(ir)
        key = ir.filters[-1].values[0] if ir.filters else ir.time.start
        rows = [(*r[:-2], datetime(*r[-2].timetuple()[:3]) if r[-2] else None, r[-1]) for r in self.rows.get(key, [])]
        return EngineResult(rows, [*ir.dimensions, DAY, *ir.measures], "ok" if rows else "empty",
                            truncated=key in self.cut, guard_units=self.units.get(key, {}))


def two_periods(now, before, **kw) -> IRv1:
    compare = Compare(kind="arbitrary_periods", period_a=absolute(now), period_b=absolute(before), **kw.pop("cmp", {}))
    return compare_ir(compare, **{"time": None, "time_grain": "month", **kw})


def trend(ir, rows, *, today=D(2025, 8, 1), fixture="alpha", **kw):
    ctx = w.ctx(fixture, None)
    return run_plans(ctx, gctx_of(ctx), Sides(ctx.manifest, rows, **kw), [ir], today)


def pairs(out, *more):
    """(this date, other date, value, other value, difference) of each shown row."""
    return [tuple(r[k] for k in (*more, TIME_KEY, BEFORE, M, BASE, f"diff:{M}")) for r in out.sr.rows]


def months(year, **values):
    names = dict(jan=1, feb=2, mar=3, apr=4, may=5, jun=6, jul=7, aug=8, sep=9)
    return [(D(year, names[k], 1), v) for k, v in values.items()]


def notes(out):
    return {k.removeprefix(NOTE) for k in out.runs[0].derived_labels if k.startswith(NOTE)}


FULL = {Q1[0]: months(2025, jan=10.0, feb=20.0, mar=30.0), Q1_BEFORE[0]: months(2024, jan=5.0, feb=8.0, mar=40.0)}


# ================================================================ matched by position (CMP-5)
def test_a_missing_month_does_not_move_the_later_months():
    out = trend(two_periods(Q1, Q1_BEFORE), {**FULL, Q1_BEFORE[0]: months(2024, mar=40.0, jan=5.0)})
    assert pairs(out) == [("2025-01-01", "2024-01-01", 10.0, 5.0, 5.0), ("2025-02-01", "2024-02-01", 20.0, 0, 20.0),
                          ("2025-03-01", "2024-03-01", 30.0, 40.0, -10.0)]
    assert notes(out) == set()
    out = trend(two_periods(Q1, Q1_BEFORE), {**FULL, Q1[0]: months(2025, jan=10.0, mar=30.0)})
    assert pairs(out)[1:] == [("2025-02-01", "2024-02-01", 0, 8.0, -8.0), ("2025-03-01", "2024-03-01", 30.0, 40.0, -10.0)]
    # on neither side: the month is there
    out = trend(two_periods(Q1, Q1_BEFORE), {k: [v[0], v[2]] for k, v in FULL.items()})
    assert pairs(out)[1] == ("2025-02-01", "2024-02-01", 0, 0, 0) and notes(out) == set()


@pytest.mark.parametrize("why", ["not_additive", "null_in_the_data", "time_filter"])
def test_a_month_that_is_not_an_empty_month_of_a_sum_stays_blank(why):
    """0 is only for a sum over no rows: not for an average, a value that is NULL, or a month a filter removed."""
    ir, rows = two_periods(Q1, Q1_BEFORE), {**FULL, Q1_BEFORE[0]: months(2024, jan=5.0, mar=40.0)}
    if why == "null_in_the_data":
        rows[Q1_BEFORE[0]] = months(2024, jan=5.0, feb=None, mar=40.0)
    elif why == "time_filter":
        ir = two_periods(Q1, Q1_BEFORE, filters=[Filter(member=DAY, op="neq", values=["2024-02-01"])])
        rows = {"2024-02-01": FULL[Q1[0]][::2]}

    def average(doc, name):
        h.ext_data(h.metric(doc, *M.split(".")))["additivity"] = "non_additive"

    ctx = w.ctx("alpha", None, *([average] if why == "not_additive" else []))
    out = run_plans(ctx, gctx_of(ctx), Sides(ctx.manifest, rows), [ir], D(2025, 8, 1))
    got = {r[0]: r[2:] for r in pairs(out)}
    if why == "time_filter":
        assert "2025-02-01" not in got
    else:
        assert got["2025-02-01"] == (20.0, None, None) and notes(out) == {"one_side_only"}


def test_the_same_period_last_year_by_month():
    out = trend(compare_ir(time=absolute(Q1), time_grain="month"), FULL)
    assert [r[4] for r in pairs(out)] == [5.0, 12.0, -10.0] and pairs(out)[0][:2] == ("2025-01-01", "2024-01-01")
    assert [c.time.start for c in out.engine.calls] == [Q1[0], Q1_BEFORE[0]]


@pytest.mark.parametrize("now,before", [(FEB, JAN), (JAN, FEB)])
def test_periods_of_28_and_31_days(now, before):
    """The days 29 to 31 stay visible with no change, no date on the short side, and a note."""
    rows = {p[0]: [(p[0] + timedelta(days=i), float(i + k)) for i in range((p[1] - p[0]).days)]
            for p, k in ((now, 1), (before, 3))}
    got = pairs(trend(two_periods(now, before, time_grain="day"), rows))
    out = trend(two_periods(now, before, time_grain="day"), rows)
    assert len(got) == 31 and all(r[4] == -2.0 for r in got[:28])
    assert got[0][:2] == (now[0].isoformat(), before[0].isoformat())
    for i, r in enumerate(got[28:], 28):
        extra = (D(2025, 1, 1) + timedelta(days=i)).isoformat()
        assert r == ((None, extra, None, i + 3.0, None) if now == FEB else (extra, None, i + 1.0, None, None))
    assert notes(out) == {"periods_differ"}
    chart, = out.card.charts
    assert len(chart.data.rows) == 31 and len(out.card.tables[0].data.rows) == 31


def test_a_first_week_that_begins_before_the_period():
    """1 April 2025 is a Tuesday (week of 31 March), 1 April 2024 a Monday: position 0 on both sides."""
    now, before = (D(2025, 4, 1), D(2025, 4, 15)), (D(2024, 4, 1), D(2024, 4, 15))
    rows = {now[0]: [(D(2025, 3, 31), 1.0), (D(2025, 4, 7), 2.0), (D(2025, 4, 14), 3.0)],
            before[0]: [(D(2024, 4, 1), 4.0), (D(2024, 4, 8), 5.0)]}
    out = trend(two_periods(now, before, time_grain="week"), rows)
    assert pairs(out) == [("2025-03-31", "2024-04-01", 1.0, 4.0, -3.0), ("2025-04-07", "2024-04-08", 2.0, 5.0, -3.0),
                          ("2025-04-14", None, 3.0, None, None)]
    assert notes(out) == {"periods_differ", "uneven_buckets"}      # 6 days against 7
    # no change of an incomplete week is a fact
    assert [(f.value, f.period) for f in build_facts(out.info, [out.sr], limit=99) if f.kind == "diff"
            and f.label is None] == [(-3, (D(2025, 4, 7), D(2025, 4, 14)))]


def calendar(kind="gregorian", start=1, week="mon"):
    return CalendarConfig(type=kind, fiscal_year_start_month=start, fiscal_year_label="end_year", week_start=week,
                          timezone="UTC")


def test_the_buckets_of_a_period_are_in_the_order_of_their_offset():
    cases = [("week", calendar(week=d), D(2020, 1, 1), D(2021, 1, 1)) for d in ("mon", "sun")]
    cases += [(g, calendar("fiscal_month", m), D(2024, 1, 15), D(2026, 3, 2)) for m in range(1, 13)
              for g in ("month", "quarter", "year")]
    for grain, cal, start, end in cases:
        found = buckets_of(start, end, grain, cal)
        assert found[0] <= start and found[-1] < end
        assert [bucket_offset(b, start, grain, cal) for b in found] == list(range(len(found)))
    assert len(buckets_of(D(2020, 1, 1), D(2021, 1, 1), "week", calendar())) == 53
    assert buckets_of(D(2024, 5, 9), D(2024, 9, 1), "quarter", calendar("fiscal_month", 2)) == [D(2024, 5, 1), D(2024, 8, 1)]


# ================================================================ no data yet, one side, no side
def test_no_data_yet_stays_no_data_yet():
    year, last = (D(2025, 1, 1), D(2025, 10, 1)), (D(2024, 1, 1), D(2024, 10, 1))
    rows = {year[0]: months(2025, jun=6.0, jul=7.0), last[0]: months(2024, jun=1.0, jul=2.0, aug=3.0)}
    out = trend(two_periods(year, last), rows, today=D(2025, 7, 10))
    got = {r[0]: r[2:] for r in pairs(out)}
    assert got["2025-05-01"] == (0, 0, 0) and got["2025-08-01"] == (None, 3.0, None) and got["2025-09-01"] == (None, 0, None)
    assert out.sr.no_data_buckets == ("2025-08-01", "2025-09-01")
    assert out.runs[0].rows_meta.partial_period_buckets == ["2025-07-01"]
    assert out.runs[0].rows_meta.gap_filled_buckets == [] and "periods_differ" not in notes(out)
    assert "uneven_buckets" in notes(out)                       # July so far against the whole of July
    diffs = [f.period for f in build_facts(out.info, [out.sr], limit=99) if f.kind == "diff" and f.label is None]
    assert diffs == [(D(2025, 6, 1), D(2025, 7, 1))]           # a change from 0 has a label: no % change


def test_an_open_period_against_the_same_days_has_no_note():
    now, before = (D(2025, 6, 1), D(2025, 7, 11)), (D(2024, 6, 1), D(2024, 7, 11))
    out = trend(two_periods(now, before), {now[0]: months(2025, jun=6.0, jul=7.0), before[0]: months(2024, jun=1.0, jul=2.0)},
                today=D(2025, 7, 10))
    assert [r[4] for r in pairs(out)] == [5.0, 5.0] and notes(out) == set()


@pytest.mark.parametrize("missing", [Q1, Q1_BEFORE])
def test_a_side_without_rows_is_blank(missing):
    out = trend(two_periods(Q1, Q1_BEFORE), {k: v for k, v in FULL.items() if k != missing[0]})
    have = [[v for _, v in FULL[p[0]]] if p != missing else [None] * 3 for p in (Q1, Q1_BEFORE)]
    assert out.card.status == "ok" and [r[2:] for r in pairs(out)] == [(a, b, None) for a, b in zip(*have)]


def test_no_rows_on_both_sides_is_an_empty_answer():
    assert trend(two_periods(Q1, Q1_BEFORE), {}).card.status == "empty"


# ================================================================ with a breakdown (CMP-4, CMP-8)
def test_each_category_has_its_own_months_in_time_order():
    rows = {Q1[0]: [("s2", D(2025, 3, 1), 9.0), ("s1", D(2025, 2, 1), 1.0), ("s2", D(2025, 1, 1), 4.0)],
            Q1_BEFORE[0]: [("s1", D(2024, 2, 1), 3.0), ("s2", D(2024, 3, 1), 5.0), ("s3", D(2024, 1, 1), 7.0)]}
    out = trend(two_periods(Q1, Q1_BEFORE, dimensions=[SEG]), rows)
    assert pairs(out, SEG) == [
        ("s2", "2025-01-01", "2024-01-01", 4.0, 0, 4.0), ("s2", "2025-03-01", "2024-03-01", 9.0, 5.0, 4.0),
        ("s1", "2025-02-01", "2024-02-01", 1.0, 3.0, -2.0), ("s3", "2025-01-01", "2024-01-01", None, 7.0, None)]
    assert out.card.charts == [] and out.card.kpi_cards == []           # one line cannot hold three categories
    assert len(out.card.tables[0].data.rows) == 4


@pytest.mark.parametrize("month", [1, 2])
def test_names_that_differ_only_by_case_are_refused_also_in_another_month(month):
    rows = {Q1[0]: [("abc", D(2025, 1, 1), 1.0)], Q1_BEFORE[0]: [("ABC ", D(2024, month, 1), 2.0)]}
    out = trend(two_periods(Q1, Q1_BEFORE, dimensions=[SEG]), rows)
    assert (out.card.status, out.runs[0].error_code, out.sr) == ("not_covered", "merge_key_ambiguous", None)


# ================================================================ segments, group filter, order, limit
def segments(**kw) -> IRv1:
    left, right = (Filter(member=CODE, op="eq", values=[v]) for v in ("code_1", "code_2"))
    return compare_ir(Compare(kind="segments", filter_left=[left], filter_right=[right]),
                      **{"time": absolute(Q1), "time_grain": "month", **kw})


@pytest.mark.parametrize("all_time", [False, True])
def test_two_segments_are_matched_on_the_same_dates(all_time):
    rows = {"code_1": months(2025, feb=2.0, mar=3.0), "code_2": months(2025, jan=1.0, mar=5.0)}
    if all_time:
        rows["code_2"].append((None, 6.0))                      # rows without a date
    time = TimeRange(kind="all_time") if all_time else absolute(Q1)
    out = trend(segments(time=time), rows)
    assert [(r[TIME_KEY], r[M], r[BASE], r[f"diff:{M}"]) for r in out.sr.rows] == [
        ("2025-01-01", 0, 1.0, -1.0), ("2025-02-01", 2.0, 0, 2.0), ("2025-03-01", 3.0, 5.0, -2.0),
        *([(None, None, 6.0, None)] if all_time else [])]
    assert all(BEFORE not in r for r in out.sr.rows) and "periods_differ" not in notes(out)
    if not all_time:
        found = [(f.value, f.period) for f in build_facts(out.info, [out.sr], limit=99) if f.label == "baseline"]
        assert (5, (D(2025, 3, 1), D(2025, 4, 1))) in found


def test_a_group_filter_an_order_and_a_limit_read_the_joined_rows():
    ir = two_periods(Q1, Q1_BEFORE)
    keep = trend(ir.model_copy(update={"having": [Having(measure=M, op="gt", values=[15.0])]}), FULL)
    assert [r[0] for r in pairs(keep)] == ["2025-02-01", "2025-03-01"]          # January is not put back
    by_change = ir.model_copy(update={"order_by": [("diff", "desc")]})
    out = trend(by_change, FULL)
    assert [r[4] for r in pairs(out)] == [12.0, 5.0, -10.0]
    assert [r[0] for r in out.card.charts[0].data.rows] == ["2025-01-01", "2025-02-01", "2025-03-01"]   # a line is in time order
    assert [r[0] for r in pairs(trend(ir.model_copy(update={"order_by": [(DAY, "desc")]}), FULL))] == [
        "2025-03-01", "2025-02-01", "2025-01-01"]
    cut = trend(ir.model_copy(update={"limit": 2}), FULL)
    assert [r[0] for r in pairs(cut)] == ["2025-01-01", "2025-02-01"] and cut.card.tables[0].truncated
    assert "rows_truncated" in notes(cut)


# ================================================================ both dates are shown (CMP-9), and the number check
def test_the_table_the_chart_and_the_facts_have_both_dates():
    from ui_b.render import chart_plan

    out = trend(two_periods(Q1, Q1_BEFORE), FULL)
    chart, table = out.card.charts[0], out.card.tables[0]
    assert chart.data.columns == [TIME_KEY, BEFORE, M, BASE]
    assert chart.data.rows[1] == ["2025-02-01", "2024-02-01", 20.0, 8.0]
    assert table.data.rows[1] == ["2025-02-01", "2024-02-01", 20.0, 8.0, 12.0, 1.5]
    labels = table.data.column_labels
    assert len(set(labels.values())) == len(table.data.columns) and "2024-01-01 to 2024-03-31" in labels[BEFORE]
    assert "2025-01-01 to 2025-03-31" in chart.subtitle and "2024-01-01 to 2024-03-31" in chart.subtitle
    drawn = chart_plan(chart, None)
    assert drawn.y == [M, BASE] and list(drawn.frame[drawn.x])[1] == "2025-02-01 / 2024-02-01"

    found = build_facts(out.info, [out.sr], limit=99)
    value = {(f.value, f.period, f.subject[-1][1]) for f in found if f.kind == "value"}
    assert {(20, (D(2025, 2, 1), D(2025, 3, 1)), "2025-02-01"), (8, (D(2024, 2, 1), D(2024, 3, 1)), "2024-02-01")} <= value
    for text, good in (("In February 2024 the value was 8.", True), ("In February 2025 the value was 20.", True),
                       ("In February 2025 the value was 8.", False), ("In March 2024 the value was 8.", False),
                       # a month without a year is a month of both periods: the plain value is the asked one
                       ("In February the value was 20.", True), ("In February the value was 8.", False)):
        assert _check_result(text, [out.sr], out.ctx).ok is good, text


# ================================================================ what is refused
def test_what_a_trend_of_two_periods_cannot_do_is_refused(monkeypatch):
    ir = two_periods(Q1, Q1_BEFORE)
    refused(trend(ir.model_copy(update={"rank": Rank(by=M, n=2)}), FULL), cap.RANK_WITH_TIME_GRAIN)
    always = TimeRange(kind="all_time")
    for first in (absolute(Q1), always):                                # no first month to count from
        no_start = compare_ir(Compare(kind="arbitrary_periods", period_a=first, period_b=always), time=None,
                              time_grain="month")
        out = trend(no_start, FULL)
        assert (out.card.status, out.runs[0].error_code, out.engine.calls) == ("not_covered", "incompatible_grain", [])
    out = trend(ir, FULL, cut=(Q1_BEFORE[0],))
    assert (out.card.status, out.runs[0].error_code, out.sr) == ("not_covered", "cross_fact_truncated_v1_1", None)
    units = {p[0]: {(M, "currency"): frozenset([c])} for p, c in ((Q1, "USD"), (Q1_BEFORE, "EUR"))}
    out = trend(ir, FULL, units=units)
    assert (out.card.status, out.runs[0].error_code, out.sr) == ("not_covered", "mixed_currency", None)
    assert cap.REFUSALS[cap.COMPARE_TREND].planner not in cap.prompt_rules()
    monkeypatch.setattr(config, "FEATURES_OFF", frozenset({"compare_trend"}))
    refused(trend(ir, FULL), cap.COMPARE_TREND)
    assert cap.REFUSALS[cap.COMPARE_TREND].planner in cap.prompt_rules()


def test_the_new_notes_are_known_codes():
    assert {"periods_differ", "one_side_only", "uneven_buckets"} <= ALL_CODES


# ================================================================ the real engine (needs the database and Cube)
# company, grain, period, baseline: a missing month (no orders before February), a 28 against 31 day month, weeks
REAL = [("shop", "month", (D(2025, 2, 1), D(2025, 6, 1)), (D(2024, 12, 1), D(2025, 4, 1))),
        ("shop", "day", FEB, (D(2025, 3, 1), D(2025, 4, 1))),
        ("subscription", "week", (D(2024, 1, 3), D(2024, 3, 1)), (D(2023, 1, 1), D(2023, 3, 1))),
        ("hospital", "day", (D(2025, 4, 6), D(2025, 4, 11)), (D(2025, 4, 1), D(2025, 4, 6)))]


def positions_by_hand(world, period, grain, grouped):        # noqa: F811
    """{(group, position): value} of one side. The position is counted in SQL from the bucket of the first day."""
    value, group, day, table = SOURCE[world.name][3:]
    shift = " + interval '1 day'" if world.name == "subscription" and grain == "week" else ""      # its weeks begin on Sunday
    first, this = f"date_trunc('{grain}', %s::timestamp{shift})", f"date_trunc('{grain}', {day}::timestamp{shift})"
    at = f"EXTRACT(YEAR FROM {this}) * 12 + EXTRACT(MONTH FROM {this}) - EXTRACT(YEAR FROM {first}) * 12 " \
         f"- EXTRACT(MONTH FROM {first})" if grain == "month" else \
        f"EXTRACT(EPOCH FROM {this} - {first}) / 86400 / {7 if grain == 'week' else 1}"
    sql = f"SELECT {group if grouped else 'NULL'}, ({at})::int, {value} FROM {table} WHERE {day} >= %s AND {day} < %s " \
          "GROUP BY 1, 2"
    with psycopg.connect(world.dsn, autocommit=True) as conn:
        starts = (period[0],) * at.count("%s")
        return {(g, n): None if v is None else float(v) for g, n, v in conn.execute(sql, (*starts, *period))}


@pytest.mark.parametrize("grouped", [False, True], ids=["one_line", "breakdown"])
@pytest.mark.parametrize("world,case", [(c[0], c) for c in REAL], indirect=["world"], ids=[f"{c[0]}_{c[1]}" for c in REAL])
def test_a_trend_of_two_periods_equals_the_hand_written_sql(world, case, grouped):       # noqa: F811
    _, grain, now, before = case
    view, measure, dim = SOURCE[world.name][:3]
    a, b = (positions_by_hand(world, p, grain, grouped) for p in (now, before))
    assert a and b
    out = ask(world, two_periods(now, before, view=view, measures=[measure], dimensions=[dim] if grouped else [],
                                 time_grain=grain))
    assert out.card.status == "ok"
    cal = out.info.tenant.calendar
    seen = {}
    for r in out.sr.rows:
        at = {bucket_offset(D.fromisoformat(r[k]), p[0], grain, cal) for k, p in ((TIME_KEY, now), (BEFORE, before)) if r[k]}
        assert len(at) == 1                                             # both dates of a pair have one position
        x, y = (None if r[k] is None else float(r[k]) for k in (measure, f"{measure}__baseline"))
        assert (r[f"diff:{measure}"] is None) is (None in (x, y))
        assert None in (x, y) or float(r[f"diff:{measure}"]) == pytest.approx(x - y)
        seen[(r[dim] if grouped else None, *at)] = (x, y)
    empty = None if "/" in SOURCE[world.name][3] else 0             # an average over no rows has no value
    want = {}
    for k in {*a, *b}:              # a sum over an empty bucket is 0; blank when the period has no such bucket, or the
        want[k] = tuple(            # group has no row in the whole period
            side[k] if k in side else empty if k[1] < len(buckets_of(*p, grain, cal)) and k[0] in {g for g, _ in side}
            else None for side, p in ((a, now), (b, before)))
    assert {k: v for k, v in seen.items() if k in want} == {
        k: tuple(None if x is None else pytest.approx(x) for x in v) for k, v in want.items()}
    assert set(want) <= set(seen) and all(set(seen[k]) <= {0, None} for k in set(seen) - set(want))


@pytest.mark.parametrize("world", ["bank"], indirect=True)
def test_a_trend_of_a_stock_measure_equals_the_hand_written_sql(world):  # noqa: F811
    balance = "daily_position.balance_total"
    out = ask(world, two_periods((D(2025, 3, 12), D(2025, 3, 15)), (D(2025, 3, 10), D(2025, 3, 12)), view="deposits",
                                 measures=[balance], time_grain="day"))
    with psycopg.connect(world.dsn, autocommit=True) as conn:
        on = {d: float(v) for d, v in conn.execute(
            "SELECT position_date, SUM(closing_balance) FROM wh_bank.daily_position GROUP BY 1").fetchall()}
    got = [(r[TIME_KEY], r[BEFORE], r[balance], r[baseline_col(balance)]) for r in out.sr.rows]
    assert got == [("2025-03-12", "2025-03-10", on[D(2025, 3, 12)], on[D(2025, 3, 10)]),
                   ("2025-03-13", "2025-03-11", on[D(2025, 3, 13)], on[D(2025, 3, 11)]),
                   ("2025-03-14", None, None, None)]                    # no balance on 14 March: blank, never 0
