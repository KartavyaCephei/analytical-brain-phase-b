"""Fiscal quarter and year behavior across the question flow."""

import re
from collections import defaultdict
from datetime import date, datetime, timezone
from types import SimpleNamespace

import duckdb
import pytest
import sqlglot
import yaml

from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import CrossFactCombine
from phase_b.contracts.run import RowsMeta, VisualData, VisualSpec
from phase_b.contracts.run import QueryRun
from phase_b.engine import calc, crossview, semi_additive
from phase_b.engine.bucket_position import align_range, bucket_calendar
from phase_b.engine import rls
from phase_b.engine.cube import translate
from phase_b.engine.cube.client import CubeClient
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow.b6_resolve import local_today
from phase_b.flow.b10_shape import Shaper
from phase_b.flow.b12_narrate import _fact_entry
from phase_b.flow.facts import build_facts
from phase_b.flow.step_visuals import _Values
from phase_b.index import policy
from tests.fixtures import helpers
from tests.fixtures.companies import load_company
from phase_b.flow.step_narrate import _check_result
from tests.fixtures import world4d_shape as w
from tests.test_step4d_shape_step import gctx_of
from tests.test_v11_compare import M, run_plans
from tests.test_v11_compare_trend import BEFORE, Sides, TIME_KEY, pairs, two_periods
from ui_b.render import chart_plan, table_frame

from phase_b.flow.b4_plan import _is_last_day_of_period


def test_february_fiscal_quarter_keeps_its_last_day():
    # A February-start fiscal Q1 covers February 1 through April 30.
    assert _is_last_day_of_period(date(2025, 4, 30), "quarter", "fiscal_month", 2)
    assert not _is_last_day_of_period(date(2025, 3, 31), "quarter", "fiscal_month", 2)


def model(start_month: int, label: str = "end_year") -> dict:
    doc = load_company("subscription", None).model
    helpers.tenant(doc)["calendar"].update(type="fiscal_month", fiscal_year_start_month=start_month,
                                             fiscal_year_label=label)
    return doc


QUARTERS = [
    (1, date(2025, 1, 1), date(2025, 3, 31)),
    (2, date(2025, 2, 1), date(2025, 4, 30)),
    (3, date(2025, 3, 1), date(2025, 5, 31)),
    (4, date(2025, 4, 1), date(2025, 6, 30)),
    (5, date(2025, 5, 1), date(2025, 7, 31)),
    (6, date(2025, 6, 1), date(2025, 8, 31)),
    (7, date(2025, 7, 1), date(2025, 9, 30)),
    (8, date(2025, 8, 1), date(2025, 10, 31)),
    (9, date(2025, 9, 1), date(2025, 11, 30)),
    (10, date(2025, 10, 1), date(2025, 12, 31)),
    (11, date(2025, 11, 1), date(2026, 1, 31)),
    (12, date(2025, 12, 1), date(2026, 2, 28)),
]

