"""v1.0 lane "engine and semantic model" (owner, 21 Dec 2026): review blockers that gave silent wrong numbers.
Unit tests on both synthetic fixtures (F-alpha, F-beta): no warehouse, no Cube process (a fake process; a refusal must
happen before any Cube request). The database tests of the same items are in tests/test_v1_engine_db.py.
Synthetic names only (spec 0.1)."""
from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from phase_b.contracts.ir import Compare, IRv1, TimeRange
from phase_b.contracts.user import UserContext
from phase_b.engine import deferred
from phase_b.engine.cube.engine import CubeEngine
from phase_b.gateway.gateway import GatewayContext
from phase_b.contracts.s1_ext import WarehousePolicy
from tests.fixtures import helpers as h

FIXTURES = Path(__file__).parent / "fixtures"
RUN = asyncio.run

# per fixture: one view, its measures, a dimension and the time dimension (all from the fixture model)
W = {
    "alpha": SimpleNamespace(view="view_a", measure="events_a.measure_a", measure_2="events_a.measure_b",
                             dim="events_a.region_code", time="events_a.date_a", role="role_all"),
    "beta": SimpleNamespace(view="view_b", measure="flows_b.measure_d", measure_2="flows_b.measure_e",
                            dim="flows_b.channel_b", time="flows_b.date_b", role="role_b2"),
}


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def doc(name: str) -> dict:
    return h.clone(h.read_doc(FIXTURES / name / "model.yaml"))


class FakeProcess:
    """Stands in for the Cube process: registering is a no-op; any Cube request fails the test."""
    engine = "postgres"
    base_url = "http://cube.invalid"

    def register_model(self, *a, **k):
        pass

    def token(self, *a, **k):
        raise AssertionError("a refused query must never reach Cube")


def engine_for(name: str):
    eng = CubeEngine(FakeProcess(), lambda: (_ for _ in ()).throw(AssertionError("no gateway call expected")))
    eng.register("tenant_unit", 1, doc(name))
    return eng


def run(name: str, ir: IRv1):
    eng = engine_for(name)
    user = UserContext(tenant_id="tenant_unit", user_id="u1", roles=[W[name].role], attributes={})
    ctx = GatewayContext(tenant_id="tenant_unit", user_id="u1", turn_id="t1", model_version=1, policy_hash="p",
                         data_freshness=None, warehouse_policy=WarehousePolicy())
    res = RUN(eng.run(ir, user, ctx, today=date(2026, 3, 15)))
    assert eng.client.requests == []
    return res


def ir(name: str, **kw) -> IRv1:
    w = W[name]
    base = dict(view=w.view, measures=[w.measure], time=TimeRange(kind="absolute", start=date(2026, 1, 1),
                                                                  end=date(2026, 2, 1)))
    return IRv1(**{**base, **kw})


# ================================================================ B1: a compare inside one view (single plan)
@pytest.mark.parametrize("kind", ["previous_period", "same_period_last_year", "segments", "arbitrary_periods"])
def test_b1_a_single_view_compare_is_refused_loudly_not_dropped(name, kind):
    extra = {}
    if kind == "arbitrary_periods":
        extra = dict(period_a=TimeRange(kind="absolute", start=date(2025, 1, 1), end=date(2025, 2, 1)),
                     period_b=TimeRange(kind="absolute", start=date(2026, 1, 1), end=date(2026, 2, 1)))
    res = run(name, ir(name, compare=Compare(kind=kind, ops=["diff"], **extra)))
    assert (res.status, res.error_code) == ("not_covered", "deferred_feature:single_view_compare")
    assert res.rows == []


def test_b1_the_code_is_a_stable_not_covered_reason_on_the_card():
    from phase_b.flow.turn import _not_covered_fields
    assert _not_covered_fields("deferred_feature:single_view_compare", None) == {
        "not_covered_reason": "deferred_feature", "not_covered_detail": "deferred_feature:single_view_compare"}


def test_b1_cross_view_sides_keep_their_compare(name):
    """A compare split into two plans with a combine is built (cross-view 7A.4); its sides carry the compare and
    must not be refused by the cross-view dispatch."""
    side = ir(name, compare=Compare(kind="segments", ops=["diff"]))
    assert deferred.deferred_code(side, doc(name)) is None


