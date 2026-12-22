"""v1.1 Task 17 (FLT-4 to FLT-6): a date filter with several dates means any of them ("in") or none of them ("not in");
a filter that needs one value and has several is refused; a date filter replaces the default time range of the view.

Made-up companies. Expected numbers come from the SQL written here by hand."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace

import psycopg
import pytest

from phase_b.contracts.ir import Filter, IRv1, Share, TimeRange
from phase_b.contracts.plan import CrossFactCombine, NotCoveredReason
from phase_b.engine import capabilities as cap
from phase_b.engine.crossview import run_crossview
from phase_b.engine.cube import translate
from phase_b.engine.cube.engine import CubeEngine
from phase_b.flow import b6_resolve, disclosures, notes
from phase_b.flow.b10_shape import TIME_KEY
from phase_b.flow.followup import base_of
from phase_b.gateway import guard
from phase_b.index import policy
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures import world4d_shape as w
from tests.fixtures.companies import load_company, tenant_of
from tests.step3b_common import admin_dsn_of, ctx, ref
from tests.test_step3c_sql_checks import DIALECTS, IN12, _check, _ph, _policies, _q, _refused, _tbl
from tests.test_step4d_shape_step import FakeEngine, go, make
from tests.test_v11_companies import engine_of, normal, published, warehouses  # noqa: F401 - fixtures
from tests.test_v11_having import tsql_engine  # noqa: F401 - fixture
from tests.test_v1_engine import FakeProcess

RUN = asyncio.run
SEEN, CALLED, COUNT = "attendances.seen_on", "attendances.called_at", "attendances.visit_count"
D1, D2, D3 = date(2025, 4, 2), date(2025, 4, 5), date(2025, 4, 9)
ALL = TimeRange(kind="all_time")


@pytest.fixture(scope="module")
def hospital(warehouses, pb_db):                                            # noqa: F811
    """The hospital with a date-time column: called at 00:00 or at 23:30 of the day the patient was seen, else blank.
    The view has a default time range (April 2025, first week) and works in UTC."""
    dsn = warehouses("hospital")
    with psycopg.connect(admin_dsn_of(dsn), autocommit=True) as conn:
        conn.execute("ALTER TABLE wh_hosp.attendances ADD COLUMN called_at timestamp")
        conn.execute("UPDATE wh_hosp.attendances SET called_at = seen_on + "
                     "CASE WHEN visit_no % 2 = 0 THEN interval '0' ELSE interval '23 hours 30 minutes' END")
    model = h.clone(load_company("hospital", None).model)
    attendances = next(d for d in model["datasets"] if d["name"] == "attendances")
    called = h.clone(next(f for f in attendances["fields"] if f["name"] == "seen_on"))
    called.update(name="called_at", expression={"sql": "called_at"}, datatype="DateTime", display_name="Time called")
    attendances["fields"].append(called)
    view = next(v for v in h.views(model) if v["name"] == "casualty")
    view["time_dimensions"].append(CALLED)
    view["ext"].update(timezone="UTC", default_time_range={"kind": "absolute", "start": "2025-04-01",
                                                           "end": "2025-04-08"})
    pub = w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, model, tenant=tenant_of("hospital"))
    with engine_of(dsn, pb_db, pub) as engine:
        yield SimpleNamespace(dsn=dsn, engine=engine, pub=pub, user=load_company("hospital", None).users["all"])


def _count(world, *filters, time=ALL) -> int:
    ir = IRv1(view="casualty", measures=[COUNT], filters=list(filters), time=time)
    res = RUN(world.engine.run(ir, world.user, ctx(world.pub.tenant, world.pub.version)))
    assert res.status == "ok", res
    return res.rows[0][0]


def _expected(world, where: str) -> int:
    return ref(world.dsn, f"SELECT COUNT(*) FROM wh_hosp.attendances WHERE {where}")[0][0]


# ================================================================ each operator, one and several dates
# {d}: the day of the column. A blank date is never "one of the dates" and stays in "none of the dates".
CASES = [("eq", [D1], None, "{d} = '2025-04-02'"),
         ("in", [D1, D2], None, "{d} IN ('2025-04-02', '2025-04-05')"),
         ("in", [D1, D2, D3], None, "{d} IN ('2025-04-02', '2025-04-05', '2025-04-09')"),
         ("neq", [D1], None, "{d} IS DISTINCT FROM '2025-04-02'"),
         ("neq", [D1], "exclude", "{d} <> '2025-04-02'"),
         ("not_in", [D1, D2], None, "({d} NOT IN ('2025-04-02', '2025-04-05') OR {d} IS NULL)"),
         ("not_in", [D1, D2, D3], None, "({d} NOT IN ('2025-04-02', '2025-04-05', '2025-04-09') OR {d} IS NULL)"),
         ("not_in", [D1, D2], "include", "({d} NOT IN ('2025-04-02', '2025-04-05') OR {d} IS NULL)"),
         ("not_in", [D1, D2], "exclude", "{d} NOT IN ('2025-04-02', '2025-04-05')"),
         ("gt", [D2], None, "{d} > '2025-04-05'"), ("gte", [D2], None, "{d} >= '2025-04-05'"),
         ("lt", [D2], None, "{d} < '2025-04-05'"), ("lte", [D2], None, "{d} <= '2025-04-05'"),
         ("between", [D1, D2], None, "{d} BETWEEN '2025-04-02' AND '2025-04-05'")]


@pytest.mark.parametrize("member,day", [(SEEN, "seen_on"), (CALLED, "called_at::date")])
def test_every_date_operator_equals_the_hand_written_sql(hospital, member, day):
    for op, dates, null_policy, where in CASES:
        f = Filter(member=member, op=op, values=dates, null_policy=null_policy)
        assert _count(hospital, f) == _expected(hospital, where.format(d=day)), (op, dates, null_policy)


def test_two_date_filters_are_both_applied(hospital):
    assert _count(hospital, Filter(member=SEEN, op="in", values=[D1, D2, D3]),
                  Filter(member=SEEN, op="not_in", values=[D2, D3])) == _expected(hospital, "seen_on = '2025-04-02'")


# ================================================================ one value needed (FLT-5): refused, no statement
@pytest.mark.parametrize("op,values", [("gt", [D1, D2]), ("gte", [D1, D2]), ("lt", [D1, D2]), ("lte", [D1, D2]),
                                       ("eq", []), ("in", [])])
@pytest.mark.parametrize("member", [SEEN, "wards.ward_name"])
def test_a_filter_without_one_clear_value_is_refused(member, op, values):
    engine = CubeEngine(FakeProcess(), lambda: None)
    pub = load_company("hospital", None)
    engine.register(tenant_of("hospital"), 1, pub.model)
    ir = IRv1(view="casualty", measures=[COUNT], time=ALL, filters=[Filter(member=member, op=op, values=values)])
    res = RUN(engine.run(ir, pub.users["all"], ctx(tenant_of("hospital"))))
    assert (res.status, res.error_code, engine.client.requests) == ("not_covered", "filter_values_unclear", [])
    assert "filter_values_unclear" in cap.literals(NotCoveredReason)
    assert disclosures.NOT_SUPPORTED["filter_values_unclear"]


# ================================================================ the default time range (FLT-6)
ARRIVED = "attendances.arrived_on"


def _resolved(world, *filters):
    calendar = policy.get_model(world.pub.manifest).tenant.calendar.model_dump(mode="json")
    loaded = SimpleNamespace(manifest=world.pub.manifest, settings={"calendar": calendar}, user=world.user)
    ir = IRv1(view="casualty", measures=[COUNT], filters=list(filters))
    return b6_resolve.resolve_ir(ir, loaded, now=datetime(2025, 5, 1, 12, tzinfo=timezone.utc)), loaded


def test_a_date_filter_on_the_main_time_field_replaces_the_default_range(hospital):
    dates = Filter(member=ARRIVED, op="in", values=[D1, D3])                       # 9 April: not in the default range
    want = _expected(hospital, "arrived_on IN ('2025-04-02', '2025-04-09')")
    assert _count(hospital, dates, time=None) == want                              # the engine on its own
    resolved, loaded = _resolved(hospital, dates)                                  # and after the flow set the time
    assert _count(hospital, dates, time=resolved.ir.time) == want
    assert (resolved.time.start, resolved.time.source, resolved.applied) == (None, "date_filter", [])
    assert notes.default_notes_of(resolved) == {}                                  # not "no date was given"
    assert base_of(resolved, loaded)["time"] is None                               # a follow-up decides it again


def test_another_date_field_keeps_the_default_range(hospital):
    seen = Filter(member=SEEN, op="in", values=[D1, D3])
    assert _count(hospital, seen, time=None) == _expected(hospital, "seen_on IN ('2025-04-02', '2025-04-09') AND "
                                                          "arrived_on >= '2025-04-01' AND arrived_on < '2025-04-08'")
    assert _resolved(hospital, seen)[0].time.source == "default_time_range"


def test_has_a_date_is_no_date_range(hospital):
    """"Has an arrival date" names no date: the default range stays."""
    assert _resolved(hospital, Filter(member=ARRIVED, op="is_not_null"))[0].time.source == "default_time_range"


def test_an_unfiltered_total_keeps_the_dates_that_replaced_the_range():
    model = load_company("hospital", None).model
    ir = IRv1(view="casualty", measures=[COUNT], share=Share(measure=COUNT, by="wards.ward_name"), filters=[
        Filter(member=ARRIVED, op="eq", values=[D1]), Filter(member="wards.ward_name", op="eq", values=["Ward 7B"])])
    q = translate.ir_to_cube_query(ir, model, slice_filters=False)
    assert q["filters"] == [{"member": "casualty.attendances__arrived_on", "operator": "inDateRange",
                             "values": ["2025-04-02", "2025-04-02"]}]


def test_the_answer_names_the_date_filter_and_a_removed_month_is_not_zero():
    name = "beta"
    m, t = w.measure(name), w.W[name].fact + "." + w.W[name].time_field
    dates = Filter(member=t, op="in", values=[date(2025, 1, 6), date(2025, 3, 6)])
    step, context, gctx = make(FakeEngine())
    rows, months = [(date(2025, 1, 1), 5.0), (date(2025, 3, 1), 7.0)], ["2025-01-01", "2025-03-01"]
    for time in (TimeRange(kind="all_time", time_dim=t),
                 TimeRange(kind="absolute", start=date(2025, 1, 1), end=date(2025, 5, 1), time_dim=t)):
        ir = w.make_ir(name, time_grain="month", filters=[dates], time=time)
        given = b6_resolve.ResolvedRange(time.start, time.end, "ir" if time.start else "date_filter")
        out = RUN(go(step, context, gctx, ir, rows, [t, m], w.resolved_of(ir, time=given)))
        assert [r[TIME_KEY] for r in out.rows] == months or time.start is None
        assert len(out.rows) == 2 and "all time" not in out.subtitle
    # "has a date" removes no month: a month without rows is still filled
    ir = w.make_ir(name, time_grain="month", filters=[Filter(member=t, op="is_not_null")], time=time)
    out = RUN(go(step, context, gctx, ir, rows, [t, m]))
    assert [r[TIME_KEY] for r in out.rows][:3] == ["2025-01-01", "2025-02-01", "2025-03-01"]


# ================================================================ dates on one side of a comparison
LENT, PAID, LABEL = "loan_book.principal_total", "loan_book.paid_out_on", "branch_office.branch_label"
LOAN_DAYS = [date(2024, 5, 6), date(2024, 11, 2), date(2025, 2, 14)]               # one loan of each branch
LOAN_DATES = "('2024-05-06', '2024-11-02', '2025-02-14')"


@pytest.mark.parametrize("op,words", [("in", "IN"), ("not_in", "NOT IN")])
def test_dates_on_one_compared_side_equal_the_hand_written_sql(warehouses, published, pb_db, op, words):   # noqa: F811
    dsn, pub = warehouses("bank"), published("bank")
    loans = "wh_bank.loan_book l LEFT JOIN wh_bank.branch_office b ON b.branch_code = l.booking_branch"
    where = f"l.paid_out_on {words} {LOAN_DATES}"

    def compare(engine, dims):
        base = dict(view="lending", measures=[LENT], dimensions=dims, time=ALL)
        irs = [IRv1(**base, filters=[Filter(member=PAID, op=op, values=LOAN_DAYS)]), IRv1(**base)]
        res = RUN(run_crossview(engine, irs, CrossFactCombine(side_indices=[0, 1]),
                                load_company("bank", None).users["all"], ctx(pub.tenant, pub.version), card=True))
        assert res.status == "ok", res
        return res

    with engine_of(dsn, pb_db, pub) as engine:
        rows = compare(engine, [LABEL]).rows
        assert normal([r[:3] for r in rows]) == normal(ref(
            dsn, f"SELECT b.branch_label, SUM(l.principal) FILTER (WHERE {where}), SUM(l.principal) FROM {loans} "
                 "GROUP BY 1"))
        totals = compare(engine, []).side_totals
        assert [totals[0][LENT], totals[1][LENT]] == list(ref(
            dsn, f"SELECT SUM(l.principal) FILTER (WHERE {where}), SUM(l.principal) FROM {loans}")[0])


# ================================================================ dates and row security
@pytest.mark.parametrize("op", ["in", "not_in"])
def test_t_sql_dates_pass_the_security_check(tsql_engine, op):                                         # noqa: F811
    """Text only: compile runs the security check on the OR that Cube wrote next to the row policy."""
    ir = IRv1(view="lending", measures=[LENT], time=ALL, limit=5,
              filters=[Filter(member=PAID, op=op, values=LOAN_DAYS)])
    cq = tsql_engine.compile(ir, load_company("bank", None).users["branch_officer"], ctx(tenant_of("bank")))
    for day in LOAN_DAYS:
        assert any(str(p).startswith(day.isoformat()) for p in cq.params)
    guard.check(cq.sql, "tsql")


def test_an_or_of_dates_shows_allowed_rows_only(warehouses, published, pb_db):                          # noqa: F811
    dsn, pub, branch = warehouses("bank"), published("bank"), "loan_book.booking_branch"
    officer = load_company("bank", None).users["branch_officer"]
    with engine_of(dsn, pb_db, pub) as engine:
        for op, words in (("in", "IN"), ("not_in", "NOT IN")):
            ir = IRv1(view="lending", measures=[LENT], dimensions=[branch], time=ALL,
                      filters=[Filter(member=PAID, op=op, values=LOAN_DAYS)])
            res = RUN(engine.run(ir, officer, ctx(pub.tenant, pub.version)))
            assert res.status == "ok" and normal(res.rows) == normal(ref(
                dsn, f"SELECT booking_branch, SUM(principal) FROM wh_bank.loan_book WHERE booking_branch = 'BR-SUED' "
                     f"AND paid_out_on {words} {LOAN_DATES} GROUP BY 1"))


@pytest.mark.parametrize("dialect", DIALECTS)
def test_the_security_check_refuses_an_or_that_weakens_the_row_policy(dialect):
    region, day = (f"{_q(dialect, 'e')}.{_q(dialect, c)}" for c in ("region_code", "date_a"))
    allowed = f"({region} IN ({_ph(dialect, 1)}, {_ph(dialect, 2)}))"
    dates = " OR ".join(f"({day} >= {_ph(dialect, n)} AND {day} <= {_ph(dialect, n + 1)})" for n in (3, 5))
    text = f"SELECT COUNT(*) AS n FROM {_tbl(dialect)} AS {_q(dialect, 'e')} WHERE "
    params = ["code_1", "code_2", "2025-01-05", "2025-01-05", "2025-01-09", "2025-01-09"]
    policies = _policies([IN12])
    _check(f"{text}{allowed} AND ({dates})", params, dialect, policies)
    _refused(f"{text}{allowed} AND {dates}", params, dialect, policies)            # no brackets: AND binds first
    _refused(f"{text}({allowed} OR {dates})", params, dialect, policies)


# ================================================================ what Cube gets
def test_several_dates_go_to_cube_as_an_or_of_days_and_an_and_of_other_days():
    model, member = load_company("hospital", None).model, "casualty.attendances__seen_on"

    def sent(op, null_policy=None):
        ir = IRv1(view="casualty", measures=[COUNT], time=ALL,
                  filters=[Filter(member=SEEN, op=op, values=[D1, D2], null_policy=null_policy)])
        return translate.ir_to_cube_query(ir, model)["filters"]

    def day(op, *d):
        return {"member": member, "operator": op, "values": [x.isoformat() for x in d]}

    blank = {"member": member, "operator": "notSet"}
    assert sent("in") == [{"or": [day("inDateRange", D1, D1), day("inDateRange", D2, D2)]}]
    assert sent("not_in") == [{"or": [day("beforeDate", d), day("afterDate", d), blank]} for d in (D1, D2)]
    assert sent("not_in", "exclude") == [{"or": [day("beforeDate", d), day("afterDate", d)]} for d in (D1, D2)]