YEARS = [
    (1, date(2025, 1, 1), date(2025, 12, 31)),
    (2, date(2025, 2, 1), date(2026, 1, 31)),
    (3, date(2025, 3, 1), date(2026, 2, 28)),
    (4, date(2025, 4, 1), date(2026, 3, 31)),
    (5, date(2025, 5, 1), date(2026, 4, 30)),
    (6, date(2025, 6, 1), date(2026, 5, 31)),
    (7, date(2025, 7, 1), date(2026, 6, 30)),
    (8, date(2025, 8, 1), date(2026, 7, 31)),
    (9, date(2025, 9, 1), date(2026, 8, 31)),
    (10, date(2025, 10, 1), date(2026, 9, 30)),
    (11, date(2025, 11, 1), date(2026, 10, 31)),
    (12, date(2025, 12, 1), date(2026, 11, 30)),
]


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
@pytest.mark.parametrize("month,first,last", QUARTERS)
def test_every_start_month_has_matching_cube_bucket_and_date_edges(dialect, month, first, last):
    doc = model(month)
    cube = next(c for c in yaml.safe_load(translate.to_cube_model(doc, dialect))["cubes"]
                if c["name"] == "agreements")
    field = next(d for d in cube["dimensions"] if d["name"] == "began_on")
    if month == 1:
        assert "granularities" not in field
    else:
        assert field["granularities"] == [
            {"name": "fiscal_quarter", "interval": "1 quarter", "offset": f"{month - 1} months"},
            {"name": "fiscal_year", "interval": "1 year", "offset": f"{month - 1} months"},
        ]
    assert calc._bucket_start(first, "quarter", "mon", month) == first
    assert calc._bucket_start(last, "quarter", "mon", month) == first
    assert _is_last_day_of_period(last, "quarter", "fiscal_month", month)
    ir = IRv1(view="memberships", measures=["agreements.agreement_count"], time_grain="quarter",
              time=TimeRange(kind="all_time"))
    query = translate.ir_to_cube_query(ir, doc, dialect=dialect)
    assert query["timeDimensions"][0]["granularity"] == ("quarter" if month == 1 else "fiscal_quarter")


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
@pytest.mark.parametrize("month,first,last", YEARS)
def test_every_start_month_has_matching_year_edges(dialect, month, first, last):
    doc = model(month)
    assert calc._bucket_start(first, "year", "mon", month) == first
    assert calc._bucket_start(last, "year", "mon", month) == first
    assert _is_last_day_of_period(last, "year", "fiscal_month", month)
    ir = IRv1(view="memberships", measures=["agreements.agreement_count"], time_grain="year",
              time=TimeRange(kind="all_time"))
    query = translate.ir_to_cube_query(ir, doc, dialect=dialect)
    assert query["timeDimensions"][0]["granularity"] == ("year" if month == 1 else "fiscal_year")


@pytest.mark.parametrize("label,quarter,year", [
    ("end_year", "FY2026 Q1", "FY2026"),
    ("start_year", "FY2025 Q1", "FY2025"),
])
def test_fiscal_labels_follow_year_naming_rule(label, quarter, year):
    assert calc.bucket_label(date(2025, 2, 1), "quarter", 2, label) == quarter
    assert calc.bucket_label(date(2025, 2, 1), "year", 2, label) == year


def test_january_fiscal_year_has_an_fy_label_but_the_same_sql():
    assert calc.bucket_label(date(2025, 1, 1), "quarter", 1, "end_year") == "FY2025 Q1"
    assert calc.bucket_label(date(2025, 1, 1), "year", 1, "end_year") == "FY2025"


def test_fiscal_quarter_after_new_year_keeps_its_fy_name():
    assert calc.bucket_label(date(2026, 2, 1), "quarter", 11, "end_year") == "FY2026 Q2"
    assert calc.bucket_label(date(2026, 2, 1), "quarter", 11, "start_year") == "FY2025 Q2"


def test_timezone_year_boundary_uses_local_date_for_fiscal_bucket():
    instant = datetime(2026, 1, 1, 2, 30, tzinfo=timezone.utc)
    today = local_today(instant, "America/New_York")
    assert today == date(2025, 12, 31)
    assert calc._bucket_start(today, "year", "sun", 2) == date(2025, 2, 1)


def test_gap_fill_and_partial_period_use_february_boundaries():
    filled = calc.gap_fill([(date(2025, 2, 1), 7)], date(2025, 2, 1), date(2025, 8, 1), "quarter",
                           additivity="additive", fiscal_year_start_month=2)
    assert filled.rows == [(date(2025, 2, 1), 7), (date(2025, 5, 1), 0)]
    assert filled.filled == ["2025-05-01"]
    assert calc.partial_periods([date(2025, 2, 1), date(2025, 5, 1)], "quarter", date(2025, 6, 12),
                                fiscal_year_start_month=2) == ["2025-05-01"]