def test_b1_a_plain_single_view_query_is_not_refused(name):
    assert deferred.single_view_code(ir(name), doc(name)) is None


# ================================================================ B2: single-view results cut at the row limit
from phase_b.config import LIMITS                                   # noqa: E402
from phase_b.engine.base import CompiledQuery                       # noqa: E402

CAP = LIMITS.gateway_row_limit


def engine_with_rows(name: str, n_rows: int):
    """An engine whose compile is a stub (records the IR) and whose gateway returns `n_rows` rows."""
    seen: list[IRv1] = []

    class Gw:
        async def run(self, sql, params, ctx, **kw):
            return SimpleNamespace(rows=[(f"v{i}", float(i)) for i in range(n_rows)], from_cache=False,
                                   executed_sql=sql, columns=["d", "m"])

    eng = CubeEngine(FakeProcess(), lambda: Gw())
    eng.register("tenant_unit", 1, doc(name))

    def compile_(ir, user, ctx, *, slice_filters=True, today=None):
        seen.append(ir)
        return CompiledQuery("SELECT 1", [], "postgres", [ir.view], (W[name].dim, W[name].measure))

    eng.compile = compile_
    return eng, seen


def run_rows(name: str, ir: IRv1, n_rows: int):
    eng, seen = engine_with_rows(name, n_rows)
    user = UserContext(tenant_id="tenant_unit", user_id="u1", roles=[W[name].role], attributes={})
    ctx = GatewayContext(tenant_id="tenant_unit", user_id="u1", turn_id="t1", model_version=1, policy_hash="p",
                         data_freshness=None, warehouse_policy=WarehousePolicy())
    return RUN(eng.run(ir, user, ctx, today=date(2026, 3, 15))), seen


@pytest.mark.parametrize("asked,limit_sent,returned,kept,truncated", [
    (None, CAP, CAP, CAP - 1, True),          # no IR limit: ask the gateway cap, keep cap-1, one more row = cut
    (None, CAP, CAP - 1, CAP - 1, False),
    (5, 6, 6, 5, True),                       # IR limit n: ask n + 1
    (5, 6, 5, 5, False),
    (CAP + 50, CAP, CAP, CAP - 1, True),      # an IR limit over the cap is held to the cap
])
def test_b2_the_engine_asks_one_row_more_and_marks_a_cut_result_truncated(name, asked, limit_sent, returned, kept,
                                                                        truncated):
    res, seen = run_rows(name, ir(name, dimensions=[W[name].dim], limit=asked), returned)
    assert [s.limit for s in seen] == [limit_sent]
    assert len(res.rows) == kept and res.truncated is truncated and res.status == "ok"


def test_b2_a_truncated_run_gets_the_grand_total_and_a_disclosure_note(name):
    from phase_b.flow.disclosures import NOTE
    from tests.fixtures import world4d_shape as w4
    from tests.test_step4d_b10_shape import make_shaper
    d, m = w4.dim_of(name), w4.measure(name)
    rows = [{d: f"c{i}", m: float(10 - i)} for i in range(3)]
    shaper, source, _, _ = make_shaper(name, rows=rows, grand_total={m: 99.0})
    query = w4.make_ir(name, dimensions=[d])
    out = shaper.shape(w4.run_for(query, rows, truncated=True), w4.resolved_of(query))
    assert out.run.rows_meta.truncated is True and out.run.rows_meta.grand_total == {m: 99.0}
    assert out.run.derived_labels.get(f"{NOTE}rows_truncated") == "3"


def test_b2_an_untruncated_run_has_no_note(name):
    from phase_b.flow.disclosures import NOTE
    from tests.fixtures import world4d_shape as w4
    from tests.test_step4d_b10_shape import make_shaper
    d, m = w4.dim_of(name), w4.measure(name)
    rows = [{d: "c0", m: 1.0}]
    shaper, _, _, _ = make_shaper(name, rows=rows)
    query = w4.make_ir(name, dimensions=[d])
    out = shaper.shape(w4.run_for(query, rows), w4.resolved_of(query))
    assert f"{NOTE}rows_truncated" not in out.run.derived_labels


# ================================================================ B3: rank / derived order_by
from phase_b.contracts.ir import Rank                                # noqa: E402
from phase_b.engine.cube import translate                           # noqa: E402


