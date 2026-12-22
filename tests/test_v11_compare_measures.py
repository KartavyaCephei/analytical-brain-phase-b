"""v1.1 Task 25 (CMP-3 with several measures): one comparison shows, for EACH measure, both values, the difference and the
% change; as a total, a breakdown and a trend.

First part: pure (B6, split, the real run_crossview over a fake engine, shape, visuals, facts and number check). Second
part: made-up companies through the real engine, against hand-written SQL."""
from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import psycopg
import pytest

from phase_b.contracts.ir import Compare, Filter, Having, IRv1, Rank
from phase_b.contracts.plan import CrossFactCombine
from phase_b.contracts.run import QueryRun
from phase_b.engine import capabilities as cap
from phase_b.engine import unit_guard
from phase_b.engine.base import EngineResult
from phase_b.engine.crossview import CrossViewRefusal, dispatch
from phase_b.engine.deferred import single_view_code
from phase_b.flow import b4_plan, turn
from phase_b.flow.b14_answer import _notes_of
from phase_b.flow.b10_shape import TIME_KEY, baseline_col
from phase_b.flow.facts import build_facts
from phase_b.flow.naming import describe_columns
from phase_b.flow.step_narrate import _check_result
from phase_b.flow.steps import ShapedRun
from phase_b.index import policy
from phase_b.trace.vocabulary import ALL_CODES
from tests.fixtures import helpers as h
from tests.fixtures import world4d_shape as w
from tests.test_step4d_shape_step import gctx_of
from tests.test_v11_companies import published, warehouses       # noqa: F401  (fixtures)
from tests.test_v11_compare import (BEFORE, CODE, M, N, NOW, SEG, _other_unit, absolute, ask, compare_ir, run_plans,
                                    world)        # noqa: F401  (world: fixture)

D = date
TODAY = D(2025, 8, 1)
OPS = ("diff", "pct_diff")


class Sides:
    """A fake engine. `rows`: {start of the period, or the segment: [(dimensions..., day if asked, values...)]}."""
    dialect = "postgres"

    def __init__(self, manifest, rows, units=()):
        self.manifest, self.rows, self.units, self.calls = manifest, rows, dict(units), []

    def _manifest(self, ctx, user):
        return self.manifest

    async def run(self, ir, user, ctx, *, today=None, **kw):
        self.calls.append(ir)
        key = ir.filters[-1].values[0] if ir.filters else ir.time.start
        day = ["events_a.date_a"] if ir.time_grain else []
        rows = [tuple(datetime(*v.timetuple()[:3]) if isinstance(v, date) else v for v in r) for r in self.rows.get(key, [])]
        return EngineResult(rows, [*ir.dimensions, *day, *ir.measures], "ok" if rows else "empty", guard_units=self.units)


def run(ir, rows, *mutate, units=(), combine=None):
    ctx = w.ctx("alpha", None, *mutate)
    return run_plans(ctx, gctx_of(ctx), Sides(ctx.manifest, rows, units), ir if isinstance(ir, list) else [ir], TODAY,
                     combine=combine)


def two(**kw) -> IRv1:
    return compare_ir(measures=[M, N], **kw)


def of(measure, ops=OPS) -> list[str]:
    return [measure, baseline_col(measure), *(f"{op}:{measure}" for op in ops)]


def stock(doc, name):
    """Both measures are balances of one table: each side runs alone and code joins the rows (MEA-5)."""
    for m in (M, N):
        h.ext_data(h.metric(doc, *m.split("."))).update(additivity="semi_additive", semi_additive_rule="latest_snapshot")


def guarded(doc, name):
    for m, column in ((M, "region_code"), (N, "date_a")):
        h.ext_data(h.metric(doc, *m.split(".")))["currency_column"] = column


def facts(out, limit=99):
    return build_facts(out.info, [out.sr], limit=limit)


def passes(out, text):
    return _check_result(text, [out.sr], out.ctx).ok


def shown_notes(out):
    return " ".join(_notes_of(out.runs, out.ctx))