def test_calendar_quarter_on_fiscal_company_uses_normal_quarter():
    doc = model(2)
    ir = IRv1(view="memberships", measures=["agreements.agreement_count"], time_grain="quarter",
              time_grain_calendar="gregorian", time=TimeRange(kind="all_time"))
    query = translate.ir_to_cube_query(ir, doc)
    assert query["timeDimensions"][0]["granularity"] == "quarter"
    assert calc._bucket_start(date(2025, 4, 30), "quarter", "sun", 1) == date(2025, 4, 1)


def test_relative_range_and_bucket_use_the_selected_calendar():
    doc = model(2)
    for calendar, expected_range, expected_bucket in [
        ("fiscal", ["2025-02-01", "2025-04-30"], "fiscal_quarter"),
        ("gregorian", ["2025-01-01", "2025-03-31"], "quarter"),
    ]:
        ir = IRv1(view="memberships", measures=["agreements.agreement_count"], time_grain="quarter",
                  time_grain_calendar=calendar,
                  time=TimeRange(kind="relative", unit="quarter", n=1, anchor="completed",
                                 calendar=calendar))
        query = translate.ir_to_cube_query(ir, doc, today=date(2025, 6, 12))
        assert query["timeDimensions"][0]["dateRange"] == expected_range
        assert query["timeDimensions"][0]["granularity"] == expected_bucket


def test_fiscal_word_on_gregorian_company_keeps_calendar_dates():
    doc = model(1)
    helpers.tenant(doc)["calendar"]["type"] = "gregorian"
    ir = IRv1(view="memberships", measures=["agreements.agreement_count"], time_grain="quarter",
              time_grain_calendar="fiscal",
              time=TimeRange(kind="relative", unit="quarter", n=1, anchor="completed", calendar="fiscal"))
    query = translate.ir_to_cube_query(ir, doc, today=date(2025, 6, 12))
    assert query["timeDimensions"][0]["granularity"] == "quarter"
    assert query["timeDimensions"][0]["dateRange"] == ["2025-01-01", "2025-03-31"]


def test_shape_gap_and_partial_use_calendar_quarters_when_selected():
    shaper = Shaper(SimpleNamespace(manifest=model(2)), None)
    measure = "agreements.agreement_count"
    ir = IRv1(view="memberships", measures=[measure], time_grain="quarter",
              time_grain_calendar="gregorian")
    resolved = SimpleNamespace(time=SimpleNamespace(start=date(2025, 1, 1), end=date(2025, 7, 1)),
                               today=date(2025, 6, 12), tz="America/New_York")
    rows, meta, _ = shaper._time_fixes(SimpleNamespace(data_as_of=None), resolved, ir,
                                      [{"bucket": "2025-01-01", measure: 7}],
                                      RowsMeta(row_count=1, truncated=False, grand_total=None))
    assert rows == [{"bucket": "2025-01-01", measure: 7}, {"bucket": "2025-04-01", measure: 0}]
    assert meta.gap_filled_buckets == ["2025-04-01"]
    assert meta.partial_period_buckets == ["2025-04-01"]


def test_january_start_keeps_previous_cube_model_and_query():
    fiscal = model(1)
    gregorian = model(1)
    helpers.tenant(gregorian)["calendar"]["type"] = "gregorian"
    assert translate.to_cube_model(fiscal) == translate.to_cube_model(gregorian)
    ir = IRv1(view="memberships", measures=["agreements.agreement_count"], time_grain="year",
              time=TimeRange(kind="all_time"))
    assert translate.ir_to_cube_query(ir, fiscal) == translate.ir_to_cube_query(ir, gregorian)
    assert IRv1.model_validate(ir.model_dump(mode="json", exclude={"time_grain_calendar"})).time_grain_calendar is None
    fiscal_ir = ir.model_copy(update={"time_grain_calendar": "fiscal",
                                      "time": TimeRange(kind="relative", unit="year", n=1,
                                                        anchor="completed", calendar="fiscal")})
    gregorian_ir = ir.model_copy(update={"time_grain_calendar": "gregorian",
                                         "time": TimeRange(kind="relative", unit="year", n=1,
                                                           anchor="completed", calendar="gregorian")})
    assert translate.ir_to_cube_query(fiscal_ir, fiscal, today=date(2025, 6, 12)) == \
        translate.ir_to_cube_query(gregorian_ir, gregorian, today=date(2025, 6, 12))


