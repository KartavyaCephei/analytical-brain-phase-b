"""Helpers for the Step 4f tests (B14, S4, B15). Synthetic names only."""
from __future__ import annotations

import asyncio

from phase_b.contracts.ir import IRv1
from phase_b.contracts.response import AnswerCard, TurnMetrics
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.db import connect
from phase_b.flow import b1_load
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.world4b_validate import W

METRICS = TurnMetrics(llm_calls=1, tool_calls=0, tokens_in=0, tokens_out=0, cost_usd=0.0,
                      warehouse_statements=1, cache_hits=0, latency_ms=1, per_step_ms={})


def make_ctx(fx, pb_db, *, role=None, mutate=None, tenant=None):
    doc = w4.doc_of(fx)
    if mutate:
        mutate(doc)
    pub = w4.publish_doc(fx, pb_db, doc, tenant=tenant)
    user = w4.user(pub.tenant, role or W[fx.name].all_rows_role)
    conn = connect.connect_app(pb_db)
    try:
        return b1_load.load(conn, user)
    finally:
        conn.close()


def ir(fx, **kw) -> IRv1:
    w = W[fx.name]
    return IRv1(**{"view": w.view, "measures": [w.measure], **kw})


def run(fx, sq="sq_1", rid="r1", status="ok", labels=None, sql="SELECT 1", **kw) -> QueryRun:
    return QueryRun(run_id=rid, sub_question_id=sq, purpose="headline_kpi", ir=kw.pop("ir", ir(fx)),
                    sql=sql, params=kw.pop("params", []), statements=1,
                    rows_meta=RowsMeta(row_count=1, truncated=False, grand_total=None),
                    shape="scalar", derived_labels=labels or {}, status=status, **kw)


def card(sq="sq_1", status="ok", route="data", **kw) -> AnswerCard:
    return AnswerCard(sub_question_id=sq, question_span="span", route=route, status=status, narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id=sq, **kw)


def build(builder, ctx, cards, runs_by_card, turn_id="t1"):
    return asyncio.run(builder.build(ctx=ctx, turn_id=turn_id, trace_id="tr1", cards=cards,
                                     runs_by_card=runs_by_card, overflow_clauses=[], metrics=METRICS))
