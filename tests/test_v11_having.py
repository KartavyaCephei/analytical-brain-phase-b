"""v1.1 Task 16 (FLT-1 to FLT-3): a filter on the value of a group is right for every measure type, or refused.

The five made-up companies. Expected rows come from the SQL written here by hand, never from the engine. A blank value
follows the product NULL rule: only "not equal" keeps it."""
from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace

import pytest

from phase_b.contracts.ir import Filter, Having, IRv1, Rank, Share, TimeRange
from phase_b.contracts.plan import CrossFactCombine, FollowUpEdit
from phase_b.contracts.user import UserContext
from phase_b.engine import capabilities as cap
from phase_b.engine import deferred
from phase_b.engine.base import EngineResult
from phase_b.engine.crossview import run_crossview
from phase_b.engine.cube import translate
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import disclosures
from phase_b.flow.b10_shape import TIME_KEY
from phase_b.flow.b14_answer import _notes_of
from phase_b.flow.followup import EditRefused, apply_edits
from phase_b.gateway import guard
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures import world4d_shape as w
from tests.fixtures.companies import load_company, tenant_of
from tests.step3b_common import ctx, doc, ref, user
from tests.test_step3c_semi_additive import limits_set
from tests.test_step3c_sql_checks import DIALECTS, IN12, _check, _ph, _policies, _q, _refused, _tbl
from tests.test_step4d_shape_step import FakeEngine, _ok, go, make
from tests.test_v11_companies import engine_of, normal, published, warehouses  # noqa: F401 - fixtures
from tests.test_v11_no_dropped_request import ALL, CHANNEL, COMBINE, MD, NoStatement, sides
from tests.test_v1_engine import FakeProcess

RUN = asyncio.run
# operator -> hand-written condition on the value {x}
OPS = {"gt": "{x} > {a}", "gte": "{x} >= {a}", "lt": "{x} < {a}", "lte": "{x} <= {a}",
       "between": "{x} BETWEEN {a} AND {b}", "eq": "{x} = {a}", "neq": "({x} <> {a} OR {x} IS NULL)"}


def _having(measure: str, op: str, a: float, b: float) -> Having:
    return Having(measure=measure, op=op, values=[a, b] if op == "between" else [a])


def _user(name: str, key: str = "all") -> UserContext:
    return load_company(name, None).users[key]


def _run(engine, pub, usr, ir: IRv1, **kw) -> EngineResult:
    return RUN(engine.run(ir, usr, ctx(pub.tenant, pub.version), **kw))


def _rows(res: EngineResult, columns: list[str]) -> list[tuple]:
    assert res.status in ("ok", "empty"), res
    at = [res.columns.index(c) for c in columns] if res.rows else []
    return normal([tuple(r[i] for i in at) for r in res.rows])


# ================================================================ one view: every measure type, every operator
LOANS = "wh_bank.loan_book l LEFT JOIN wh_bank.branch_office b ON b.branch_code = l.booking_branch"
BY_BRANCH = ["branch_office.branch_label", "loan_book.loan_purpose"]        # one of these groups has no amount at all
VISITS = "wh_hosp.attendances v"
# the balance of the one latest day; the census of each ward on its own last day (one ward has no row on the last day)
LAST_BALANCE = ("(SELECT p.booking_branch AS k, SUM(p.closing_balance) AS v FROM wh_bank.daily_position p WHERE "
                "p.position_date = (SELECT MAX(position_date) FROM wh_bank.daily_position) GROUP BY 1) s")
LAST_CENSUS = ("(SELECT DISTINCT ON (c.ward_ref) c.ward_ref AS k, c.open_cases AS v FROM wh_hosp.open_case_census c "
               "ORDER BY c.ward_ref, c.census_date DESC) s")