def test_compared_sides_with_different_bucket_calendars_are_refused():
    doc = model(2)
    base = dict(view="memberships", measures=["agreements.agreement_count"], time_grain="quarter",
                time=TimeRange(kind="all_time"))
    sides = [IRv1(**base, time_grain_calendar="fiscal"),
             IRv1(**base, time_grain_calendar="gregorian")]
    combine = CrossFactCombine(side_indices=[0, 1], ops=["diff"])
    with pytest.raises(crossview.CrossViewRefusal) as exc:
        crossview.dispatch(sides, combine, doc)
    assert exc.value.code == "incompatible_grain"


def test_compared_relative_ranges_with_explicit_different_calendars_are_refused():
    doc = model(2)
    base = dict(view="memberships", measures=["agreements.agreement_count"], time_grain="quarter")
    sides = [IRv1(**base, time=TimeRange(kind="relative", unit="quarter", n=1,
                                         anchor="completed", calendar=calendar))
             for calendar in ("fiscal", "gregorian")]
    with pytest.raises(crossview.CrossViewRefusal) as exc:
        crossview.dispatch(sides, CrossFactCombine(side_indices=[0, 1], ops=["diff"]), doc)
    assert exc.value.code == "incompatible_grain"


def test_month_side_rolls_up_to_fiscal_year_on_same_company():
    doc = model(2)
    base = dict(view="memberships", measures=["agreements.agreement_count"],
                time=TimeRange(kind="all_time"))
    sides = [IRv1(**base, time_grain="month"), IRv1(**base, time_grain="year")]
    result = crossview.dispatch(sides, CrossFactCombine(side_indices=[0, 1], ops=["diff"]), doc)
    assert result.case == 2 and result.time_grain == "year"


def test_fiscal_display_label_keeps_raw_bucket_date():
    data = VisualData(columns=["bucket", "count"], rows=[["2025-02-01", 7]],
                      value_labels={"bucket": {"2025-02-01": "FY2026 Q1"}})
    assert data.rows[0][0] == "2025-02-01"
    assert table_frame(data, None)[0].iloc[0, 0] == "FY2026 Q1"
    spec = VisualSpec(kind="line", run_ids=["r"], title="Agreements", subtitle="",
                      measure="count", series=["count"], priority=1, data=data)
    plan = chart_plan(spec, None)
    assert plan.frame.iloc[0, 0] == "2025-02-01"
    assert plan.category_labels == {"2025-02-01": "FY2026 Q1"}


def test_values_channel_derives_fiscal_labels_from_the_company_calendar():
    doc = model(2)
    holder = SimpleNamespace(ctx=SimpleNamespace(manifest=doc))
    ir = IRv1(view="memberships", measures=["agreements.agreement_count"], time_grain="quarter")
    run = SimpleNamespace(run=SimpleNamespace(ir=ir))
    assert _Values._value_labels(holder, [(run, {"bucket": "2025-02-01"})], ["bucket"]) == {
        "bucket": {"2025-02-01": "FY2026 Q1"}}


def test_facts_name_fiscal_quarters_for_the_company():
    info = policy.get_model(model(2))
    measure = "agreements.agreement_count"
    ir = IRv1(view="memberships", measures=[measure], time_grain="quarter")
    run = QueryRun(run_id="r", sub_question_id="sq_1", purpose="trend", ir=ir, sql=None, params=None,
                   statements=1, status="ok", shape=None,
                   rows_meta=RowsMeta(row_count=2, truncated=False, grand_total=None))
    columns = [SimpleNamespace(key="bucket", kind="time", name="Start date", unit=None,
                               period=None, member_id="agreements.began_on", side=None, baseline=False),
               SimpleNamespace(key=measure, kind="measure", name="Agreements", unit=None,
                               period=None, member_id=measure, side=None, baseline=False)]
    shaped = SimpleNamespace(run=run, rows=[{"bucket": "2025-02-01", measure: 7},
                                              {"bucket": "2025-05-01", measure: 9}],
                             columns=columns, no_data_buckets=())
    facts = build_facts(info, [shaped], limit=100)
    named = {(fact.bucket_name, day) for fact in facts for _, day in fact.subject}       # the date stays the key of a bucket
    assert named == {("FY2026 Q1", "2025-02-01"), ("FY2026 Q2", "2025-05-01")}
    entry = _fact_entry(next(f for f in facts if f.kind == "value"), None, info.tenant.locale, defaultdict(set))
    assert entry["period"].startswith("FY2026 Q1 (")