@pytest.mark.parametrize("make,code", [
    (lambda w: dict(rank=Rank(by=w.measure, n=3, partition_by=[w.dim]), dimensions=[w.dim]),
     "deferred_feature:rank_partition"),
    (lambda w: dict(rank=Rank(by="diff", n=3), dimensions=[w.dim]), "deferred_feature:rank_by_derived"),
    (lambda w: dict(rank=Rank(by=w.measure_2, n=3), dimensions=[w.dim]), "deferred_feature:rank_by_not_selected"),
    (lambda w: dict(rank=Rank(by=w.measure, n=3), time_grain="month"), "deferred_feature:rank_with_time_grain"),
    (lambda w: dict(order_by=[("pct_diff", "desc")], dimensions=[w.dim]), "deferred_feature:order_by_derived"),
])
def test_b3_a_rank_or_order_the_engine_cannot_apply_is_refused_loudly(name, make, code):
    res = run(name, ir(name, **make(W[name])))
    assert (res.status, res.error_code) == ("not_covered", code)


def test_b3_cross_view_sides_keep_their_rank_and_derived_order(name):
    w = W[name]
    side = ir(name, dimensions=[w.dim], rank=Rank(by="diff", n=3), order_by=[("pct_diff", "desc")])
    assert deferred.deferred_code(side, doc(name)) is None


@pytest.mark.parametrize("direction", ["desc", "asc"])
def test_b3_top_n_by_one_measure_orders_by_it_in_the_query(name, direction):
    w = W[name]
    q = translate.ir_to_cube_query(ir(name, dimensions=[w.dim], rank=Rank(by=w.measure, n=5, direction=direction),
                                      order_by=[(w.dim, "asc")]), doc(name))
    ds, nm = w.measure.split(".", 1)
    assert q["order"][0] == [f"{w.view}.{translate.member_name(ds, nm)}", direction]
    assert len(q["order"]) == 2                       # the IR's own order follows as the tie-break


def _rank_shape(name, rows, rank, *, truncated=False):
    from tests.fixtures import world4d_shape as w4
    from tests.test_step4d_b10_shape import make_shaper
    d = w4.dim_of(name)
    shaper, _, _, _ = make_shaper(name, rows=rows, grand_total={w4.measure(name): 1.0})
    query = w4.make_ir(name, dimensions=[d], rank=rank)
    return shaper.shape(w4.run_for(query, rows, truncated=truncated), w4.resolved_of(query))


def _rows(name, values):
    from tests.fixtures import world4d_shape as w4
    return [{w4.dim_of(name): f"c{i}", w4.measure(name): v} for i, v in enumerate(values)]


@pytest.mark.parametrize("mode,values,kept,ties", [
    ("row_number", [5, 9, 7, 9, 1, 3], [9, 9, 7], False),
    ("rank", [5, 9, 7, 7, 1, 3], [9, 7, 7], False),
    ("rank", [5, 9, 7, 9, 7, 3], [9, 9, 7, 7], True),            # a tie at the N-th place extends beyond N (L10)
    ("dense_rank", [5, 9, 7, 9, 7, 3], [9, 9, 7, 7, 5], True),   # N distinct values
])
def test_b3_b10_cuts_top_n_with_the_rank_mode(name, mode, values, kept, ties):
    from tests.fixtures import world4d_shape as w4
    out = _rank_shape(name, _rows(name, values), Rank(by=w4.measure(name), n=3, rank_mode=mode))
    assert [r[w4.measure(name)] for r in out.rows] == kept
    assert out.run.rows_meta.ties_extend_beyond_n is ties and out.run.shape == "ranking"


def test_b3_ascending_top_n_and_null_values_last(name):
    from tests.fixtures import world4d_shape as w4
    out = _rank_shape(name, _rows(name, [5, None, 2, 8]), Rank(by=w4.measure(name), n=2, direction="asc",
                                                               rank_mode="row_number"))
    assert [r[w4.measure(name)] for r in out.rows] == [2, 5]


def test_b3_a_top_n_inside_rows_cut_by_the_engine_is_complete_and_not_disclosed(name):
    """The engine orders by the rank measure, so a result cut at the row cap still holds the true top N."""
    from phase_b.flow.disclosures import NOTE
    from tests.fixtures import world4d_shape as w4
    out = _rank_shape(name, _rows(name, [9, 8, 7, 6]), Rank(by=w4.measure(name), n=2), truncated=True)
    assert len(out.rows) == 2 and out.run.rows_meta.truncated is False
    assert f"{NOTE}rows_truncated" not in out.run.derived_labels


