"""Step 4f, B15 masked tracing: nested insert-once spans, SEC-7 allowlist in the store and in the export,
hashed tenant tag, a sink that never raises. Synthetic names only."""
from __future__ import annotations

import json

import psycopg
import pytest

from phase_b.db import connect
from phase_b.tenant_tag import tenant_tag
from phase_b.trace import export, spans

TENANT = "t4f_trace"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", "test-only-audit-hmac-key-placeholder")


def _sink(pb_db, exporter=None):
    return spans.DbTraceSink(lambda: connect.connect_app(pb_db), exporter=exporter)


def _rows(pb_db, sql, *args):
    conn = connect.connect_app(pb_db)
    try:
        with connect.tenant_scope(conn, TENANT):
            return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def test_spans_are_nested_turn_card_run(pb_db):
    s = _sink(pb_db)
    s.span(tenant_id=TENANT, turn_id="turn_1", step="run_error", sub_question_id="sq_1", run_id="r1",
           error="ValueError")
    s.span(tenant_id=TENANT, turn_id="turn_1", step="card", sub_question_id="sq_1", route="data", status="ok")
    s.span(tenant_id=TENANT, turn_id="turn_1", step="answer", cards=1)
    turns = _rows(pb_db, "SELECT trace_id FROM phase_b.trace_turn WHERE tenant_id = %s", TENANT)
    assert turns == [("turn_1",)]
    got = {r[0]: (r[1], r[2]) for r in _rows(
        pb_db, "SELECT span_id, parent_span_id, payload->>'step' FROM phase_b.trace_span WHERE tenant_id = %s",
        TENANT)}
    by_step = {step: (sid, parent) for sid, (parent, step) in got.items()}
    card_id, card_parent = by_step["card"]
    assert card_parent == "turn_1"
    assert by_step["run_error"][1] == card_id
    assert by_step["answer"][1] == "turn_1"


def test_a_trace_row_cannot_be_updated_by_the_app_role(pb_db):
    s = _sink(pb_db)
    s.span(tenant_id=TENANT, turn_id="turn_2", step="card", sub_question_id="sq_1")
    conn = connect.connect_app(pb_db)
    try:
        with connect.tenant_scope(conn, TENANT):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("UPDATE phase_b.trace_span SET payload = '{}'::jsonb WHERE tenant_id = %s", (TENANT,))
    finally:
        conn.close()


def test_the_stored_payload_keeps_allowlisted_fields_only(pb_db):
    s = _sink(pb_db)
    s.span(tenant_id=TENANT, turn_id="turn_3", step="b4", status="ok", ms=12, tokens_in=5,
           question="show sales for Zone 9", filter_value="Zone 9", rows=[(71234, 2)], sql="SELECT 1 WHERE x = 'Zone 9'")
    text = json.dumps(_rows(pb_db, "SELECT payload FROM phase_b.trace_span WHERE tenant_id = %s", TENANT))
    assert "Zone 9" not in text and "SELECT" not in text and "71234" not in text
    assert '"dropped_fields": ["question", "filter_value", "rows", "sql"]' in text       # LOG-4: names only
    assert '"status": "ok"' in text and '"tokens_in": 5' in text


def test_the_export_holds_allowlisted_fields_and_the_hashed_tag_only(pb_db):
    sent = []
    s = _sink(pb_db, exporter=sent.append)
    s.span(tenant_id=TENANT, turn_id="turn_4", step="card", sub_question_id="sq_1", route="data", status="ok",
           question="secret question text", value="Zone 9", rows=[(71234,)], member_ids=["ds_a.measure_a"])
    assert len(sent) == 1
    ev = sent[0]
    text = json.dumps(ev)
    assert tenant_tag(TENANT) in ev["tags"] and TENANT not in text
    assert "secret question" not in text and "Zone 9" not in text and "71234" not in text
    assert ev["metadata"]["dropped_fields"] == ["question", "value", "rows"]                # LOG-4: names only
    assert set(ev) <= export.EXPORT_KEYS and set(ev["metadata"]) <= spans.ALLOWED_FIELDS
    assert ev["metadata"]["member_ids"] == ["ds_a.measure_a"]


def test_export_drops_a_value_that_looks_like_text(pb_db):
    ev = export.to_event(TENANT, "turn_5", "card", "sq_1", None, {"status": "ok", "error": "has spaces and 'quote"})
    assert "error" not in ev["metadata"] and ev["metadata"]["status"] == "ok"


def test_span_never_raises(pb_db):
    def boom(_):
        raise RuntimeError("exporter down")
    _sink(pb_db, exporter=boom).span(tenant_id=TENANT, turn_id="turn_6", step="x")     # exporter fails
    bad = spans.DbTraceSink(lambda: (_ for _ in ()).throw(OSError("db down")))
    bad.span(tenant_id=TENANT, turn_id="turn_6", step="x", odd=object())               # store fails


def test_values_that_look_like_ids_but_are_not_codes_are_dropped():
    f, dropped = spans.clean_fields({"status": "Mumbai", "route": "Mumbai", "reason": "value_not_found:Mumbai",
                            "error_code": "ACME_Corp", "member_ids": ["Mumbai", "2024-03-01"], "code": 20240301,
                            "ms": 5, "tokens_in": 3, "model_version": 2})
    assert f == {"ms": 5, "tokens_in": 3, "model_version": 2}
    assert sorted(dropped) == ["code", "error_code", "member_ids", "reason", "route", "status"]     # names only
    ok, _ = spans.clean_fields({"status": "ok", "route": "data", "reason": "no_matching_member",
                             "member_ids": ["events_a.measure_a"]})
    assert ok == {"status": "ok", "route": "data", "reason": "no_matching_member",
                  "member_ids": ["events_a.measure_a"]}


def test_free_text_ids_never_reach_span_ids_or_the_export(pb_db):
    sent = []
    _sink(pb_db, exporter=sent.append).span(tenant_id=TENANT, turn_id="turn_7", step="card",
                                            sub_question_id="show sales for Mumbai", run_id="r 1")
    text = json.dumps(sent) + json.dumps(_rows(pb_db, "SELECT span_id, parent_span_id FROM phase_b.trace_span "
                                                     "WHERE tenant_id = %s", TENANT))
    assert "Mumbai" not in text and "show sales" not in text


def test_a_second_card_span_for_the_same_card_does_not_lose_later_spans(pb_db):
    s = _sink(pb_db)
    for _ in range(2):
        s.span(tenant_id=TENANT, turn_id="turn_8", step="card", sub_question_id="sq_1")
    s.span(tenant_id=TENANT, turn_id="turn_8", step="answer")
    assert len(_rows(pb_db, "SELECT 1 FROM phase_b.trace_span WHERE tenant_id = %s AND trace_id = 'turn_8'",
                      TENANT)) == 2