# type: company, view, measure, groups, SQL of the groups, SQL of the value, FROM, two thresholds
TYPES = {
    "additive": ("bank", "lending", "loan_book.principal_total", BY_BRANCH, "b.branch_label, l.loan_purpose",
                 "SUM(l.principal)", LOANS, 15000, 82000),
    "ratio": ("bank", "lending", "loan_book.average_loan", BY_BRANCH, "b.branch_label, l.loan_purpose",
              "SUM(l.principal) / NULLIF(COUNT(l.principal), 0)", LOANS, 15000, 82000),
    "distinct": ("subscription", "memberships", "agreements.member_count", ["members.joined_via"], "m.joined_via",
                 "COUNT(DISTINCT a.member_no)",
                 "wh_sub.agreements a LEFT JOIN wh_sub.members m ON m.member_no = a.member_no", 2, 3),
    "min_max": ("hospital", "casualty", "attendances.longest_wait", ["attendances.arrival_mode"], "v.arrival_mode",
                "MAX(v.wait_minutes)", VISITS, 235.5, 236),
    "average": ("hospital", "casualty", "attendances.wait_mean", ["attendances.arrival_mode"], "v.arrival_mode",
                "AVG(v.wait_minutes)", VISITS, 110, 130),
    "stock_shared_day": ("bank", "deposits", "daily_position.balance_total", ["daily_position.booking_branch"], "s.k",
                         "SUM(s.v)", LAST_BALANCE, 10110, 10490),
    "stock_own_day": ("hospital", "census", "open_case_census.open_cases_now", ["open_case_census.ward_ref"], "s.k",
                      "SUM(s.v)", LAST_CENSUS, 11, 16),
}


def _hospital_model() -> dict:
    """The hospital with one more measure: a plain average (no company has one)."""
    model = h.clone(load_company("hospital", None).model)
    attendances = next(d for d in model["datasets"] if d["name"] == "attendances")
    mean = h.clone(next(m for m in attendances["metrics"] if m["name"] == "longest_wait"))
    mean.update(name="wait_mean", expression={"sql": "AVG(wait_minutes)"}, display_name="Mean waiting time")
    attendances["metrics"].append(mean)
    next(v for v in h.views(model) if v["name"] == "casualty")["measures"].append("attendances.wait_mean")
    return model


@pytest.fixture(scope="module")
def hospital(warehouses, pb_db):                                            # noqa: F811
    return w4.publish_doc(SimpleNamespace(dsn=warehouses("hospital")), pb_db, _hospital_model(),
                          tenant=tenant_of("hospital"))


@pytest.mark.parametrize("kind", TYPES)
def test_every_operator_equals_the_hand_written_sql(warehouses, published, hospital, pb_db, kind):  # noqa: F811
    name, view, measure, dims, groups, value, source, a, b = TYPES[kind]
    dsn, pub = warehouses(name), hospital if name == "hospital" else published(name)
    with engine_of(dsn, pb_db, pub) as engine:
        for op, condition in OPS.items():
            ir = IRv1(view=view, measures=[measure], dimensions=dims, time=ALL, having=[_having(measure, op, a, b)])
            expected = ref(dsn, f"SELECT {groups}, {value} FROM {source} GROUP BY {groups} "
                                f"HAVING {condition.format(x=value, a=a, b=b)}")
            assert _rows(_run(engine, pub, _user(name), ir), [*dims, measure]) == normal(expected), op


def test_a_whole_number_measure_takes_a_fraction_and_two_conditions(warehouses, published, pb_db):      # noqa: F811
    dsn, pub, count = warehouses("subscription"), published("subscription"), "agreements.member_count"
    ir = IRv1(view="memberships", measures=[count], dimensions=["members.joined_via"], time=ALL,
              having=[Having(measure=count, op="gt", values=[1.5]), Having(measure=count, op="lt", values=[2.5])])
    with engine_of(dsn, pb_db, pub) as engine:
        assert _rows(_run(engine, pub, _user("subscription"), ir), ["members.joined_via", count]) == normal(ref(
            dsn, "SELECT m.joined_via, COUNT(DISTINCT a.member_no) FROM wh_sub.agreements a "
                 "LEFT JOIN wh_sub.members m ON m.member_no = a.member_no GROUP BY 1 "
                 "HAVING COUNT(DISTINCT a.member_no) > 1.5 AND COUNT(DISTINCT a.member_no) < 2.5"))


