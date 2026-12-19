"""Step 4f, S4 session store: save, active-card lookback, follow-ups, display-only re-render from S5, clarify sweep.
Rows are never stored. Synthetic names only."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from phase_b.contracts.ir import Filter
from phase_b.contracts.response import TurnResponse
from phase_b.db import connect
from phase_b.flow import b1_load, s4_session
from phase_b.flow.steps import ListTraceSink
from phase_b.gateway import cache
from tests.fixtures import world4a as w4
from tests.fixtures.world4b_validate import W
from tests.fixtures.world4f import METRICS, card, ir, make_ctx, run

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
SECRET = "row_value_must_not_be_stored"


def _store(pb_db, trace=None):
    return s4_session.SessionStoreImpl(lambda: connect.connect_app(pb_db), trace=trace or ListTraceSink(),
                                       now=lambda: NOW)


def _save(store, ctx, turn_id, cards, runs, session="s1"):
    resp = TurnResponse(turn_id=turn_id, trace_id="tr", turn_summary=None, answers=cards, metrics=METRICS)
    store.save_turn(ctx, session_id=session, turn_id=turn_id, plan=None, runs_by_card=runs, response=resp)


def _reload(pb_db, ctx, user=None, session="s1"):
    conn = connect.connect_app(pb_db)
    try:
        return b1_load.load(conn, user or ctx.user, session_id=session)
    finally:
        conn.close()


def test_saved_turn_is_read_back_by_b1_and_holds_no_rows(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    store = _store(pb_db)
    r = run(fx, labels={"k": SECRET})
    _save(store, ctx, "t1", [card()], {"sq_1": [r]})
    ctx2 = _reload(pb_db, ctx)
    assert len(ctx2.session_turns) == 1
    dumped = json.dumps(ctx2.session_turns[0])
    assert "rows" not in ctx2.session_turns[0] and SECRET not in dumped


def test_another_users_session_is_not_readable(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    _save(_store(pb_db), ctx, "t1", [card()], {"sq_1": [run(fx)]})
    other = w4.user(ctx.tenant_id, W[fx.name].all_rows_role)
    other = other.model_copy(update={"user_id": "user_2"})
    assert _reload(pb_db, ctx, other).session_turns == []


def test_empty_turns_are_kept(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    _save(_store(pb_db), ctx, "t1", [card(status="empty")], {"sq_1": [run(fx, status="empty")]})
    assert len(_reload(pb_db, ctx).session_turns) == 1


def test_now_by_month_after_two_cards_is_a_clarify(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    store = _store(pb_db)
    _save(store, ctx, "t1", [card("sq_1"), card("sq_2")],
          {"sq_1": [run(fx)], "sq_2": [run(fx, "sq_2", "r2")]})
    w = store.follow_up_target(_reload(pb_db, ctx))
    assert w.kind == "clarify" and w.card_ids == ["sq_1", "sq_2"] and len(w.options) == 2


def test_one_active_card_is_the_target_and_turns_without_data_cards_are_skipped(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    store = _store(pb_db)
    _save(store, ctx, "t1", [card("sq_1")], {"sq_1": [run(fx)]})
    _save(store, ctx, "t2", [card("sq_1", route="explain")], {"sq_1": []})
    w = store.follow_up_target(_reload(pb_db, ctx))
    assert (w.kind, w.card_id) == ("single", "sq_1")
    assert store.follow_up_target(_reload(pb_db, ctx, session="other_session")).kind == "none"


def test_expired_session_gives_no_active_card(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    _save(_store(pb_db), ctx, "t1", [card()], {"sq_1": [run(fx)]})
    late = s4_session.SessionStoreImpl(lambda: connect.connect_app(pb_db), trace=ListTraceSink(),
                                       now=lambda: NOW + timedelta(minutes=31))
    assert late.follow_up_target(_reload(pb_db, ctx)).kind == "none"


def test_filter_can_be_removed_after_an_empty_turn(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    store = _store(pb_db)
    f = Filter(member=W[fx.name].dim, op="eq", values=["zone_x"])
    _save(store, ctx, "t1", [card(status="empty")], {"sq_1": [run(fx, status="empty", ir=ir(fx, filters=[f]))]})
    stored = store.last_ir(_reload(pb_db, ctx), "sq_1")
    assert stored.filters and stored.filters[0].member == W[fx.name].dim
    assert stored.model_copy(update={"filters": []}).filters == []


def _put_cache(pb_db, ctx, r, rows, expires_in):
    key = cache.cache_key(ctx.tenant_id, ctx.model_version, r.sql, r.params, ctx.user.policy_hash, "fresh1")
    conn = connect.connect_app(pb_db)
    try:
        cache.put(conn, ctx.tenant_id, key, rows, ["m"], ctx.model_version, "fresh1", NOW)
        conn.commit()
    finally:
        conn.close()


def test_table_only_is_rendered_from_the_cache_with_no_statement(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    trace = ListTraceSink()
    store = _store(pb_db, trace)
    r = run(fx, sql="SELECT m FROM t", params=[])
    _save(store, ctx, "t1", [card()], {"sq_1": [r]})
    _put_cache(pb_db, ctx, r, [(1.0,)], 5)
    out = store.rerender_from_cache(_reload(pb_db, ctx), "sq_1", turn_id="t9", data_freshness="fresh1")
    assert out is not None and out.rows == [(1.0,)] and out.columns == ["m"] and out.statements == 0
    assert not any(e[2] == "rerun" for e in trace.events)


def test_expired_or_missing_cache_means_run_again_and_the_trace_says_so(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    trace = ListTraceSink()
    store = _store(pb_db, trace)
    _save(store, ctx, "t1", [card()], {"sq_1": [run(fx, sql="SELECT m FROM t", params=[])]})
    assert store.rerender_from_cache(_reload(pb_db, ctx), "sq_1", turn_id="t9", data_freshness="fresh1") is None
    assert [e[1] for e in trace.events if e[2] == "rerun"] == ["t9"]      # the CURRENT turn, not "t1" or "none"


def test_clarify_sweep_removes_expired_and_used_rows_only(fx, pb_db, admin_conn):
    ctx = make_ctx(fx, pb_db)
    conn = connect.connect_app(pb_db)
    try:
        with connect.tenant_scope(conn, ctx.tenant_id):
            for sid, exp, payload in [("old", NOW - timedelta(minutes=1), {"x": 1}),
                                      ("used", NOW + timedelta(minutes=9), {"used": True}),
                                      ("live", NOW + timedelta(minutes=9), {"x": 1})]:
                conn.execute("INSERT INTO phase_b.clarify_state (tenant_id, clarify_state_id, user_id, payload, "
                             "expires_at) VALUES (%s,%s,%s,%s::jsonb,%s)",
                             (ctx.tenant_id, sid, "user_1", json.dumps(payload), exp))
        conn.commit()
        n = s4_session.sweep_clarify(conn, ctx.tenant_id, NOW)
        conn.commit()
        with connect.tenant_scope(conn, ctx.tenant_id):
            left = [r[0] for r in conn.execute("SELECT clarify_state_id FROM phase_b.clarify_state "
                                               "WHERE tenant_id = %s", (ctx.tenant_id,))]
    finally:
        conn.close()
    assert n == 2 and left == ["live"]


def test_a_card_with_several_runs_is_never_rendered_from_one_cached_run(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    store = _store(pb_db)
    r1, r2 = run(fx, sql="SELECT 1", params=[]), run(fx, rid="r2", sql="SELECT 2", params=[])
    _save(store, ctx, "t1", [card()], {"sq_1": [r1, r2]})
    _put_cache(pb_db, ctx, r1, [(1.0,)], 5)
    assert store.rerender_from_cache(_reload(pb_db, ctx), "sq_1", turn_id="t9", data_freshness="fresh1") is None