TOTALS = {NOW[0]: [(120.0, 30.0)], BEFORE[0]: [(80.0, 40.0)]}
GROUPS = {NOW[0]: [("s1", 30.0, 1.0), ("s2", 50.0, 9.0), ("s3", 5.0, 4.0)],
          BEFORE[0]: [("s1", 20.0, 4.0), ("s2", 100.0, 3.0), ("s4", 7.0, 2.0)]}
MONTHS = {NOW[0]: [(D(2025, 4, 1), 10.0, 1.0), (D(2025, 5, 1), 20.0, 2.0), (D(2025, 6, 1), 30.0, None)],
          BEFORE[0]: [(D(2024, 4, 1), 5.0, 4.0), (D(2024, 5, 1), 8.0, 8.0), (D(2024, 6, 1), 40.0, 6.0)]}


# ================================================================ a total
def test_a_total_has_both_values_the_difference_and_the_change_of_each_measure():
    out = run(two(), TOTALS, _other_unit)
    assert out.card.status == "ok" and len(out.engine.calls) == 2           # no statement for each measure
    cards = out.card.kpi_cards
    assert [k.data.columns[0] for k in cards] == [M, N, baseline_col(M), baseline_col(N)]
    assert [k.data.rows[0][0] for k in cards] == [120.0, 30.0, 80.0, 40.0]
    assert [k.measure for k in cards] == [M, N, M, N]
    assert cards[1].title == "Measure b (2025-04-01 to 2025-06-30) (unit_z)"
    table, = out.card.overflow_tables                                       # what is not in a card is in the table
    assert table.data.columns == [*of(M), *of(N)] and table.title == "Measure a / Measure b"
    assert table.data.rows == [[120.0, 80.0, 40.0, 0.5, 30.0, 40.0, -10.0, -0.25]]
    assert len(set(table.data.column_labels.values())) == 8
    found = {(f.kind, float(f.value), f.unit) for f in facts(out) if f.kind in ("diff", "pct_change")}
    assert found == {("diff", 40.0, "unit_a"), ("pct_change", 0.5, "pct"), ("diff", -10.0, "unit_z"), ("pct_change", -0.25, "pct")}


@pytest.mark.parametrize("text,good", [("Measure a rose by 50% and Measure b fell by 25%.", True),
                                       ("Measure a rose by 40. Measure b fell by 10.", True),
                                       ("Measure b rose by 50%.", False), ("Measure a fell by 25%.", False),
                                       ("Measure b rose by 40.", False)])
def test_the_number_check_knows_which_measure_changed(text, good):
    assert passes(run(two(), TOTALS), text) is good


def test_each_measure_has_its_own_ratio_and_no_mixed_fact():
    ops = ["ratio", "abs_diff", "sum"]
    out = run(two(compare=Compare(kind="same_period_last_year", ops=ops)), TOTALS)
    assert {k: v for k, v in out.runs[0].derived_metrics.items() if k.startswith("ratio")} == {f"ratio:{M}": 1.5, f"ratio:{N}": 0.75}
    found = {(f.label, float(f.value)) for f in facts(out) if f.label in ("ratio", "sum", "absolute difference")}
    assert found == {("ratio", 1.5), ("ratio", 0.75), ("sum", 200.0), ("sum", 70.0), ("absolute difference", 40.0),
                     ("absolute difference", 10.0)}
    assert not any("/" in f.measure for f in facts(out))
    refused = run(two(compare=Compare(kind="same_period_last_year", ops=["sum"])), TOTALS,
                  lambda doc, name: h.ext_data(h.metric(doc, *N.split("."))).update(additivity="non_additive"))
    assert (refused.card.status, refused.runs[0].error_code) == ("not_covered", cap.NON_ADDITIVE_OP)