def test_a_stock_filter_by_month_and_a_cut_inner_result(warehouses, published, pb_db):                  # noqa: F811
    """The filter reads the balance after the day is chosen. It may not hide that the inner rows were cut."""
    dsn, pub, balance = warehouses("bank"), published("bank"), "daily_position.balance_total"
    base = dict(view="deposits", measures=[balance], dimensions=["daily_position.booking_branch"], time=ALL)
    with engine_of(dsn, pb_db, pub) as engine:
        res = _run(engine, pub, _user("bank"), IRv1(**base, time_grain="month",
                                                    having=[Having(measure=balance, op="gte", values=[10490])]))
        assert _rows(res, ["daily_position.booking_branch", balance]) == normal(ref(
            dsn, f"SELECT s.k, s.v FROM {LAST_BALANCE} WHERE s.v >= 10490"))
        with limits_set(semi_additive_inner_cap=5):
            nothing_left = IRv1(**base, having=[Having(measure=balance, op="gt", values=[1e12])])
            res = _run(engine, pub, _user("bank"), nothing_left)
        assert (res.status, res.error_code) == ("error", "semi_additive_inner_truncated")


def test_a_limited_user_gets_the_groups_of_the_allowed_rows_only(warehouses, published, pb_db):         # noqa: F811
    dsn, pub, lent = warehouses("bank"), published("bank"), "loan_book.principal_total"
    ir = IRv1(view="lending", measures=[lent], dimensions=["loan_book.loan_purpose"], time=ALL,
              having=[Having(measure=lent, op="gt", values=[3000])])
    with engine_of(dsn, pb_db, pub) as engine:
        res = _run(engine, pub, _user("bank", "branch_officer"), ir)
    assert _rows(res, ["loan_book.loan_purpose", lent]) == normal(ref(
        dsn, "SELECT loan_purpose, SUM(principal) FROM wh_bank.loan_book WHERE booking_branch = 'BR-SUED' "
             "GROUP BY 1 HAVING SUM(principal) > 3000"))


# ================================================================ one currency for the complete result (CUR-5)
def test_a_group_filter_never_hides_a_second_currency(warehouses, published, pb_db):                    # noqa: F811
    dsn, pub, value = warehouses("multi_country"), published("multi_country"), "trade_entries.trade_value"
    market, desk = "trade_entries.market_name", "trade_entries.desk_name"

    def ir(op, values, dim=market, **kw):
        return IRv1(view="trading", measures=[value], dimensions=[dim], time=ALL,
                    having=[Having(measure=value, op=op, values=values)], **kw)

    with engine_of(dsn, pb_db, pub) as engine:
        usr = _user("multi_country")
        # only Saltmere (one currency) is left, only no group is left: other markets with other currencies were compared
        for hidden in (ir("between", [54000, 55000]), ir("gt", [1e9]), ir("gt", [1e9], time_grain="month")):
            res = _run(engine, pub, usr, hidden)
            assert (res.status, res.error_code, res.rows, res.columns) == ("not_covered", "mixed_currency", [], [])
        one = Filter(member=market, op="eq", values=["Saltmere"])
        res = _run(engine, pub, usr, ir("gt", [16500], desk, filters=[one]))
        assert _rows(res, [desk, value]) == normal(ref(
            dsn, "SELECT desk_name, SUM(gross_amount) FROM wh_multi.trade_entries WHERE market_name = 'Saltmere' "
                 "GROUP BY 1 HAVING SUM(gross_amount) > 16500"))
        assert _run(engine, pub, usr, ir("gt", [1e9], desk, filters=[one])).status == "empty"


