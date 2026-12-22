"""v1.1 Task 13 (CMP-1 to CMP-4, CMP-7, CMP-9): a comparison inside one query plan becomes two sides with exact dates.

First part: pure (B6, split, real dispatch or a hand-made joined result, shape, visuals, facts and number check).
Second part: the five made-up companies through the real engine; expected numbers come from hand-written SQL."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import psycopg
import pytest

from phase_b.contracts.ir import Compare, Filter, Having, IRv1, Rank, TimeRange
from phase_b.contracts.plan import CrossFactCombine, PlannedSubQuestion, PlanOutput
from phase_b.engine import capabilities as cap
from phase_b.engine.crossview import CrossViewResult
from phase_b.engine.period_sides import split_compare
from phase_b.flow import b4_plan, b6_resolve, disclosures, followup, notes, turn
from phase_b.flow.facts import build_facts
from phase_b.flow.step_narrate import _check_result
from phase_b.flow.step_shape import B10ShapeStep
from phase_b.flow.step_visuals import DefaultCardVisualsStep
from phase_b.flow.steps import Narration
from phase_b.index import policy
from phase_b.rca import tools as rca_tools
from tests.fixtures import helpers as h
from tests.fixtures import world4d_shape as w
from tests.fixtures.companies import data_of, load_company
from tests.step3b_common import ctx as gateway_ctx
from tests.test_step4d_shape_step import gctx_of
from tests.test_v11_companies import engine_of, published, warehouses       # noqa: F401  (fixtures)
from tests.test_v11_side_totals import Engine

M, N, SEG, CODE = "events_a.measure_a", "events_a.measure_b", "segments_a.seg_name", "events_a.region_code"
NOW, BEFORE = (date(2025, 4, 1), date(2025, 7, 1)), (date(2024, 4, 1), date(2024, 7, 1))
TODAY = date(2025, 8, 1)
NOW_TEXT, BEFORE_TEXT = "2025-04-01 to 2025-06-30", "2024-04-01 to 2024-06-30"
LAST_YEAR = Compare(kind="same_period_last_year")


def absolute(period, **kw) -> TimeRange:
    return TimeRange(kind="absolute", start=period[0], end=period[1], **kw)


def noon(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc)


def compare_ir(compare=LAST_YEAR, **kw) -> IRv1:
    return IRv1(**{**dict(view="view_a", measures=[M], time=absolute(NOW), compare=compare), **kw})


def run_plans(ctx, gctx, engine, irs, today, *, combine=None):
    """The card and the shaped runs, through B6 and turn._run_plans."""
    seen, resolved = {}, [b6_resolve.resolve_ir(ir, ctx, now=noon(today)) for ir in irs]

    async def narrate(c, card, runs, shaped, question=""):
        seen.update(shaped)
        return Narration(text="x")

    async def span(*a, **kw):
        assert a[0] not in ("run_error", "visuals_error"), kw

    def no_store():
        raise AssertionError("no database")

    deps = SimpleNamespace(engine=engine, shape=B10ShapeStep(engine, no_store), card_visuals=DefaultCardVisualsStep(),
                           narrate=SimpleNamespace(narrate=narrate),
                           number_check=SimpleNamespace(check=lambda *a: True))
    t = SimpleNamespace(deps=deps, ctx=ctx, gctx=gctx, side_labels={}, shaped={}, narrations=[], span=span, question="")
    sq = PlannedSubQuestion(sub_question_id="sq_1", question_span="q", route="data", query_plans=irs,
                            purposes=["comparison"] * len(irs), combine=combine)
    card, runs = asyncio.run(turn._run_plans(t, sq, [r.ir for r in resolved], resolved))
    return SimpleNamespace(card=card, runs=runs, sr=seen.get("sq_1_r0"), engine=engine, resolved=resolved, ctx=ctx,
                           info=policy.get_model(ctx.manifest))


def pure(ir, values=None, *, joined=None, monkeypatch=None, combine=None, mutate=()):
    """`values`: the totals of the fake engine; `joined`: the result of the join, in place of the engine."""
    ctx = w.ctx("alpha", None, *mutate)
    if joined is not None:
        async def run_crossview(engine, sides, combine, *a, **kw):
            return joined
        monkeypatch.setattr(turn, "run_crossview", run_crossview)
    irs = ir if isinstance(ir, list) else [ir]
    return run_plans(ctx, gctx_of(ctx), Engine(ctx.manifest, values or {}), irs, TODAY, combine=combine)


def kpis(out):
    return [k.data.rows[0][0] for k in out.card.kpi_cards]


TOTALS = {(M, NOW[0], None): 120.0, (M, BEFORE[0], None): 80.0}


def rows_result(rows, ops=("diff", "pct_diff"), measures=(M, M)) -> CrossViewResult:
    columns = [SEG, f"a:{measures[0]}", f"b:{measures[1]}", "in_a", "in_b", *ops]
    return CrossViewResult("ok", case=2, columns=columns, rows=rows, statements=1)


# "both" is on both sides, "new" only now, "gone" only before
ROWS = rows_result([("both", 30.0, 20.0, 1, 1, 10.0, 0.5), ("new", 5.0, None, 1, 0, None, None),
                    ("gone", None, 7.0, 0, 1, None, None)])


# ================================================================ two sides with exact dates (CMP-1, CMP-2, CMP-7)
def relative(unit, anchor="to_date", **kw):
    return TimeRange(kind="relative", unit=unit, n=1, anchor=anchor, **kw)


D = date
PERIODS = [
    # an open month: the same number of days, or the full month before
    ("shop", D(2025, 4, 10), relative("month"), Compare(kind="previous_period"),
     (D(2025, 4, 1), D(2025, 4, 11)), (D(2025, 3, 1), D(2025, 3, 11))),
    ("shop", D(2025, 4, 10), relative("month"), Compare(kind="previous_period", compare_mode="full_prior_period"),
     (D(2025, 4, 1), D(2025, 4, 11)), (D(2025, 3, 1), D(2025, 4, 1))),
    # a leap day in the open quarter: 70 days against 70 days
    ("subscription", D(2024, 3, 10), relative("quarter"), LAST_YEAR,
     (D(2024, 1, 1), D(2024, 3, 11)), (D(2023, 1, 1), D(2023, 3, 12))),
    ("subscription", D(2024, 3, 10), relative("quarter"),
     Compare(kind="same_period_last_year", compare_mode="full_prior_period"),
     (D(2024, 1, 1), D(2024, 3, 11)), (D(2023, 1, 1), D(2023, 4, 1))),
    # over the start of a fiscal year (April, February)
    ("multi_country", D(2025, 4, 10), relative("quarter", calendar="fiscal"), Compare(kind="previous_period"),
     (D(2025, 4, 1), D(2025, 4, 11)), (D(2025, 1, 1), D(2025, 1, 11))),
    ("shop", D(2025, 2, 20), relative("year", "completed", calendar="fiscal"), Compare(kind="previous_period"),
     (D(2024, 2, 1), D(2025, 2, 1)), (D(2023, 2, 1), D(2024, 2, 1))),
    ("shop", D(2025, 4, 10), None, Compare(kind="arbitrary_periods", period_a=absolute((D(2025, 4, 1), D(2025, 5, 1))),
                                           period_b=absolute((D(2025, 2, 1), D(2025, 3, 1)))),
     (D(2025, 4, 1), D(2025, 5, 1)), (D(2025, 2, 1), D(2025, 3, 1))),
]
SOURCE = {      # view, measure, breakdown | the same by hand: value, group, day, FROM
    "subscription": ("memberships", "agreements.fee_total", "members.home_state", "SUM(a.monthly_fee)", "m.home_state",
                     "a.began_on", "wh_sub.agreements a LEFT JOIN wh_sub.members m ON m.member_no = a.member_no"),
    "bank": ("lending", "loan_book.average_loan", "branch_office.branch_label",
             "SUM(l.principal) / NULLIF(COUNT(l.principal), 0)", "b.branch_label", "l.paid_out_on",
             "wh_bank.loan_book l LEFT JOIN wh_bank.branch_office b ON b.branch_code = l.booking_branch"),
    "hospital": ("casualty", "attendances.wait_average", "wards.ward_name",
                 "SUM(a.wait_minutes) / NULLIF(COUNT(a.wait_minutes), 0)", "w.ward_name", "a.arrived_on",
                 "wh_hosp.attendances a LEFT JOIN wh_hosp.wards w ON w.ward_ref = a.ward_ref"),
    "shop": ("sales", "order_lines.sales_value", "products.category_code", "SUM(l.line_value)", "p.category_code",
             "o.placed_on", "wh_shop.order_lines l JOIN wh_shop.orders o ON o.order_no = l.order_no "
                            "LEFT JOIN wh_shop.products p ON p.sku = l.sku"),
    "multi_country": ("trading", "trade_entries.entry_count", "trade_entries.market_name", "COUNT(*)",
                      "t.market_name", "t.trade_day", "wh_multi.trade_entries t"),
}


def company_ctx(name, manifest=None, user="all", version=1):
    company = load_company(name, None)
    manifest = manifest or company.model
    who = company.users[user]
    return SimpleNamespace(manifest=manifest, user=who, tenant_id=who.tenant_id, model_version=version,
                           settings={"calendar": policy.get_model(manifest).tenant.calendar.model_dump()})


@pytest.mark.parametrize("name,today,time,compare,current,previous", PERIODS)
def test_the_sides_have_the_exact_dates(name, today, time, compare, current, previous):
    view, measure = SOURCE[name][:2]
    r = b6_resolve.resolve_ir(IRv1(view=view, measures=[measure], time=time, compare=compare), company_ctx(name),
                              now=noon(today))
    sides, combine = split_compare(r.ir, r.compare)
    assert [(s.time.kind, s.time.start, s.time.end) for s in sides] == [("absolute", *current), ("absolute", *previous)]
    assert all(s.compare is None for s in sides)
    assert (combine.side_indices, combine.baseline_side_index, combine.ops) == ([0, 1], 1, ["diff", "pct_diff"])


def test_a_period_keeps_its_own_date_field():
    """Period B without a date field of its own uses the field of period A."""
    shipped, placed = "orders.dispatched_on", "orders.placed_on"
    a, b = (D(2025, 4, 1), D(2025, 5, 1)), (D(2025, 3, 1), D(2025, 4, 1))
    for own, expected in ((placed, placed), (None, shipped)):
        compare = Compare(kind="arbitrary_periods", period_a=absolute(a, time_dim=shipped),
                          period_b=absolute(b, time_dim=own))
        ir = IRv1(view="sales", measures=["order_lines.sales_value"], compare=compare)
        r = b6_resolve.resolve_ir(ir, company_ctx("shop"), now=noon(D(2025, 6, 1)))
        assert [s.time.time_dim for s in split_compare(r.ir, r.compare)[0]] == [shipped, expected]


def test_a_group_filter_a_rank_and_an_order_are_for_the_asked_side_only():
    parts = dict(having=[Having(measure=M, op="gt", values=[10.0])], rank=Rank(by=M, n=2), order_by=[(M, "asc")])
    ctx = w.ctx("alpha", None)
    ir = b6_resolve.resolve_ir(compare_ir(dimensions=[SEG], **parts), ctx, now=noon(TODAY))
    (now, before), _ = split_compare(ir.ir, ir.compare)
    assert (now.having, now.rank, now.order_by) == tuple(parts.values())
    assert (before.having, before.rank, before.order_by) == ([], None, [])


def test_two_segments_have_one_period_and_their_own_filters():
    left, right, both = (Filter(member=CODE, op="eq", values=[v]) for v in ("code_1", "code_2", "x"))
    ir = compare_ir(Compare(kind="segments", filter_left=[left], filter_right=[right], ops=["ratio"]), filters=[both])
    r = b6_resolve.resolve_ir(ir, w.ctx("alpha"), now=noon(TODAY))
    sides, combine = split_compare(r.ir, r.compare)
    assert [s.filters for s in sides] == [[both, left], [both, right]]
    assert [(s.time.start, s.time.end) for s in sides] == [NOW, NOW] and combine.ops == ["ratio"]


def test_the_why_tools_use_the_same_sides():
    ir = compare_ir(dimensions=[CODE], rank=Rank(by=M, n=3), limit=5)
    ctx = w.ctx("alpha")
    rc = SimpleNamespace(baseline=ir, ctx=ctx, today=TODAY)
    assert [(s.time.start, s.time.end, s.dimensions, s.rank, s.limit) for s in rca_tools._sides(rc, [M], [SEG])] == [
        (*NOW, [SEG], None, None), (*BEFORE, [SEG], None, None)]
    rc.baseline = compare_ir(Compare(kind="segments"))
    assert rca_tools._sides(rc, [M], []) is None                              # no baseline period, as before


def test_two_named_periods_are_the_period_of_the_plan():
    """No date outside the comparison: period A is shown, not the default time range of the view."""
    compare = Compare(kind="arbitrary_periods", period_a=absolute(NOW), period_b=absolute(BEFORE))
    out = pure(compare_ir(compare, time=None), TOTALS)
    r, = out.resolved
    assert (r.time.start, r.time.end) == NOW and notes.default_notes_of(r) == {}
    assert kpis(out) == [120.0, 80.0, 40.0, 0.5]
    assert out.sr.subtitle.startswith(f"{NOW_TEXT} | compared with {BEFORE_TEXT}")


def test_inclusive_ends_of_the_two_periods_are_corrected_as_for_the_time_range():
    def month(first, last):
        return absolute((first, last), unit="month")
    compare = Compare(kind="arbitrary_periods", period_a=month(D(2025, 4, 1), D(2025, 4, 30)),
                      period_b=month(D(2025, 3, 1), D(2025, 3, 31)))
    plan = PlanOutput(sub_questions=[PlannedSubQuestion(sub_question_id="sq_1", question_span="q", route="data",
                                                        query_plans=[compare_ir(compare)])])
    got = b4_plan._normalize_time_ranges(plan).sub_questions[0].query_plans[0].compare
    assert (got.period_a.end, got.period_b.end) == (D(2025, 5, 1), D(2025, 4, 1))


# ================================================================ a total (CMP-3, CMP-9)
def test_a_total_shows_both_values_the_difference_and_the_change():
    out = pure(compare_ir(), TOTALS)
    assert out.card.status == "ok" and len(out.engine.calls) == 2
    assert kpis(out) == [120.0, 80.0, 40.0, 0.5]
    titles = [k.title for k in out.card.kpi_cards]
    assert NOW_TEXT in titles[0] and BEFORE_TEXT in titles[1]
    assert all(NOW_TEXT in k.subtitle and BEFORE_TEXT in k.subtitle for k in out.card.kpi_cards)
    run, = out.runs
    assert run.ir.compare.kind == "same_period_last_year" and run.ir.time == absolute(NOW)
    found = {(f.kind, f.value, f.period) for f in build_facts(out.info, [out.sr], limit=50)}
    assert {("value", 120, NOW), ("value", 80, BEFORE), ("diff", 40, NOW)} <= found


def test_the_first_cards_are_the_values_then_the_changes_and_nothing_is_lost():
    ops = ["ratio", "abs_diff", "pct_diff", "diff"]
    out = pure(compare_ir(Compare(kind="same_period_last_year", ops=ops)), TOTALS)
    assert kpis(out) == [120.0, 80.0, 40.0, 0.5]
    table, = out.card.overflow_tables
    assert sorted(table.data.rows[0]) == [0.5, 1.5, 40.0, 40.0, 80.0, 120.0]
    found = build_facts(out.info, [out.sr], limit=50)
    assert {(f.kind, f.label) for f in found if f.value in (40, Decimal("1.5"))} == {
        ("diff", None), ("diff", "absolute difference"), ("value", "ratio")}


@pytest.mark.parametrize("missing", [NOW, BEFORE])
def test_a_side_without_a_value_stays_blank(missing):
    out = pure(compare_ir(), {k: v for k, v in TOTALS.items() if k[1] != missing[0]})
    want = [None if missing == NOW else 120.0, None if missing == BEFORE else 80.0, None, None]
    assert out.card.status == "ok" and kpis(out) == want


def test_no_value_on_both_sides_is_an_empty_answer():
    assert pure(compare_ir(), {}).card.status == "empty"


def test_the_segments_are_named():
    left, right = (Filter(member=CODE, op="eq", values=[v]) for v in ("code_1", "code_2"))
    compare = Compare(kind="segments", filter_left=[left], filter_right=[right])
    out = pure(compare_ir(compare), {(M, NOW[0], "code_1"): 5.0, (M, NOW[0], "code_2"): 9.0})
    assert kpis(out)[:3] == [5.0, 9.0, -4.0]
    assert "code_1" in out.card.kpi_cards[0].title and "code_2" in out.card.kpi_cards[1].title
    assert out.sr.subtitle.index("code_1") < out.sr.subtitle.index("compared with") < out.sr.subtitle.index("code_2")


# ================================================================ a breakdown (CMP-4)
def test_a_breakdown_has_its_values_in_the_chart_the_table_and_the_facts(monkeypatch):
    out = pure(compare_ir(dimensions=[SEG]), joined=ROWS, monkeypatch=monkeypatch)
    chart, table = out.card.charts[0], out.card.tables[0]
    assert chart.data.rows == [["both", 10.0], ["new", None], ["gone", None]]
    assert table.data.rows == [["both", 30.0, 20.0, 10.0, 0.5], ["new", 5.0, None, None, None],
                               ["gone", None, 7.0, None, None]]              # blank, never 0
    names = list(table.data.column_labels.values())
    assert len(set(names)) == 5 and NOW_TEXT in names[1] and BEFORE_TEXT in names[2]
    found = build_facts(out.info, [out.sr], limit=50)
    assert [f.value for f in found if f.kind == "diff"] == [10]
    right, wrong = (_check_result(f"It rose by {n}%.", [out.sr], out.ctx) for n in (50, 51))
    assert right.ok and not wrong.ok


def test_one_category_keeps_both_values(monkeypatch):
    joined = rows_result([("both", 30.0, 20.0, 1, 1, 10.0, 0.5)])
    out = pure(compare_ir(dimensions=[SEG]), joined=joined, monkeypatch=monkeypatch)
    assert out.card.tables[0].data.rows == [["both", 30.0, 20.0, 10.0, 0.5]]


def test_a_limit_cuts_the_joined_rows_and_says_so(monkeypatch):
    out = pure(compare_ir(dimensions=[SEG], limit=2), joined=ROWS, monkeypatch=monkeypatch)
    assert [r[0] for r in out.card.tables[0].data.rows] == ["both", "new"] and out.card.tables[0].truncated
    assert out.runs[0].derived_labels[f"{disclosures.NOTE}rows_truncated"] == "2"


def test_the_total_of_a_cut_table_is_the_total_of_its_own_segment(monkeypatch):
    left, right = (Filter(member=CODE, op="eq", values=[v]) for v in ("code_1", "code_2"))
    compare = Compare(kind="segments", filter_left=[left], filter_right=[right])
    out = pure(compare_ir(compare, dimensions=[SEG], limit=1), {(M, NOW[0], "code_1"): 35.0}, joined=ROWS,
               monkeypatch=monkeypatch)
    assert [c.filters for c in out.engine.calls] == [[left]] and out.card.tables[0].grand_total == {M: 35.0}


def _other_unit(doc, name):
    h.ext_data(h.metric(doc, *N.split(".")))["unit"] = "unit_z"


@pytest.mark.parametrize("measures,mutate,series", [
    ((M, M), [], [[f"a:{M}", f"b:{M}"]]), ((M, N), [], [[f"a:{M}", f"b:{N}"]]),
    ((M, N), [_other_unit], [[f"a:{M}"], [f"b:{N}"]])], ids=["one_measure", "one_unit", "two_units"])
def test_the_chart_of_two_named_query_plans_has_values(monkeypatch, measures, mutate, series):
    """The known fault: the chart looked for the measure name, but the joined rows have a key for each side."""
    joined = rows_result([("s1", 3.0, 2.0, 1, 1), ("s2", 4.0, 1.0, 1, 1)], ops=(), measures=measures)
    irs = [compare_ir(None, measures=[m], dimensions=[SEG], time=absolute(p)) for m, p in zip(measures, (NOW, BEFORE))]
    out = pure(irs, joined=joined, monkeypatch=monkeypatch, mutate=mutate,
               combine=CrossFactCombine(side_indices=[0, 1]))
    assert [c.series for c in out.card.charts] == series              # another unit: a chart of its own
    drawn = [v for c in out.card.charts for r in c.data.rows for v in r[1:]]
    assert sorted(drawn) == [1.0, 2.0, 3.0, 4.0]
    assert [r[1:3] for r in out.card.tables[0].data.rows] == [[3.0, 2.0], [4.0, 1.0]]


# ================================================================ what stays refused
def refused(out, code):
    assert (out.card.status, out.card.not_covered_detail, out.engine.calls) == ("not_covered", code, [])
    assert out.card.narrative_notice == disclosures.NOT_SUPPORTED[code]


def test_the_planner_is_not_told_that_a_comparison_is_refused():
    rules = cap.prompt_rules()
    assert cap.REFUSALS[cap.COMPARE_TREND].planner not in rules         # built: test_v11_compare_trend
    assert cap.REFUSALS[cap.SINGLE_VIEW_COMPARE].planner not in rules


def test_two_equal_segments_are_refused():
    refused(pure(compare_ir(Compare(kind="segments")), TOTALS), cap.SINGLE_VIEW_COMPARE)


def test_a_comparison_inside_a_compared_query_plan_is_refused_not_dropped():
    irs = [compare_ir(), compare_ir(measures=[N])]
    refused(pure(irs, TOTALS, combine=CrossFactCombine(side_indices=[0, 1])), cap.SINGLE_VIEW_COMPARE)


def test_a_compare_card_is_not_a_base_for_a_follow_up():
    """As before: the user is asked for the full question."""
    ctx = w.ctx("alpha")
    assert followup.base_of(b6_resolve.resolve_ir(compare_ir(), ctx, now=noon(TODAY)), ctx) is None


# ================================================================ the real engine (needs the database and Cube)
@pytest.fixture(scope="module")
def world(request, warehouses, published, pb_db):                              # noqa: F811
    """One company with its engine. A module fixture with a parameter: only one Cube process runs at a time."""
    name = request.param
    dsn, pub = warehouses(name), published(name)
    with engine_of(dsn, pb_db, pub) as engine:
        yield SimpleNamespace(name=name, dsn=dsn, pub=pub, engine=engine)


def ask(world, ir, today=D(2025, 6, 1), user="all"):
    ctx = company_ctx(world.name, world.pub.manifest, user, world.pub.version)
    gctx = gateway_ctx(world.pub.tenant, world.pub.version, policy_hash=user)
    return run_plans(ctx, gctx, world.engine, [ir], today)


def by_hand(world, period, *, grouped, where="TRUE", source=None):
    """{group: value} of one side, or {None: value}."""
    value, group, day, table = source or SOURCE[world.name][3:]
    group = group if grouped else "NULL"
    sql = f"SELECT {group}, {value} FROM {table} WHERE {day} >= %s AND {day} < %s AND {where}"
    with psycopg.connect(world.dsn, autocommit=True) as conn:
        return dict(conn.execute(sql + (" GROUP BY 1" if grouped else ""), period).fetchall())


def equal(world, out, current, previous, *, grouped, **kw):
    a, b = (by_hand(world, p, grouped=grouped, **kw) for p in (current, previous))
    assert out.card.status == "ok" and any(v is not None for v in a.values())
    m = out.runs[0].ir.measures[0]
    got = {r.get(out.runs[0].ir.dimensions[0]) if grouped else None: r for r in out.sr.rows}
    assert set(got) == {*a, *b}
    for key, row in got.items():
        x, y = (None if v is None else float(v) for v in (a.get(key), b.get(key)))
        change = [None, None] if None in (x, y) else [x - y, (x - y) / y if y > 0 and x >= 0 else None]
        have = [row[c] for c in (m, f"{m}__baseline", f"diff:{m}", f"pct_diff:{m}")]
        assert [None if v is None else float(v) for v in have] == pytest.approx([x, y, *change]), key


TWO_PERIODS = {
    "subscription": ((D(2024, 1, 1), D(2024, 7, 1)), (D(2023, 7, 1), D(2024, 1, 1))),
    "bank": ((D(2025, 1, 1), D(2025, 4, 1)), (D(2024, 5, 1), D(2025, 1, 1))),
    "hospital": ((D(2025, 4, 6), D(2025, 4, 11)), (D(2025, 4, 1), D(2025, 4, 6))),
    "shop": ((D(2025, 4, 1), D(2025, 5, 1)), (D(2025, 3, 1), D(2025, 4, 1))),
    "multi_country": ((D(2025, 5, 1), D(2025, 6, 1)), (D(2025, 4, 1), D(2025, 5, 1))),
}


@pytest.mark.parametrize("grouped", [False, True], ids=["total", "breakdown"])
@pytest.mark.parametrize("world", TWO_PERIODS, indirect=True)
def test_two_periods_equal_the_hand_written_sql(world, grouped):
    view, measure, dim = SOURCE[world.name][:3]
    a, b = TWO_PERIODS[world.name]
    ir = IRv1(view=view, measures=[measure], dimensions=[dim] if grouped else [],
              compare=Compare(kind="arbitrary_periods", period_a=absolute(a), period_b=absolute(b)))
    equal(world, ask(world, ir), a, b, grouped=grouped)


@pytest.mark.parametrize("world", ["shop"], indirect=True)
def test_a_group_filter_reads_the_asked_side_or_the_change(world):
    view, measure, dim = SOURCE["shop"][:3]
    periods = TWO_PERIODS["shop"]
    now, before = ({k: float(v) for k, v in by_hand(world, p, grouped=True).items() if v is not None} for p in periods)
    ir = IRv1(view=view, measures=[measure], dimensions=[dim], compare=Compare(
        kind="arbitrary_periods", period_a=absolute(periods[0]), period_b=absolute(periods[1])))
    change = {k: now[k] - before[k] for k in now.keys() & before.keys()}
    for name, values in ((measure, now), ("diff", change)):
        low, high = sorted(values.values())[:2]
        limit = (low + high) / 2                            # the smallest group goes out, the others stay
        out = ask(world, ir.model_copy(update={"having": [Having(measure=name, op="gt", values=[limit])]}))
        assert {r[dim]: float(r[measure]) for r in out.sr.rows} == pytest.approx(
            {k: now[k] for k, v in values.items() if v > limit}), name
        assert {r[dim] for r in out.sr.rows if r[f"{measure}__baseline"] is not None} == {
            k for k, v in values.items() if v > limit and k in before}, name


@pytest.mark.parametrize("grouped", [False, True], ids=["total", "breakdown"])
@pytest.mark.parametrize("world,case", [(c[0], c) for c in PERIODS[:4]], indirect=["world"],
                         ids=["open_month", "full_month", "leap_year", "leap_year_full"])
def test_each_kind_and_mode_equals_the_hand_written_sql(world, case, grouped):
    _, today, time, compare, current, previous = case
    view, measure, dim = SOURCE[world.name][:3]
    ir = IRv1(view=view, measures=[measure], dimensions=[dim] if grouped else [], time=time, compare=compare)
    equal(world, ask(world, ir, today), current, previous, grouped=grouped)


@pytest.mark.parametrize("world", ["shop"], indirect=True)
def test_two_segments_and_a_zero_baseline_equal_the_hand_written_sql(world):
    channel, period = "orders.sales_channel", (D(2025, 2, 1), D(2025, 6, 1))
    left, right = ([Filter(member=channel, op="eq", values=[v])] for v in ("web", "app"))
    ir = IRv1(view="sales", measures=["order_lines.sales_value"], time=absolute(period),
              compare=Compare(kind="segments", filter_left=left, filter_right=right))
    row, = ask(world, ir).sr.rows
    want = [by_hand(world, period, grouped=False, where=f"o.sales_channel = '{v}'")[None] for v in ("web", "app")]
    assert [float(v) for v in list(row.values())[:2]] == pytest.approx([float(v) for v in want])

    days = [(D(2025, 2, 4), D(2025, 2, 5)), (D(2025, 2, 1), D(2025, 2, 2))]     # the first order had no refund
    refund = ("SUM(l.refunded_value)", *SOURCE["shop"][4:])
    now, before = (float(by_hand(world, d, grouped=False, source=refund)[None]) for d in days)
    ir = IRv1(view="sales", measures=["order_lines.refunded_total"], compare=Compare(
        kind="arbitrary_periods", period_a=absolute(days[0]), period_b=absolute(days[1])))
    out = ask(world, ir)
    assert before == 0 < now and [k.data.rows[0][0] for k in out.card.kpi_cards] == [now, 0, now, None]
    assert "new (baseline was 0)" in out.card.kpi_cards[3].subtitle


@pytest.mark.parametrize("world", ["bank"], indirect=True)
def test_a_stock_total_a_negative_baseline_and_row_security(world):
    balance, account = "daily_position.balance_total", "daily_position.account_ref"
    current, previous = (D(2025, 3, 12), D(2025, 3, 15)), (D(2025, 3, 10), D(2025, 3, 11))   # no row on 14 March
    compare = Compare(kind="arbitrary_periods", period_a=absolute(current), period_b=absolute(previous))
    ir = IRv1(view="deposits", measures=[balance], compare=compare)

    def on(day, where="TRUE"):
        with psycopg.connect(world.dsn, autocommit=True) as conn:
            return float(conn.execute("SELECT SUM(closing_balance) FROM wh_bank.daily_position "
                                      f"WHERE position_date = %s AND {where}", (day,)).fetchone()[0])
    a, b = on(D(2025, 3, 13)), on(D(2025, 3, 10))
    assert kpis(ask(world, ir)) == pytest.approx([a, b, a - b, (a - b) / b])
    a, b = (on(d, "booking_branch = 'BR-SUED'") for d in (D(2025, 3, 13), D(2025, 3, 10)))
    assert kpis(ask(world, ir, user="branch_officer")) == pytest.approx([a, b, a - b, (a - b) / b])

    one = ir.model_copy(update={"filters": [Filter(member=account, op="eq", values=["AC-05"])]})
    out = ask(world, one)
    a, b = (on(d, "account_ref = 'AC-05'") for d in (D(2025, 3, 13), D(2025, 3, 10)))
    assert b < 0 < a and kpis(out) == [a, b, a - b, None] and "sign change" in out.card.kpi_cards[3].subtitle

    # a breakdown (MEA-5): the balance of the last day of each period, 13 and 10 March
    product, days = "deposit_account.product_kind", [(d, d + timedelta(days=1)) for d in (D(2025, 3, 13), D(2025, 3, 10))]
    source = ("SUM(p.closing_balance)", "a.product_kind", "p.position_date", "wh_bank.daily_position p "
              "LEFT JOIN wh_bank.deposit_account a ON a.account_ref = p.account_ref")
    grouped = ir.model_copy(update={"dimensions": [product]})
    out = ask(world, grouped)
    equal(world, out, *days, grouped=True, source=source)
    assert out.runs[0].derived_labels[f"{disclosures.NOTE}snapshot_days_differ"] == "2025-03-13 and 2025-03-10"
    equal(world, ask(world, grouped, user="branch_officer"), *days, grouped=True, source=source,
          where="p.booking_branch = 'BR-SUED'")

    lent = IRv1(view="lending", measures=["loan_book.principal_total"], dimensions=["branch_office.branch_label"],
                compare=Compare(kind="arbitrary_periods", **{f"period_{k}": absolute(p) for k, p in
                                                             zip("ab", TWO_PERIODS["bank"])}))
    source = ("SUM(l.principal)", *SOURCE["bank"][4:])
    equal(world, ask(world, lent, user="branch_officer"), *TWO_PERIODS["bank"], grouped=True, source=source,
          where="l.booking_branch = 'BR-SUED'")


@pytest.mark.parametrize("world", ["multi_country"], indirect=True)
@pytest.mark.parametrize("dims", [[], ["trade_entries.desk_name"]], ids=["total", "breakdown"])
def test_two_currencies_in_the_two_periods_are_refused(world, dims):
    """1 April has one trade in one currency, 3 April has one trade in another."""
    first, second = data_of("multi_country").rows()["trade_entries"][:2]
    assert (first[1], second[1]) == (D(2025, 4, 1), D(2025, 4, 3)) and first[5] != second[5]
    ir = IRv1(view="trading", measures=["trade_entries.trade_value"], dimensions=dims, compare=Compare(
        kind="arbitrary_periods", period_a=absolute((D(2025, 4, 3), D(2025, 4, 4))),
        period_b=absolute((D(2025, 4, 1), D(2025, 4, 2)))))
    out = ask(world, ir)
    assert (out.card.status, out.card.not_covered_reason) == ("not_covered", "mixed_currency")
    assert out.sr is None and out.card.kpi_cards == [] and out.card.charts == []