def test_a_missing_value_belongs_to_its_own_measure():
    out = run(two(), {NOW[0]: [(None, 30.0)], BEFORE[0]: [(80.0, None)]})
    labels = out.runs[0].derived_labels
    assert out.card.status == "ok" and set(out.runs[0].derived_metrics.values()) == {None}
    assert labels[f"diff:{M}"] != labels[f"diff:{N}"] and "baseline" in labels[f"diff:{N}"]


# ================================================================ units and currencies stay with their measure
def test_two_measures_may_have_two_currencies_but_one_measure_may_not():
    units = {(M, "currency"): frozenset(["USD"]), (N, "currency"): frozenset(["EUR"])}
    out = run(two(), TOTALS, guarded, units=units)
    assert out.card.status == "ok"
    assert {c.key: c.unit for c in out.sr.columns} == {M: "USD", baseline_col(M): "USD", f"diff:{M}": "USD", f"pct_diff:{M}": None,
                                                       N: "EUR", baseline_col(N): "EUR", f"diff:{N}": "EUR", f"pct_diff:{N}": None}
    assert {(float(f.value), f.unit) for f in facts(out) if f.kind == "diff"} == {(40.0, "USD"), (-10.0, "EUR")}
    mixed = units | {(N, "currency"): frozenset(["EUR", "USD"])}
    for ir, rows in ((two(), TOTALS), (two(time_grain="month"), MONTHS)):
        out = run(ir, rows, guarded, units=mixed)
        assert (out.card.status, out.runs[0].error_code, out.sr) == ("not_covered", "mixed_currency", None)
    # also when the other side has no rows and so no currency
    assert unit_guard.joined_code([mixed, {}], one_for_all=True, each=True) == "mixed_currency"
    assert unit_guard.joined_code([units, {}], one_for_all=True, each=True) is None


def test_points_and_percent_are_kept_apart():
    points = lambda doc, name: h.ext_data(h.metric(doc, *N.split("."))).update(change_unit="pp")       # noqa: E731
    out = run(two(), {NOW[0]: [(120.0, 0.30)], BEFORE[0]: [(80.0, 0.25)]}, points)
    assert out.runs[0].derived_metrics[f"pct_diff:{N}"] == pytest.approx(0.05)          # points, not 20 %
    assert {(f.kind, f.unit) for f in facts(out) if f.kind in ("diff", "pct_change")} == {
        ("diff", "unit_a"), ("pct_change", "pct"), ("diff", "pp")}


# ================================================================ a breakdown
def test_a_breakdown_has_every_column_and_one_chart_for_each_measure():
    out = run(two(dimensions=[SEG]), GROUPS, stock, _other_unit)
    table, = out.card.tables
    assert table.data.columns == [SEG, *of(M), *of(N)]
    assert table.data.rows == [["s2", 50.0, 100.0, -50.0, -0.5, 9.0, 3.0, 6.0, 2.0],
                               ["s1", 30.0, 20.0, 10.0, 0.5, 1.0, 4.0, -3.0, -0.75],
                               ["s3", 5.0, None, None, None, 4.0, None, None, None],
                               ["s4", None, 7.0, None, None, None, 2.0, None, None]]
    assert [(c.kind, c.measure, c.series, c.title) for c in out.card.charts] == [
        ("bar_diverging", M, [f"diff:{M}"], "Measure a (unit_a)"), ("bar_diverging", N, [f"diff:{N}"], "Measure b (unit_z)")]
    assert out.card.charts[1].data.rows[0] == ["s2", 6.0]
    diffs = {(f.subject[0][1], f.measure.split(" (")[0], float(f.value)) for f in facts(out) if f.kind == "diff"}
    assert diffs == {("s2", "Measure a", -50.0), ("s1", "Measure a", 10.0), ("s2", "Measure b", 6.0), ("s1", "Measure b", -3.0)}