# ================================================================ a calculated value: on the complete joined rows
WAIT, MODE = "attendances.wait_total", "attendances.arrival_mode"
LATE = "SELECT arrival_mode AS k, SUM(wait_minutes) AS v FROM wh_hosp.attendances WHERE arrived_on BETWEEN " \
       "'2025-04-06' AND '2025-04-10' GROUP BY 1"
EARLY = "SELECT arrival_mode AS k, SUM(wait_minutes) AS v FROM wh_hosp.attendances WHERE arrived_on BETWEEN " \
        "'2025-04-01' AND '2025-04-05' AND (arrival_mode <> 'police' OR arrival_mode IS NULL) GROUP BY 1"
JOINED = f"({LATE}) a LEFT JOIN ({EARLY}) b ON a.k IS NOT DISTINCT FROM b.k"          # police has no early value
# derived value -> hand-written SQL, two thresholds
DERIVED = {"diff": ("(a.v - b.v)", 106.5, 162.5), "abs_diff": ("ABS(a.v - b.v)", 106.5, 162.5),
           "pct_diff": ("((a.v - b.v) / NULLIF(b.v, 0))", 0.1, 0.5), "ratio": ("(a.v / NULLIF(b.v, 0))", 1.1, 1.5),
           WAIT: ("a.v", 699, 714)}


def _two_periods(**extra) -> list[IRv1]:
    """The later five days, then the earlier five days without one arrival mode."""
    def side(first: int, end: int, **kw) -> IRv1:
        return IRv1(view="casualty", measures=[WAIT], dimensions=[MODE], time=TimeRange(
            kind="absolute", start=date(2025, 4, first), end=date(2025, 4, end)), **kw)
    return [side(6, 11, **extra), side(1, 6, filters=[Filter(member=MODE, op="neq", values=["police"])])]


@pytest.mark.parametrize("measure", DERIVED)
def test_a_filter_on_joined_rows_equals_the_hand_written_sql(warehouses, published, pb_db, measure):    # noqa: F811
    dsn, pub = warehouses("hospital"), published("hospital")
    value, low, high = DERIVED[measure]
    with engine_of(dsn, pb_db, pub) as engine:
        def go_(**extra):
            res = RUN(run_crossview(engine, _two_periods(**extra), CrossFactCombine(side_indices=[0, 1], ops=["diff"]),
                                    _user("hospital"), ctx(pub.tenant, pub.version), card=True))
            assert res.status in ("ok", "empty"), res
            return [r[:3] for r in res.rows]

        for op, condition in OPS.items():
            expected = ref(dsn, f"SELECT a.k, a.v, b.v FROM {JOINED} WHERE {condition.format(x=value, a=low, b=high)}")
            assert normal(go_(having=[_having(measure, op, low, high)])) == normal(expected), op
        # the filter is applied before the rank
        top = go_(having=[_having(measure, "lt", high, high)], rank=Rank(by=WAIT, n=1))
        assert normal(top) == normal(ref(dsn, f"SELECT a.k, a.v, b.v FROM {JOINED} WHERE {value} < {high} "
                                              "ORDER BY a.v DESC LIMIT 1"))


def test_a_cut_joined_result_with_a_filter_on_a_calculated_value_is_refused():
    class Cut(NoStatement):
        async def run(self, ir, *a, **kw):
            assert ir.having == []                              # a side is never filtered on its own
            return EngineResult([("k", 1.0)] * ir.limit, [], "ok")

    irs = sides("rows", limit=3, having=[Having(measure="diff", op="gt", values=[1])])
    res = RUN(run_crossview(Cut(), irs, COMBINE, user("t1", "role_b2"), ctx("t1"), card=True))
    assert (res.status, res.error_code, res.rows) == ("not_covered", "cross_fact_truncated_v1_1", [])


