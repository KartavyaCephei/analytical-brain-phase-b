"""Step 4b, B6 resolve: dates, compare periods, time zone, defaults, filter values.
Date vectors are the owner-approved table (plan 4b section 3); no wall clock, no LLM."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from phase_b.contracts.ir import Compare, Filter, IRv1, TimeRange
from phase_b.flow import b6_resolve as b6
from phase_b.flow.b1_load import load
from phase_b.index.s2 import StubLiveLookup
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.world4b_dates import calendar

D = date.fromisoformat
RAW_CAL = {"type": "gregorian", "fiscal_year_start_month": 1, "fiscal_year_label": "end_year",
           "week_start": "mon", "timezone": "UTC"}


def _rng(a: str, b: str):
    return D(a), D(b)


def _rel(unit, n, anchor, offset=0, cal="gregorian"):
    return TimeRange(kind="relative", unit=unit, n=n, anchor=anchor, offset=offset, calendar=cal)


# ---------- fiscal years, halves ----------
def test_fy2024_end_year_start1_alpha():
    assert b6.fiscal_range(2024, calendar("alpha")) == _rng("2024-01-01", "2025-01-01")


def test_fy2024_end_year_start4_variant():
    cal = calendar("beta", fiscal_year_label="end_year")
    assert b6.fiscal_range(2024, cal) == _rng("2023-04-01", "2024-04-01")


def test_fy2024_start_year_start4_beta():
    assert b6.fiscal_range(2024, calendar("beta")) == _rng("2024-04-01", "2025-04-01")


def test_h1_fy2024_beta():
    assert b6.fiscal_range(2024, calendar("beta"), "half", 1) == _rng("2024-04-01", "2024-10-01")


def test_h2_fy2024_beta():
    assert b6.fiscal_range(2024, calendar("beta"), "half", 2) == _rng("2024-10-01", "2025-04-01")


# ---------- relative ranges ----------
def test_completed_quarter_beta():
    cal = calendar("beta")
    tr = _rel("quarter", 1, "completed", cal="fiscal")
    assert b6.resolve_time(tr, cal, D("2025-02-10")) == _rng("2024-10-01", "2025-01-01")


def test_completed_quarter_offset1_beta():
    cal = calendar("beta")
    tr = _rel("quarter", 1, "completed", 1, cal="fiscal")
    assert b6.resolve_time(tr, cal, D("2025-02-10")) == _rng("2024-07-01", "2024-10-01")


def test_completed_week_sunday_start_beta():
    cal = calendar("beta")
    assert b6.resolve_time(_rel("week", 1, "completed"), cal, D("2025-01-08")) == \
        _rng("2024-12-29", "2025-01-05")


def test_rolling_90_days_alpha():
    cal = calendar("alpha")
    assert b6.resolve_time(_rel("day", 90, "rolling"), cal, D("2025-03-31")) == \
        _rng("2025-01-01", "2025-04-01")


def test_to_date_month_alpha():
    cal = calendar("alpha")
    assert b6.resolve_time(_rel("month", 1, "to_date"), cal, D("2025-03-15")) == \
        _rng("2025-03-01", "2025-03-16")


def test_absolute_and_all_time():
    cal = calendar("alpha")
    a = TimeRange(kind="absolute", start=D("2024-02-01"), end=D("2024-03-01"))
    assert b6.resolve_time(a, cal, D("2025-01-01")) == _rng("2024-02-01", "2024-03-01")
    assert b6.resolve_time(TimeRange(kind="all_time"), cal, D("2025-01-01")) is None


def test_gregorian_tenant_fiscal_range_is_gregorian_no_clarify():
    cal = calendar("alpha")
    tr = _rel("year", 1, "completed", cal="fiscal")
    assert b6.resolve_time(tr, cal, D("2025-03-15")) == _rng("2024-01-01", "2025-01-01")


def test_retail_calendar_deferred():
    cal = calendar("beta", type="4-4-5")
    with pytest.raises(b6.DeferredFeature) as ei:
        b6.resolve_time(_rel("quarter", 1, "completed", cal="fiscal"), cal, D("2025-02-10"))
    assert ei.value.reason == "deferred_feature:retail_calendar"


@pytest.mark.parametrize("unit,n,anchor,offset", [
    ("day", 0, "rolling", 0), ("day", -3, "completed", 0), ("month", 0, "to_date", 0),
    ("month", 1, "completed", -1), ("day", 1, "rolling", -1), ("week", 1, "to_date", -2),
])
def test_invalid_n_or_offset_is_refused(unit, n, anchor, offset):
    with pytest.raises(b6.ResolveError) as ei:
        b6.resolve_time(_rel(unit, n, anchor, offset), calendar("alpha"), D("2025-03-15"))
    assert ei.value.reason == "invalid_time_range"


@pytest.mark.parametrize("unit,anchor", [("day", "rolling"), ("year", "completed"),
                                         ("day", "completed"), ("month", "to_date")])
def test_date_overflow_is_a_resolve_error(unit, anchor):
    with pytest.raises(b6.ResolveError) as ei:
        b6.resolve_time(_rel(unit, 10**9, anchor), calendar("alpha"), D("2025-03-15"))
    assert ei.value.reason == "invalid_time_range"


@pytest.mark.parametrize("kind", ["previous_period", "same_period_last_year"])
@pytest.mark.parametrize("mode", ["same_elapsed_days", "full_prior_period"])
def test_compare_shift_overflow_is_a_resolve_error(kind, mode):
    with pytest.raises(b6.ResolveError) as ei:
        b6.resolve_compare(Compare(kind=kind, compare_mode=mode),
                           _rel("year", 2024, "completed"), calendar("alpha"), D("2025-03-15"))
    assert ei.value.reason == "invalid_time_range"


def test_same_period_last_year_in_year_one_is_a_resolve_error():
    tr = TimeRange(kind="absolute", start=D("0001-03-01"), end=D("0001-04-01"))
    with pytest.raises(b6.ResolveError) as ei:
        b6.resolve_compare(Compare(kind="same_period_last_year"), tr, calendar("alpha"),
                           D("2025-03-15"))
    assert ei.value.reason == "invalid_time_range"


def test_previous_period_huge_absolute_range_is_a_resolve_error():
    tr = TimeRange(kind="absolute", start=D("0001-01-01"), end=D("9999-12-31"))
    with pytest.raises(b6.ResolveError) as ei:
        b6.resolve_compare(Compare(kind="previous_period"), tr, calendar("alpha"),
                           D("2025-03-15"))
    assert ei.value.reason == "invalid_time_range"


def test_arbitrary_periods_overflow_is_a_resolve_error():
    c = Compare(kind="arbitrary_periods", period_a=_rel("year", 10**9, "completed"),
                period_b=_rel("month", 1, "completed"))
    with pytest.raises(b6.ResolveError) as ei:
        b6.resolve_compare(c, None, calendar("alpha"), D("2025-03-15"))
    assert ei.value.reason == "invalid_time_range"


def test_fiscal_range_out_of_calendar_is_a_resolve_error():
    with pytest.raises(b6.ResolveError) as ei:
        b6.fiscal_range(10000, calendar("alpha"))
    assert ei.value.reason == "invalid_time_range"


def test_invalid_range_also_refused_through_compare():
    with pytest.raises(b6.ResolveError):
        b6.resolve_compare(Compare(kind="previous_period"), _rel("day", 0, "rolling"),
                           calendar("alpha"), D("2025-03-15"))


@pytest.mark.parametrize("unit,today", [("month", "2025-05-30"), ("month", "2025-03-31"),
                                        ("quarter", "2025-05-31"), ("year", "2024-02-29"),
                                        ("day", "2025-03-15"), ("week", "2025-03-15")])
def test_rolling_consecutive_offsets_tile(unit, today):
    cal = calendar("alpha")
    rs = [b6.resolve_time(_rel(unit, 1, "rolling", k), cal, D(today)) for k in (0, 1, 2)]
    assert all(a < b for a, b in rs)
    assert rs[1][1] == rs[0][0] and rs[2][1] == rs[1][0]       # contiguous, disjoint


def test_rolling_month_offsets_known_values():
    cal = calendar("alpha")
    t = D("2025-05-30")
    assert b6.resolve_time(_rel("month", 1, "rolling", 1), cal, t) == _rng("2025-03-31", "2025-04-30")
    assert b6.resolve_time(_rel("month", 1, "rolling", 2), cal, t) == _rng("2025-02-28", "2025-03-31")


# ---------- compare ----------
def _cmp(kind, mode, today, name="alpha"):
    cal = calendar(name)
    c = Compare(kind=kind, compare_mode=mode)
    r = b6.resolve_compare(c, _rel("month", 1, "to_date"), cal, D(today))
    return r.previous


@pytest.mark.parametrize("today,expected", [
    ("2025-03-15", ("2025-02-01", "2025-02-16")),
    ("2025-03-31", ("2025-02-01", "2025-03-01")),       # month-end clamp
    ("2024-03-30", ("2024-02-01", "2024-03-01")),       # leap year clamp
])
def test_previous_period_same_elapsed_days(today, expected):
    assert _cmp("previous_period", "same_elapsed_days", today) == _rng(*expected)


def test_same_period_last_year_leap_day():
    assert _cmp("same_period_last_year", "same_elapsed_days", "2024-02-29") == \
        _rng("2023-02-01", "2023-03-01")


def test_previous_period_full_prior_period():
    assert _cmp("previous_period", "full_prior_period", "2025-03-15") == \
        _rng("2025-02-01", "2025-03-01")


def _dates(start, end):
    return TimeRange(kind="absolute", start=D(start), end=D(end))


@pytest.mark.parametrize("kind,time,today,expected", [
    # February (28 days) against all of January, asked in words or as dates
    ("previous_period", _rel("month", 1, "completed"), "2025-03-15", ("2025-01-01", "2025-02-01")),
    ("previous_period", _dates("2025-02-01", "2025-03-01"), "2025-03-15", ("2025-01-01", "2025-02-01")),
    ("previous_period", _dates("2025-04-01", "2025-07-01"), "2025-07-01", ("2025-01-01", "2025-04-01")),
    ("same_period_last_year", _rel("month", 1, "completed"), "2025-03-15", ("2024-02-01", "2024-03-01")),
    ("same_period_last_year", _dates("2025-02-01", "2025-03-01"), "2025-03-15", ("2024-02-01", "2024-03-01")),
    # dates inside a month: the same number of days before
    ("previous_period", _dates("2025-02-03", "2025-02-13"), "2025-03-15", ("2025-01-24", "2025-02-03")),
    # the last day of February is not over: still the same number of days
    ("previous_period", _rel("month", 1, "to_date"), "2025-02-28", ("2025-01-01", "2025-01-29")),
])
def test_a_finished_period_is_compared_in_full_and_an_open_one_by_days(kind, time, today, expected):
    assert b6.resolve_compare(Compare(kind=kind), time, calendar("alpha"), D(today)).previous == _rng(*expected)


def test_compare_current_range_is_returned_and_arbitrary_periods():
    cal = calendar("alpha")
    r = b6.resolve_compare(Compare(kind="previous_period"), _rel("month", 1, "to_date"), cal,
                           D("2025-03-15"))
    assert r.current == _rng("2025-03-01", "2025-03-16")
    a = TimeRange(kind="absolute", start=D("2024-01-01"), end=D("2024-02-01"))
    b = TimeRange(kind="absolute", start=D("2023-01-01"), end=D("2023-02-01"))
    r = b6.resolve_compare(Compare(kind="arbitrary_periods", period_a=a, period_b=b), None, cal,
                           D("2025-03-15"))
    assert (r.current, r.previous) == (_rng("2024-01-01", "2024-02-01"),
                                       _rng("2023-01-01", "2023-02-01"))


# ---------- time zone ----------
INSTANT = datetime(2024, 12, 31, 22, 30, tzinfo=timezone.utc)


def _month_to_date_at_instant(name):
    cal = calendar(name)
    today = b6.local_today(INSTANT, cal.timezone)
    return b6.resolve_time(_rel("month", 1, "to_date"), cal, today)


def test_instant_in_beta_zone_is_next_day():
    assert _month_to_date_at_instant("beta") == _rng("2025-01-01", "2025-01-02")


def test_instant_in_alpha_zone_is_same_day():
    assert _month_to_date_at_instant("alpha") == _rng("2024-12-01", "2025-01-01")


def test_local_today_needs_an_aware_instant():
    with pytest.raises(ValueError):
        b6.local_today(datetime(2024, 12, 31, 22, 30), "UTC")


def test_view_tz_beats_user_beats_tenant():
    assert b6.effective_timezone("Asia/Tokyo", "Europe/Paris", "UTC") == "Asia/Tokyo"
    assert b6.effective_timezone(None, "Europe/Paris", "UTC") == "Europe/Paris"
    assert b6.effective_timezone(None, None, "Etc/GMT-3") == "Etc/GMT-3"


@pytest.mark.parametrize("drop", list(RAW_CAL))
def test_missing_calendar_setting_fails_closed(drop):
    raw = {k: v for k, v in RAW_CAL.items() if k != drop}
    with pytest.raises(b6.ResolveError) as ei:
        b6.calendar_of({"calendar": raw})
    assert ei.value.reason == "missing_tenant_setting"
    with pytest.raises(b6.ResolveError):
        b6.calendar_of({})


def test_complete_calendar_setting_is_read():
    from tests.fixtures.world4b_dates import calendar_raw
    cal = b6.calendar_of({"calendar": calendar_raw("beta")})
    assert cal.type == "fiscal_month" and cal.fiscal_year_start_month == 4


# ---------- worlds (published + indexed) ----------
_W: dict = {}


def _world(fx, pb_db, kind="plain"):
    key = (fx.name, kind)
    if key not in _W:
        doc = w4.doc_of(fx)
        if kind == "view_tz":
            h.views(doc)[0]["ext"]["timezone"] = "Asia/Tokyo"
        if kind == "alpha_default":
            h.views(doc)[0]["ext"]["default_time_range"] = {
                "kind": "relative", "unit": "month", "n": 1, "anchor": "to_date"}
        if kind == "blocked":
            w4.m_role_blk(doc, fx)
        if kind == "locked":
            v = h.views(doc)[0]
            member = w4.text_dim_id(fx)
            v["ext"]["default_filters"] = [
                {"filter": {"member": member, "op": "is_not_null"}, "overridable": False}]
        _W[key] = w4.publish_doc(fx, pb_db, doc, index=True)
    return _W[key]


def _ctx(app_conn, fx, world, tz=None, role=None):
    u = w4.user(world.tenant, role or w4.ALL_ROWS_ROLE[fx.name])
    if tz:
        u = u.model_copy(update={"timezone": tz})
    return load(app_conn, u)


def _ir(fx, **kw):
    return IRv1(view=fx.meta["view"], measures=[w4.measure_id(fx)], **kw)


NOW = datetime(2025, 1, 1, 0, 30, tzinfo=timezone.utc)      # 2025-01-01 UTC, 2025-01-01 03:30 +3


def test_resolve_ir_time_zone_levels(app_conn, fx, pb_db):
    tenant_tz = "Etc/GMT-3" if fx.name == "beta" else "UTC"
    ir = _ir(fx, time=_rel("day", 1, "to_date"))
    plain = b6.resolve_ir(ir, _ctx(app_conn, fx, _world(fx, pb_db)), now=NOW)
    assert plain.tz == tenant_tz
    user_lvl = b6.resolve_ir(ir, _ctx(app_conn, fx, _world(fx, pb_db), "Pacific/Auckland"),
                             now=NOW)
    assert user_lvl.tz == "Pacific/Auckland" and user_lvl.today == D("2025-01-01")
    vw = _world(fx, pb_db, "view_tz")
    view_lvl = b6.resolve_ir(ir, _ctx(app_conn, fx, vw, "Pacific/Auckland"), now=NOW)
    assert view_lvl.tz == "Asia/Tokyo" and view_lvl.today == D("2025-01-01")


def test_default_time_range_applied_and_recorded(app_conn, fx, pb_db):
    kind = "plain" if fx.name == "beta" else "alpha_default"
    ctx = _ctx(app_conn, fx, _world(fx, pb_db, kind))
    r = b6.resolve_ir(_ir(fx), ctx, now=datetime(2025, 2, 10, 12, tzinfo=timezone.utc))
    assert "default_time_range" in r.applied
    assert r.time.source == "default_time_range"
    if fx.name == "beta":                               # view_b: last completed fiscal quarter
        assert r.time.start == D("2024-10-01") and r.time.end == D("2025-01-01")
    else:
        assert r.time.start == D("2025-02-01") and r.time.end == D("2025-02-11")
    assert r.ir.time is not None


def test_explicit_time_is_not_defaulted(app_conn, fx, pb_db):
    ctx = _ctx(app_conn, fx, _world(fx, pb_db))
    t = TimeRange(kind="absolute", start=D("2024-01-01"), end=D("2024-02-01"))
    r = b6.resolve_ir(_ir(fx, time=t), ctx, now=NOW)
    assert r.time.source == "ir" and "default_time_range" not in r.applied


def test_no_default_time_range_gives_all_time_recorded(app_conn, fx, pb_db):
    if fx.name == "beta":
        doc = w4.doc_of(fx)
        h.views(doc)[0]["ext"].pop("default_time_range")
        world = _W.setdefault((fx.name, "nodefault"), w4.publish_doc(fx, pb_db, doc, index=True))
    else:
        world = _world(fx, pb_db)
    r = b6.resolve_ir(_ir(fx), _ctx(app_conn, fx, world), now=NOW)
    assert r.time.start is None and r.time.end is None
    assert r.time.source == "all_time_default" and "all_time_default" in r.applied


def test_non_overridable_default_filter_kept_and_recorded(app_conn, fx, pb_db):
    member = w4.text_dim_id(fx)
    ctx = _ctx(app_conn, fx, _world(fx, pb_db, "locked"))
    r = b6.resolve_ir(_ir(fx), ctx, now=NOW)            # a follow-up IR that dropped the filter
    assert any(f.member == member and f.op == "is_not_null" for f in r.ir.filters)
    assert f"default_filter:{member}" in r.applied
    again = b6.resolve_ir(r.ir, ctx, now=NOW)           # no duplicate when already present
    assert sum(f.member == member for f in again.ir.filters) == 1


def test_overridable_default_filter_not_forced(app_conn, fx, pb_db):
    ctx = _ctx(app_conn, fx, _world(fx, pb_db))
    r = b6.resolve_ir(_ir(fx), ctx, now=NOW)
    assert not [a for a in r.applied if a.startswith("default_filter:")]


# ---------- filter value resolution ----------
def _resolve(app_conn, fx, pb_db, flt):
    world = _world(fx, pb_db)
    ctx = _ctx(app_conn, fx, world)
    ir = _ir(fx, filters=[flt])
    return b6.resolve_values(ir, ctx, conn=app_conn, live=StubLiveLookup())


def test_value_exact_match_ok_and_canonical(app_conn, fx, pb_db):
    value = w4.distinct_values(fx)[0]
    f = Filter(member=w4.text_dim_id(fx), op="eq", values=[value.upper()])
    (res,) = _resolve(app_conn, fx, pb_db, f)
    assert res.status == "ok" and res.values == [value] and res.candidates == []


def test_value_no_match_is_kept(app_conn, fx, pb_db):
    f = Filter(member=w4.text_dim_id(fx), op="eq", values=["zzqq_not_a_value"])
    (res,) = _resolve(app_conn, fx, pb_db, f)
    assert res.status == "no_match" and res.values == ["zzqq_not_a_value"]


def test_value_ambiguous_lists_candidates(app_conn, fx, pb_db):
    stem = w4.distinct_values(fx)[0][:-1]
    f = Filter(member=w4.text_dim_id(fx), op="eq", values=[stem])
    (res,) = _resolve(app_conn, fx, pb_db, f)
    assert res.status == "ambiguous" and len(res.candidates) >= 2
    assert set(res.candidates) <= set(w4.distinct_values(fx))


def test_non_text_filters_are_skipped(app_conn, fx, pb_db):
    f = Filter(member=w4.text_dim_id(fx), op="is_not_null")
    assert _resolve(app_conn, fx, pb_db, f) == []


def test_refused_item_has_refusal_code_and_no_candidates(app_conn, fx, pb_db):
    world = _world(fx, pb_db, "blocked")
    ctx = _ctx(app_conn, fx, world, role=w4.ROLE_BLK)
    ir = _ir(fx, filters=[Filter(member=w4.text_dim_id(fx), op="eq", values=["x"])])
    (res,) = b6.resolve_values(ir, ctx, conn=app_conn, live=StubLiveLookup())
    assert res.status == "refused" and res.candidates == []
    assert res.items[0].candidates == [] and res.items[0].refusal_code == "dimension_not_allowed"
    assert res.refusal_codes == ["dimension_not_allowed"]


def test_compare_segment_filters_are_resolved_with_their_origin(app_conn, fx, pb_db):
    values = w4.distinct_values(fx)
    member = w4.text_dim_id(fx)
    cmp_ = Compare(kind="segments",
                   filter_left=[Filter(member=member, op="eq", values=[values[0].upper()])],
                   filter_right=[Filter(member=member, op="eq", values=["zzqq_not_a_value"])])
    ctx = _ctx(app_conn, fx, _world(fx, pb_db))
    res = b6.resolve_values(_ir(fx, compare=cmp_), ctx, conn=app_conn, live=StubLiveLookup())
    by = {r.source: r for r in res}
    assert set(by) == {"compare.filter_left", "compare.filter_right"}
    assert by["compare.filter_left"].status == "ok"
    assert by["compare.filter_left"].values == [values[0]]
    assert by["compare.filter_right"].status == "no_match"


def test_ir_filters_have_source_filters(app_conn, fx, pb_db):
    f = Filter(member=w4.text_dim_id(fx), op="eq", values=[w4.distinct_values(fx)[0]])
    (res,) = _resolve(app_conn, fx, pb_db, f)
    assert res.source == "filters"