def test_a_change_without_a_measure_is_of_the_first_measure_and_the_card_says_so():
    ir = two(dimensions=[SEG])
    order = lambda **kw: run(ir.model_copy(update=kw), GROUPS, stock)       # noqa: E731
    keys = lambda out: [r[SEG] for r in out.sr.rows]                        # noqa: E731    diff of M: s1 10, s2 -50; of N: s1 -3, s2 6
    for part in (dict(order_by=[("diff", "desc")]), dict(rank=Rank(by="diff", n=2))):
        out = order(**part)
        assert keys(out)[:2] == ["s1", "s2"] and "Measure a" in shown_notes(out)
    out = order(having=[Having(measure="diff", op="gt", values=[0.0])])
    assert keys(out) == ["s1"] and "Measure a" in shown_notes(out)
    out = order(order_by=[(N, "desc")])                                     # a named measure needs no note
    assert keys(out) == ["s2", "s3", "s1", "s4"] and "Measure a" not in shown_notes(out)
    one = run(compare_ir(dimensions=[SEG], order_by=[("diff", "desc")]), {k: [r[:2] for r in v] for k, v in GROUPS.items()}, stock)
    assert keys(one)[0] == "s1" and "Measure a" not in shown_notes(one)
    assert "change_of_first_measure" in ALL_CODES


def test_a_long_breakdown_keeps_facts_of_every_measure():
    rows = {p: [(f"s{i}", float(i + k), float(2 * i + k)) for i in range(1, 60)] for p, k in ((NOW[0], 2), (BEFORE[0], 1))}
    found = [f.measure.split(" (")[0] for f in facts(run(two(dimensions=[SEG]), rows, stock), limit=40) if f.kind == "diff"]
    assert found.count("Measure a") == found.count("Measure b") > 5


# ================================================================ a trend
def test_a_trend_has_every_column_and_one_chart_for_each_measure():
    out = run(two(time_grain="month"), MONTHS)
    table, = out.card.tables
    assert table.data.columns == [TIME_KEY, baseline_col(TIME_KEY), *of(M), *of(N)]
    assert table.data.rows == [["2025-04-01", "2024-04-01", 10.0, 5.0, 5.0, 1.0, 1.0, 4.0, -3.0, -0.75],
                               ["2025-05-01", "2024-05-01", 20.0, 8.0, 12.0, 1.5, 2.0, 8.0, -6.0, -0.75],
                               ["2025-06-01", "2024-06-01", 30.0, 40.0, -10.0, -0.25, None, 6.0, None, None]]
    assert [(c.kind, c.measure, c.series) for c in out.card.charts] == [("line", m, [m, baseline_col(m)]) for m in (M, N)]
    assert out.card.charts[1].data.columns == [TIME_KEY, baseline_col(TIME_KEY), N, baseline_col(N)]
    assert passes(out, "In May 2025 Measure a rose by 12. In May 2025 Measure b fell by 6.")
    assert not passes(out, "In May 2025 Measure b rose by 12.")


def test_a_trend_inside_a_breakdown_is_a_table():
    rows = {k: [("s1", *r) for r in v] for k, v in MONTHS.items()}
    out = run(two(time_grain="month", dimensions=[SEG]), rows)
    assert out.card.charts == [] and out.card.tables[0].data.rows[0] == ["s1", "2025-04-01", "2024-04-01", 10.0, 5.0, 5.0, 1.0,
                                                                         1.0, 4.0, -3.0, -0.75]


def test_two_segments_with_two_measures():
    left, right = (Filter(member=CODE, op="eq", values=[v]) for v in ("code_1", "code_2"))
    out = run(two(compare=Compare(kind="segments", filter_left=[left], filter_right=[right])),
              {"code_1": [(5.0, 1.0)], "code_2": [(9.0, 4.0)]})
    assert [out.runs[0].derived_metrics[f"diff:{m}"] for m in (M, N)] == [-4.0, -3.0]