@pytest.fixture(scope="module", params=["postgres", "tsql"])
def cube_compiler(request, fixture_alpha):
    dialect = request.param
    with CubeProcess(fixture_alpha if dialect == "postgres" else None,
                     engine="postgres" if dialect == "postgres" else "mssql") as process:
        yield dialect, process


@pytest.mark.parametrize("month", range(1, 13))
def test_cube_compiles_every_fiscal_offset_in_both_dialects(cube_compiler, month):
    dialect, process = cube_compiler
    doc = model(month)
    process.register_model("co_subscription", month, translate.to_cube_model(doc, dialect), "sun")
    user = load_company("subscription", None).users["all"]
    context = rls.security_context(doc, user, ["memberships"], "co_subscription", month)
    for grain in ("quarter", "year"):
        ir = IRv1(view="memberships", measures=["agreements.agreement_count"], time_grain=grain,
                  time=TimeRange(kind="all_time"))
        compiled = CubeClient(process).sql(translate.ir_to_cube_query(ir, doc, dialect=dialect), process.token(context))
        # the bucket that Cube writes, for every day of three years (a fixed 90 days would drift out of the quarter)
        tree = sqlglot.parse_one(re.sub(r"@_\d+|\$\d+", "NULL", compiled.sql), read=dialect).selects[0].unalias()
        for column in list(tree.find_all(sqlglot.exp.Column)):
            column.replace(sqlglot.exp.column("d"))
        sql = tree.sql("duckdb") if dialect == "postgres" else tree.sql("tsql")
        if dialect == "tsql":       # day 0 of T-SQL is 1 January 1900
            sql = re.sub(r"(?i)DATEDIFF\((\w+),", r"DATEDIFF('\1',", sql).replace("), 0)", "), TIMESTAMP '1900-01-01')")
            sql = re.sub(r"(?i)DATEADD\((\w+), ", r"dadd('\1', ", sql).replace("DATETIME2", "TIMESTAMP")
        con = duckdb.connect()
        con.execute("SET TimeZone = 'UTC'")
        con.execute("CREATE MACRO dadd(unit, n, day) AS CAST(day AS TIMESTAMP) + "
                    "to_months(CAST(n * CASE lower(unit) WHEN 'month' THEN 1 WHEN 'quarter' THEN 3 WHEN 'year' THEN 12 END AS INTEGER))")
        rows = con.execute(f"SELECT CAST(d AS date), CAST({sql} AS date) FROM generate_series(TIMESTAMP '2023-12-01', "
                           "TIMESTAMP '2026-12-31', INTERVAL 1 DAY) AS t(d)").fetchall()
        assert len(rows) > 1000 and all(b == calc._bucket_start(d, grain, "mon", month) for d, b in rows), sql