def test_b3_a_top_n_larger_than_the_rows_the_engine_could_return_stays_disclosed(name):
    from phase_b.flow.disclosures import NOTE
    from tests.fixtures import world4d_shape as w4
    out = _rank_shape(name, _rows(name, [9, 8, 7]), Rank(by=w4.measure(name), n=5), truncated=True)
    assert len(out.rows) == 3 and out.run.rows_meta.truncated is True
    assert out.run.derived_labels.get(f"{NOTE}rows_truncated") == "3"


# ================================================================ B5: time filters that would lose values
from phase_b.contracts.ir import Filter                              # noqa: E402


# Evidence (Cube SQL on F-alpha, 21 Dec 2026): a time filter turns into ONE date range of its FIRST value: `in` with
# two dates kept only the first (engine 114 vs reference 234 on F-alpha); `gt` with two values dropped the second. A
# single-value gt / gte is correct (`> day 23:59:59.999`, `>= day 00:00`, equal to the reference): not refused.
@pytest.mark.parametrize("op,values,code", [
    ("in", [date(2026, 1, 5), date(2026, 1, 9)], "deferred_feature:time_filter_multi_value"),
    ("eq", [date(2026, 1, 5), date(2026, 1, 9)], "deferred_feature:time_filter_multi_value"),
    ("gt", [date(2026, 1, 5), date(2026, 3, 1)], "deferred_feature:time_filter_multi_value"),
    ("gte", [date(2026, 1, 5), date(2026, 3, 1)], "deferred_feature:time_filter_multi_value"),
    ("lt", [date(2026, 1, 5), date(2026, 3, 1)], "deferred_feature:time_filter_multi_value"),
])
def test_b5_a_time_filter_that_would_lose_values_is_refused_loudly(name, op, values, code):
    f = Filter(member=W[name].time, op=op, values=values)
    res = run(name, ir(name, filters=[f]))
    assert (res.status, res.error_code) == ("not_covered", code)
    assert deferred.deferred_code(ir(name, filters=[f]), doc(name)) == code      # cross-view sides too


@pytest.mark.parametrize("op,values", [("in", [date(2026, 1, 5)]), ("eq", [date(2026, 1, 5)]),
                                       ("gt", [date(2026, 1, 5)]), ("gte", [date(2026, 1, 5)]),
                                       ("lt", [date(2026, 1, 5)]), ("lte", [date(2026, 1, 5)]),
                                       ("between", [date(2026, 1, 5), date(2026, 1, 9)])])
def test_b5_time_filters_that_keep_their_values_are_not_refused(name, op, values):
    f = Filter(member=W[name].time, op=op, values=values)
    assert deferred.deferred_code(ir(name, filters=[f]), doc(name)) is None


def test_b5_a_multi_value_filter_on_a_plain_dimension_is_not_refused(name):
    f = Filter(member=W[name].dim, op="in", values=["x1", "x2"])
    assert deferred.deferred_code(ir(name, filters=[f]), doc(name)) is None


# ================================================================ B4: one time resolver (B6), used by translate
from datetime import datetime, timedelta, timezone as _tz                # noqa: E402

from phase_b.flow import b1_load, b6_resolve                             # noqa: E402


def b6_ctx(d: dict, user_tz: str | None = None):
    user = UserContext(tenant_id="tenant_unit", user_id="u1", roles=["r"], attributes={}, timezone=user_tz)
    return b1_load.LoadedContext(user=user, tenant_id="tenant_unit", model_version=1, manifest=d,
                                 settings=b1_load._explicit_settings(d), allowed_views=set(), session_turns=[])


def _tr(**kw):
    return TimeRange(kind="relative", **kw)