# ================================================================ what stays refused, and the planner text
def test_named_query_plans_with_several_measures_stay_refused():
    """The same view and the same measures, but the sides are two query plans: the pairs are not given."""
    irs = [compare_ir(None, measures=[M, N], time=absolute(p)) for p in (NOW, BEFORE)]
    combine = CrossFactCombine(side_indices=[0, 1], ops=["diff"])
    out = run(irs, TOTALS, combine=combine)
    assert (out.card.status, out.runs[0].error_code, out.engine.calls) == ("not_covered", cap.CUSTOM_FORMULA, [])
    manifest = w.ctx("alpha", None).manifest
    with pytest.raises(CrossViewRefusal) as e:                  # also from split_compare when the lists differ
        dispatch([irs[0], irs[1].model_copy(update={"measures": [N, M]})], combine, manifest, paired=True)
    assert e.value.code == cap.CUSTOM_FORMULA


@pytest.mark.parametrize("rules", [(None, "latest_snapshot"), ("last", "latest_snapshot")], ids=["flow_and_stock", "two_rules"])
def test_measures_that_one_query_cannot_read_together_stay_refused(rules):
    """semi_additive.prepare reads only stock measures of one table with one rule: refused before any statement."""
    def mixed(doc, name):
        for m, rule in zip((M, N), rules):
            if rule:
                h.ext_data(h.metric(doc, *m.split("."))).update(additivity="semi_additive", semi_additive_rule=rule)
    for ir, rows in ((two(), TOTALS), (two(dimensions=[SEG]), GROUPS), (two(time_grain="month"), MONTHS)):
        out = run(ir, rows, mixed)
        assert (out.card.status, out.runs[0].error_code, out.engine.calls) == ("not_covered", cap.STOCK_WITH_OTHERS, [])
    doc = w.ctx("alpha", None, mixed).manifest              # also without a comparison: a refusal, not an engine error
    assert single_view_code(two(compare=None), doc) == cap.STOCK_WITH_OTHERS


def test_the_planner_is_told_that_a_comparison_can_have_several_measures():
    text = " ".join(b4_plan.SYSTEM_PROMPT_TEMPLATE.split())
    assert "ONE measure" not in text and "To compare one or more measures of one view between two periods" in text
    assert "means the first measure" in text


def test_the_output_with_one_measure_is_as_before():
    out = run(compare_ir(), {k: [r[:1] for r in v] for k, v in TOTALS.items()})
    assert [(k.title, k.series) for k in out.card.kpi_cards] == [
        ("Measure a (2025-04-01 to 2025-06-30) (unit_a)", [M]),
        ("Measure a (baseline, 2024-04-01 to 2024-06-30) (unit_a)", [baseline_col(M)]),
        ("Measure a (diff) (unit_a)", [f"diff:{M}"]), ("Measure a (pct diff)", [f"pct_diff:{M}"])]
    assert out.card.overflow_tables == [] and [c.key for c in out.sr.columns] == of(M)
    trend = run(compare_ir(time_grain="month"), {k: [r[:2] for r in v] for k, v in MONTHS.items()})
    assert [(c.title, c.series) for c in trend.card.charts] == [("Measure a (unit_a)", [M, baseline_col(M)])]
    assert (trend.card.tables[0].title, trend.card.tables[0].columns) == (
        "Measure a (unit_a)", [TIME_KEY, baseline_col(TIME_KEY), *of(M)])


# ================================================================ the real engine (needs the database and Cube)
# view, breakdown, periods, FROM, group, day | measure: its SQL. refund_rate changes in points
REAL = {
    "shop": ("sales", "products.category_code", ((D(2025, 4, 1), D(2025, 6, 1)), (D(2025, 2, 1), D(2025, 4, 1))),
             "wh_shop.order_lines l JOIN wh_shop.orders o ON o.order_no = l.order_no LEFT JOIN wh_shop.products p ON p.sku = l.sku",
             "p.category_code", "o.placed_on",
             {"order_lines.sales_value": "SUM(l.line_value)", "order_lines.units_sold": "SUM(l.units)",
              "order_lines.refund_rate": "SUM(l.refunded_value) / NULLIF(SUM(l.line_value), 0)"}, "month"),
    "hospital": ("casualty", "wards.ward_name", ((D(2025, 4, 6), D(2025, 4, 11)), (D(2025, 4, 1), D(2025, 4, 6))),
                 "wh_hosp.attendances a LEFT JOIN wh_hosp.wards w ON w.ward_ref = a.ward_ref", "w.ward_name", "a.arrived_on",
                 {"attendances.visit_count": "COUNT(*)",
                  "attendances.wait_average": "SUM(a.wait_minutes) / NULLIF(COUNT(a.wait_minutes), 0)"}, "day"),
}
POINTS = {"order_lines.refund_rate"}