# ================================================================ added at the merge: stock measures, two periods, texts
@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
@pytest.mark.parametrize("grain", ["quarter", "year"])
def test_a_stock_measure_has_the_same_fiscal_buckets_as_the_calendar(dialect, grain):
    """semi_additive writes the bucket itself: every day of two years, every start month, run on DuckDB."""
    con = duckdb.connect()
    for month in range(1, 13):
        sql = semi_additive._bucket('"d"' if dialect == "postgres" else "[d]", grain, dialect, "mon", month)
        sql = sqlglot.transpile(f"SELECT {sql}", read=dialect, write="duckdb")[0].removeprefix("SELECT ")
        sql = sql.replace("/ 3)", "// 3)")               # T-SQL divides whole numbers to a whole number
        rows = con.execute(f"SELECT CAST(d AS date), CAST({sql} AS date) FROM generate_series(TIMESTAMP '2023-12-01', "
                           "TIMESTAMP '2025-12-31', INTERVAL 1 DAY) AS t(d)").fetchall()
        assert len(rows) > 700 and all(b == calc._bucket_start(d, grain, "mon", month) for d, b in rows), month


@pytest.mark.parametrize("asked,start", [(None, 2), ("fiscal", 2), ("gregorian", 1)])
def test_a_stock_query_gets_the_calendar_of_its_buckets(asked, start):
    doc = w.ctx("alpha", None, fiscal(2)).manifest
    ir = IRv1(view="view_a", measures=[M], time_grain="quarter", time_grain_calendar=asked, time=TimeRange(kind="all_time"))
    assert bucket_calendar(ir, policy.get_model(doc).tenant.calendar).fiscal_year_start_month == start


def fiscal(month):
    def change(doc, name):
        helpers.tenant(doc)["calendar"].update(type="fiscal_month", fiscal_year_start_month=month,
                                               fiscal_year_label="end_year")
    return change


def test_a_range_in_months_has_no_calendar_conflict():
    """"The last 6 months by quarter": months are the same in both calendars; a named calendar changes nothing."""
    cal = policy.get_model(model(2)).tenant.calendar
    ir = IRv1(view="memberships", measures=["agreements.agreement_count"], time_grain="quarter")
    months = TimeRange(kind="relative", unit="month", n=6, anchor="completed", calendar="gregorian")
    assert align_range(months, ir, cal).unit == "month"
    quarter = months.model_copy(update={"unit": "quarter"})
    with pytest.raises(ValueError):
        align_range(TimeRange(**quarter.model_dump()), ir, cal)
    assert align_range(TimeRange(**quarter.model_dump()), ir, cal, asked=False).calendar == "fiscal"     # a model default


@pytest.mark.parametrize("asked", [None, "gregorian"])
def test_a_trend_of_two_periods_by_quarter_uses_one_calendar(asked):
    starts = [(2, 5), (1, 4)][asked == "gregorian"]
    now, before = (date(2025, starts[0], 1), date(2025, starts[0] + 6, 1)), (date(2024, starts[0], 1), date(2024, starts[0] + 6, 1))
    rows = {p[0]: [(date(p[0].year, m, 1), v + n) for n, m in enumerate(starts)] for p, v in ((now, 10.0), (before, 4.0))}
    ctx = w.ctx("alpha", None, fiscal(2))
    ir = two_periods(now, before, time_grain="quarter").model_copy(update={"time_grain_calendar": asked})
    out = run_plans(ctx, gctx_of(ctx), Sides(ctx.manifest, rows), [ir], date(2025, 12, 1))
    assert out.card.status == "ok", out.runs[0].error_code
    assert [r[2:] for r in pairs(out)] == [(10.0, 4.0, 6.0), (11.0, 5.0, 6.0)]
    labels = out.card.tables[0].data.value_labels
    if asked == "gregorian":
        assert not labels
        return
    assert labels == {TIME_KEY: {"2025-02-01": "FY2026 Q1", "2025-05-01": "FY2026 Q2"},
                      BEFORE: {"2024-02-01": "FY2025 Q1", "2024-05-01": "FY2025 Q2"}}
    for text, good in (("In FY2026 Q1 the value was 10.", True), ("In FY2025 Q1 the value was 4.", True),
                       ("In FY2026 Q1 the value was 11.", False), ("In Q1 of FY26 the value was 10.", True),
                       ("In fiscal year 2026 the value was 10.", False), ("In FY2027 Q1 the value was 10.", False)):
        assert _check_result(text, [out.sr], out.ctx).ok is good, text