# ================================================================ refused, with no statement
OTHER = Having(measure="flows_b.measure_e", op="gt", values=[1])
REFUSED = [("having_derived", dict(having=[Having(measure="diff", op="gt", values=[1])]), ["single"]),
           ("having_not_selected", dict(having=[OTHER]), ["single", "rows"]),
           ("cross_view_totals_having", dict(having=[Having(measure=MD, op="gt", values=[1])]), ["totals", "scalar"]),
           ("filter_values_unclear", dict(having=[Having(measure=MD, op="gt", values=[1, 2])]), ["single", "rows"]),
           ("filter_values_unclear", dict(having=[Having(measure=MD, op="eq", values=[])]), ["single", "rows"])]


@pytest.mark.parametrize("code,extra,paths", REFUSED)
def test_a_filter_that_is_not_built_is_refused_before_any_statement(code, extra, paths):
    code = code if code in cap.REFUSALS else cap.PREFIX + code
    assert disclosures.NOT_SUPPORTED[code]
    for path in paths:
        if path == "single":
            engine = CubeEngine(FakeProcess(), lambda: None)
            engine.register("t1", 1, doc("beta"))
            res = RUN(engine.run(sides("rows", **extra)[0], user("t1", "role_b2"), ctx("t1")))
            assert engine.client.requests == []
        else:
            res = RUN(run_crossview(NoStatement(), sides(path, **extra), COMBINE, user("t1", "role_b2"), ctx("t1"),
                                    card=True))
        assert (res.status, res.error_code, res.rows) == ("not_covered", code, []), path


def test_a_calculated_filter_over_three_sides_is_refused():
    irs = [*sides("rows", having=[Having(measure="diff", op="gt", values=[1])]), sides("rows")[0]]
    three = CrossFactCombine(side_indices=[0, 1, 2])
    assert deferred.cross_view_code(irs[0], three, doc("beta"), "postgres", 2, card=True) == cap.CROSS_OPS_SIDES


# ================================================================ the security check: the row policy is in WHERE
@pytest.mark.parametrize("dialect", DIALECTS)
def test_the_row_policy_must_be_in_where_never_only_in_the_group_filter(dialect):
    region = f"{_q(dialect, 'e')}.{_q(dialect, 'region_code')}"
    allowed = f"({region} IN ({_ph(dialect, 1)}, {_ph(dialect, 2)}))"
    text = (f"SELECT {region} AS k, SUM({_q(dialect, 'e')}.{_q(dialect, 'amount')}) AS m FROM {_tbl(dialect)} AS "
            f"{_q(dialect, 'e')} {{where}} GROUP BY {region} HAVING {{having}}")
    total = f"SUM({_q(dialect, 'e')}.{_q(dialect, 'amount')}) > {_ph(dialect, 3)}"
    params, policies = ["code_1", "code_2", "100"], _policies([IN12])
    _check(text.format(where=f"WHERE {allowed}", having=total), params, dialect, policies)
    _refused(text.format(where="", having=f"{allowed} AND {total}"), params, dialect, policies)


@pytest.fixture(scope="module")
def tsql_engine():
    proc = CubeProcess(engine="mssql").start()
    try:
        engine = CubeEngine(proc, lambda: None)
        for name in ("bank", "subscription", "hospital"):
            model = _hospital_model() if name == "hospital" else load_company(name, None).model
            engine.register(tenant_of(name), 1, model)
        yield engine
    finally:
        proc.stop()