def by_hand(world, period, key):        # noqa: F811
    """{key: (value of each measure)} of one side; `key` is an SQL text."""
    table, day, sql = REAL[world.name][3], REAL[world.name][5], REAL[world.name][6]
    group = "" if key == "NULL" else " GROUP BY 1"
    with psycopg.connect(world.dsn, autocommit=True) as conn:
        rows = conn.execute(f"SELECT {key}, {', '.join(sql.values())} FROM {table} WHERE {day} >= %s AND {day} < %s{group}",
                            period).fetchall()
    return {r[0]: [None if v is None else float(v) for v in r[1:]] for r in rows}


@pytest.mark.parametrize("shape", ["total", "breakdown", "trend"])
@pytest.mark.parametrize("world", REAL, indirect=True)
def test_every_measure_equals_the_hand_written_sql(world, shape):       # noqa: F811
    view, dim, (now, before), _, group, day, sql, grain = REAL[world.name]
    measures = list(sql)
    out = ask(world, IRv1(view=view, measures=measures, dimensions=[dim] if shape == "breakdown" else [],
                          time_grain=grain if shape == "trend" else None,
                          compare=Compare(kind="arbitrary_periods", period_a=absolute(now), period_b=absolute(before))))
    assert out.card.status == "ok"
    key = {"total": "NULL", "breakdown": group, "trend": f"date_trunc('{grain}', {day})::date"}[shape]
    a, b = (by_hand(world, p, key) for p in (now, before))
    if shape == "trend":            # both periods have the same number of buckets, all with data: pairs by position
        assert len(a) == len(b) == len(out.sr.rows) > 1
        want = {str(x): (a[x], b[y]) for x, y in zip(sorted(a), sorted(b))}
        assert [r[baseline_col(TIME_KEY)] for r in out.sr.rows] == [str(y) for y in sorted(b)]
    else:
        blank = [None] * len(measures)
        want = {k: (a.get(k, blank), b.get(k, blank)) for k in {*a, *b}}
    got = {{"total": None, "breakdown": r.get(dim), "trend": r.get(TIME_KEY)}[shape]: r for r in out.sr.rows}
    assert set(got) == set(want)
    for k, (current, previous) in want.items():
        for m, x, y in zip(measures, current, previous):
            if None in (x, y):
                change = [None, None]
            else:
                change = [x - y, x - y if m in POINTS else (x - y) / y if y > 0 and x >= 0 else None]
            have = [None if got[k][c] is None else float(got[k][c]) for c in of(m)]
            assert have == pytest.approx([x, y, *change]), (k, m)


def test_every_measure_of_a_run_gets_the_currency_of_its_own_rows():
    ctx, ir = w.ctx("alpha", None), two(compare=None)
    r = QueryRun(run_id="r", sub_question_id="s", purpose="breakdown", ir=ir, sql=None, params=None, statements=1,
                 rows_meta=None, shape="scalar", status="ok")
    columns = describe_columns(policy.get_model(ctx.manifest), r, [M, N], [ir])
    shaped = ShapedRun(run=r, rows=[{M: 1.0, N: 2.0}], subtitle="", measure_label="x", unit=None, dimension_label=None, columns=columns)
    out = turn._with_units(SimpleNamespace(ctx=ctx), shaped, {M: ("CODE_1",), N: ("CODE_2",)}, [M, N])
    assert {c.key: c.unit for c in out.columns} == {M: "CODE_1", N: "CODE_2"} and out.unit == "CODE_1"