B4_CASES = [
    (date(2026, 3, 30), _tr(unit="month", n=1, anchor="rolling")),       # month-end rolling: the old rule differed
    (date(2026, 3, 31), _tr(unit="month", n=1, anchor="rolling")),
    (date(2024, 2, 29), _tr(unit="year", n=1, anchor="rolling")),        # leap day
    (date(2026, 5, 31), _tr(unit="month", n=3, anchor="rolling", offset=1)),
    (date(2026, 3, 15), _tr(unit="quarter", n=1, anchor="completed")),
    (date(2026, 3, 15), _tr(unit="quarter", n=1, anchor="completed", calendar="fiscal")),
    (date(2026, 3, 15), _tr(unit="year", n=1, anchor="to_date", calendar="fiscal")),
    (date(2026, 3, 15), _tr(unit="month", n=2, anchor="to_date", offset=1)),
    (date(2026, 3, 18), _tr(unit="week", n=2, anchor="completed")),
    (date(2026, 3, 18), _tr(unit="day", n=7, anchor="rolling")),
]


@pytest.mark.parametrize("today,tr", B4_CASES)
def test_b4_translate_uses_exactly_the_range_b6_resolved(name, today, tr):
    d = doc(name)
    query = ir(name, time=tr)
    now = datetime(today.year, today.month, today.day, 12, tzinfo=_tz.utc)
    r = b6_resolve.resolve_ir(query, b6_ctx(d), now=now)
    q = translate.ir_to_cube_query(r.ir, d, today=r.today)
    assert q["timeDimensions"][0]["dateRange"] == [r.time.start.isoformat(),
                                                   (r.time.end - timedelta(days=1)).isoformat()]


def _timestamp_doc(name: str) -> dict:
    """The fixture with its time column typed as a timestamp (zone conversion applies) and a view time zone."""
    d = doc(name)
    ds, col = W[name].time.split(".")
    h.field(d, ds, col)["datatype"] = "Timestamp"
    next(v for v in h.views(d) if v["name"] == W[name].view).setdefault("ext", {})["timezone"] = "Asia/Tokyo"
    return d


def test_b4_the_query_time_zone_follows_b6_view_before_user(name):
    d = _timestamp_doc(name)
    q = translate.ir_to_cube_query(ir(name), d, today=date(2026, 3, 15), timezone="America/New_York")
    assert q.get("timezone") == "Asia/Tokyo"
    assert b6_resolve.effective_timezone("Asia/Tokyo", "America/New_York", "UTC") == "Asia/Tokyo"


