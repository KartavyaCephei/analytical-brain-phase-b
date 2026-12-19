"""Step 4f end to end on the 4c harness: the disclosure notes written by the turn, and rows never reaching S4, the
trace or the logs. Fixtures come from the 4c e2e module (Cube on F-alpha and F-beta)."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging

from phase_b.contracts.ir import Filter
from phase_b.db import connect
from phase_b.flow import turn
from phase_b.flow.disclosures import NOTE
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.trace.spans import DbTraceSink
from tests.fixtures import world4a as w4
from tests.test_step4c_turn_e2e import (ALL, _auth_env, bx, beta_world, hx, keys, script, sq, world,  # noqa: F401
                                        worlds)

UNKNOWN = "  zone   nine\nnot a value  "


def _labels(hx, sq_id="sq_1") -> dict:
    return {k: v for r in hx.narrate.runs_of(sq_id) for k, v in r.derived_labels.items()}


def test_a_dropped_filter_value_is_noted_with_the_users_own_cleaned_text(hx):
    real = w4.distinct_values(hx.world.fx)[0]
    f = Filter(member=hx.text_dim(), op="in", values=[real, UNKNOWN])
    resp = hx.run(sq(1, plans=[hx.ir(filters=[f])], span="sales for zone nine not a value"))
    assert [c.status for c in resp.answers] == ["ok"]
    assert _labels(hx)[f"{NOTE}filter_dropped"] == "zone nine not a value"


def test_a_dropped_value_that_is_not_in_the_question_is_not_echoed(hx):
    real = w4.distinct_values(hx.world.fx)[0]
    f = Filter(member=hx.text_dim(), op="in", values=[real, "invented by the planner"])
    hx.run(sq(1, plans=[hx.ir(filters=[f])], span="sales overall"))
    assert _labels(hx)[f"{NOTE}filter_dropped"] == "A filter value"


def test_no_dropped_note_when_every_value_matched(hx):
    f = Filter(member=hx.text_dim(), op="in", values=[w4.distinct_values(hx.world.fx)[0]])
    hx.run(sq(1, plans=[hx.ir(filters=[f])]))
    assert f"{NOTE}filter_dropped" not in _labels(hx)


def test_a_default_period_is_noted_when_the_question_gave_none(hx):
    ir = hx.ir().model_copy(update={"time": None})
    hx.run(sq(1, plans=[ir]))
    assert f"{NOTE}default_time_range" in _labels(hx) or f"{NOTE}all_time_default" in _labels(hx)


def test_no_default_period_note_when_the_question_gave_a_period(hx):
    hx.run(sq(1, plans=[hx.ir()]))
    assert not any(k in _labels(hx) for k in (f"{NOTE}default_time_range", f"{NOTE}all_time_default"))


def _real_deps(hx):
    d = hx.deps(script(sq(1, plans=[hx.ir()])))
    store = lambda: connect.connect_app(hx.pb_db)       # noqa: E731
    return dataclasses.replace(d, session=SessionStoreImpl(store), trace=DbTraceSink(store))


def _tenant_rows(hx, sql):
    conn = connect.connect_app(hx.pb_db)
    try:
        with connect.tenant_scope(conn, hx.world.tenant):
            return conn.execute(sql, (hx.world.tenant,)).fetchall()
    finally:
        conn.close()


def test_rows_never_reach_the_session_store_or_the_trace(hx):
    d = _real_deps(hx)
    asyncio.run(turn.run_turn(hx.token(), "q", "s_rows", deps=d))
    total = hx.total(hx.r.amt)
    stored = json.dumps(_tenant_rows(hx, "SELECT payload FROM phase_b.session_turns WHERE tenant_id = %s"),
                        default=str)
    traced = json.dumps(_tenant_rows(hx, "SELECT payload FROM phase_b.trace_span WHERE tenant_id = %s"),
                        default=str)
    for blob in (stored, traced):
        assert '"rows"' not in blob
        for fmt in (f"{total}", f"{total:.2f}", f"{total:,.2f}", f"{int(total)}"):
            assert fmt not in blob


def test_a_failure_with_row_text_does_not_reach_the_trace_or_the_logs(hx, caplog):
    secret = "ROWVALUE_98765"

    async def boom(*a, **k):
        raise ValueError(f"bad row {secret}")
    hx.shape.shape = boom
    d = _real_deps(hx)
    with caplog.at_level(logging.DEBUG):
        resp = asyncio.run(turn.run_turn(hx.token(), "q", "s_err", deps=d))
    assert resp.answers[0].status in ("error", "partial")
    traced = json.dumps(_tenant_rows(hx, "SELECT payload FROM phase_b.trace_span WHERE tenant_id = %s"),
                        default=str)
    assert secret not in traced and secret not in caplog.text
    assert "ValueError" in traced


def test_a_real_combine_turn_names_both_sides_in_how_made(bx):
    from phase_b.contracts.plan import CrossFactCombine
    from phase_b.flow.b14_answer import AnswerBuilder
    from tests.test_step3c_crossview import ir_b, ir_c
    plan = sq(1, plans=[ir_b(), ir_c()], purposes=["cross_view_side"] * 2,
              combine=CrossFactCombine(side_indices=[0, 1], ops=["diff"]))
    d = dataclasses.replace(bx.deps(script(plan)), answer=AnswerBuilder())
    resp = asyncio.run(turn.run_turn(bx.token(), "q", None, deps=d))
    how = resp.answers[0].how_made
    assert how is not None
    assert ir_b().measures[0] in how.definitions and ir_c().measures[0] in how.definitions