@pytest.mark.parametrize("kind", TYPES)
def test_t_sql_has_the_filter_as_a_bound_value_in_having(tsql_engine, kind):
    """Text only: the compile step also runs the security check on it (the bank officer has a row policy)."""
    name, view, measure, dims, *_ = TYPES[kind]
    usr = _user(name, "branch_officer" if name == "bank" else "all")
    for op in OPS:
        ir = IRv1(view=view, measures=[measure], dimensions=dims, time=ALL, limit=5,
                  having=[_having(measure, op, 12345, 67890)])
        cq = tsql_engine.compile(ir, usr, ctx(tenant_of(name)))
        assert "HAVING" in cq.sql.upper() and "12345" not in cq.sql
        assert {"12345", "67890"} & set(cq.params) == ({"12345", "67890"} if op == "between" else {"12345"})
        guard.check(cq.sql, "tsql")
        guard.add_row_limit(cq.sql, "tsql", 1000)


# ================================================================ total and share before the filter (FLT-3), months
NAME, NOTE = "beta", disclosures.NOTE + "total_before_group_filter"


def _shape(ir, rows, columns, total=None):
    engine = FakeEngine(results=[_ok([(total,)], [w.measure(NAME)])] if total is not None else [])
    step, context, gctx = make(engine)
    return RUN(go(step, context, gctx, ir, rows, columns)), engine


def test_a_share_is_of_the_total_before_the_group_filter_and_says_so():
    d, m = w.dim_of(NAME), w.measure(NAME)
    ir = w.make_ir(NAME, dimensions=[d], share=Share(measure=m, by=d), having=[Having(measure=m, op="gt", values=[50])])
    out, engine = _shape(ir, [("c0", 60.0)], [d, m], total=100.0)
    assert engine.calls[0]["ir"].having == []
    assert [r["share"] for r in out.rows] == [0.6]
    assert disclosures.TEXTS["total_before_group_filter"] in _notes_of([out.run], w.ctx(NAME))      # on the card
    out, _ = _shape(ir.model_copy(update={"having": []}), [("c0", 60.0)], [d, m], total=100.0)
    assert NOTE not in out.run.derived_labels


def test_a_month_that_the_group_filter_removed_never_comes_back_as_zero():
    m, t = w.measure(NAME), w.W[NAME].fact + "." + w.W[NAME].time_field
    ir = w.make_ir(NAME, time_grain="month", having=[Having(measure=m, op="gt", values=[50])],
                   time=TimeRange(kind="absolute", start=date(2025, 1, 1), end=date(2025, 6, 1), time_dim=t))
    out, _ = _shape(ir, [(date(2025, 1, 1), 60.0), (date(2025, 5, 1), 70.0)], [t, m])
    assert [(r[TIME_KEY], r[m]) for r in out.rows] == [("2025-01-01", 60.0), ("2025-05-01", 70.0)]
    assert out.run.rows_meta.gap_filled_buckets == []
    assert out.run.rows_meta.partial_period_buckets == ["2025-05-01"]          # the data ends on 15 May


def test_a_follow_up_cannot_change_the_groups_under_a_group_filter():
    base = sides("rows", having=[Having(measure=MD, op="gt", values=[1])])[0]
    with pytest.raises(EditRefused):
        apply_edits(base, [FollowUpEdit(op="set_grouping", dimensions=[CHANNEL])])
    with pytest.raises(EditRefused):
        apply_edits(base, [FollowUpEdit(op="set_time_grain", grain="month")])


def test_a_group_filter_goes_to_cube_as_plain_numbers():
    """Cube gets texts. A whole-number column cannot be compared with "2.0" or "1e+16"."""
    m = "agreements.member_count"

    def sent(op, *values):
        ir = IRv1(view="memberships", measures=[m], time=ALL, having=[Having(measure=m, op=op, values=list(values))])
        return [(f["operator"], f["values"]) for f in
                translate.ir_to_cube_query(ir, load_company("subscription", None).model)["filters"]]

    assert sent("gt", 100) == [("gt", ["100"])] and sent("eq", 1e16) == [("equals", ["10000000000000000"])]
    assert sent("gt", 2.5) == [("gt", ["2"])] and sent("gte", 2.5) == [("gte", ["3"])]
    assert sent("between", 1.5, 3.5) == [("gte", ["2"]), ("lte", ["3"])]