def test_b4_without_a_given_today_translate_takes_it_in_b6_time_zone_order(name, monkeypatch):
    """Near midnight the zone decides the day: 23:30 UTC on 31 Mar is already 1 Apr in the view zone (Tokyo)."""
    d = _timestamp_doc(name)
    fixed = datetime(2026, 3, 31, 23, 30, tzinfo=_tz.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz is None else fixed.astimezone(tz)

    monkeypatch.setattr(translate, "datetime", Clock)
    q = translate.ir_to_cube_query(ir(name, time=_tr(unit="day", n=1, anchor="to_date")), d,
                                   timezone="America/New_York")
    assert q["timeDimensions"][0]["dateRange"] == ["2026-04-01", "2026-04-01"]


def test_b4_b6_refusals_keep_their_code_in_translate(name):
    d = doc(name)
    h.tenant(d)["calendar"]["type"] = "4-4-5"
    with pytest.raises(translate.UnsupportedIR) as e:
        translate.ir_to_cube_query(ir(name, time=_tr(unit="month", n=1, anchor="completed")), d,
                                   today=date(2026, 3, 15))
    assert e.value.code == "deferred_feature:retail_calendar"


# ================================================================ final-review fixes (opus, 21 Dec 2026)
def test_r1_b10_never_cuts_a_cross_view_rank(name):
    """Cross-view runs reach B10 with the side IR's rank (turn._cross): a partitioned rank, a rank by a derived op and a
    rank by a measure that is no row column (case 2 stitched columns) are left to crossview: no cut, no error."""
    from tests.fixtures import world4d_shape as w4
    m, d = w4.measure(name), w4.dim_of(name)
    rows = _rows(name, [5, 9, 7, 9, 1])
    for rank in (Rank(by=m, n=2, partition_by=[d]), Rank(by="pct_diff", n=2)):
        out = _rank_shape(name, rows, rank)
        assert out.run.status == "ok" and len(out.rows) == 5, rank
    stitched = [{d: f"c{i}", f"a:{m}": float(i), f"b:{m}": float(i)} for i in range(5)]
    out = _rank_shape(name, stitched, Rank(by=m, n=2))
    assert out.run.status == "ok" and len(out.rows) == 5


def test_r4_nulls_at_the_cut_never_clear_truncated(name):
    """Postgres sorts NULL first in DESC: a cut result may hold fewer than N real values; it stays disclosed."""
    from tests.fixtures import world4d_shape as w4
    out = _rank_shape(name, _rows(name, [None, None, 9]), Rank(by=w4.measure(name), n=2, rank_mode="row_number"),
                      truncated=True)
    assert out.run.rows_meta.truncated is True


def test_r8_dense_rank_does_not_count_null_as_a_value(name):
    from tests.fixtures import world4d_shape as w4
    out = _rank_shape(name, _rows(name, [9, None, 7, None, 5]), Rank(by=w4.measure(name), n=2, rank_mode="dense_rank"))
    assert [r[w4.measure(name)] for r in out.rows] == [9, 7]


def test_r5_a_ranked_run_asks_the_row_cap_not_the_ir_limit(name):
    """B10 cuts N with the rank mode: the engine must not cut first at an IR limit (ties past it would be lost and the
    run marked truncated)."""
    w = W[name]
    res, seen = run_rows(name, ir(name, dimensions=[w.dim], rank=Rank(by=w.measure, n=5), limit=5), 30)
    assert [s.limit for s in seen] == [CAP] and res.truncated is False and len(res.rows) == 30


def test_r2_compile_puts_the_rank_order_first_for_every_path(name, monkeypatch):
    """The semi-additive path builds its outer ORDER BY from ir.order_by only: the rank order must be in it."""
    from phase_b.engine.cube import engine as engine_mod
    w = W[name]
    seen = []
    monkeypatch.setattr(engine_mod.semi_additive, "prepare", lambda ir, *a, **k: seen.append(ir) or (_ for _ in ()).throw(
        AssertionError("stop")))
    eng = engine_for(name)
    q = ir(name, dimensions=[w.dim], rank=Rank(by=w.measure, n=5, direction="asc"), order_by=[(w.dim, "desc")])
    user = UserContext(tenant_id="tenant_unit", user_id="u1", roles=[w.role], attributes={})
    ctx = GatewayContext(tenant_id="tenant_unit", user_id="u1", turn_id="t1", model_version=1, policy_hash="p",
                         data_freshness=None, warehouse_policy=WarehousePolicy())
    with pytest.raises(AssertionError):
        eng.compile(q, user, ctx, today=date(2026, 3, 15))
    assert seen[0].order_by == [(w.measure, "asc"), (w.dim, "desc")]


def test_r6_the_cross_view_probe_honours_truncated():
    """A side limit at or over the row cap: the probe is capped, so `len > limit` alone can never see the cut."""
    from phase_b.engine import crossview
    from phase_b.engine.base import EngineResult
    from tests.test_step3c_crossview import EK_B, EK_C, SHARED, combine, ir_b, ir_c
    d = doc("beta")

    class Eng:
        dialect = "postgres"

        def _manifest(self, ctx, user):
            return d

        async def run(self, ir, user, ctx, **kw):
            n = min(ir.limit, CAP - 1)
            return EngineResult([("k", 1.0)] * n, [EK_B, "m"], "ok", truncated=True)

    sides = [ir_b(dims=[EK_B], limit=CAP - 1), ir_c(dims=[EK_C], limit=CAP - 1)]
    user = UserContext(tenant_id="tenant_unit", user_id="u1", roles=["role_b2"], attributes={})
    ctx = GatewayContext(tenant_id="tenant_unit", user_id="u1", turn_id="t1", model_version=1, policy_hash="p",
                         data_freshness=None, warehouse_policy=WarehousePolicy())
    res = RUN(crossview.run_crossview(Eng(), sides, combine(shared=SHARED), user, ctx))
    assert (res.status, res.error_code) == ("not_covered", "cross_fact_truncated_v1_1")


def test_r7_a_multi_value_time_default_filter_is_refused_too(name):
    d = doc(name)
    v = next(x for x in h.views(d) if x["name"] == W[name].view)
    v.setdefault("ext", {}).setdefault("default_filters", []).append(
        {"filter": {"member": W[name].time, "op": "in", "values": ["2026-01-05", "2026-01-09"]}, "overridable": False})
    assert deferred.deferred_code(ir(name), d) == "deferred_feature:time_filter_multi_value"
