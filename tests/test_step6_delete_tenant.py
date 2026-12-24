"""Step 6 tests: delete_tenant (SEC-11). Runs as the admin role; synthetic names only."""
from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import Mock

import pytest
from langgraph.checkpoint.postgres import PostgresSaver

from phase_b import config
from phase_b.admin import delete_tenant as dt

TENANT = "t_secretname_abc"
OTHER = "t_other_tenant"
HMAC_KEY = "test-only-audit-hmac-key-placeholder"

# every tenant table of the schema (001 + 003 + 4c turn_statements + 007 + 010)
TENANT_TABLES = [
    "model_versions", "member_cards", "value_index", "approved_questions", "session_turns",
    "result_cache", "clarify_state", "security_audit", "trace_turn", "trace_span", "gateway_audit",
    "s2_routes", "turn_statements", "verdicts", "turn_ratings", "replay_runs", "publish_log", "member_name_vectors",
    "confirmed_numbers", "confirmed_runs", "data_problems",
    "events",                                               # step 9: dated events (migration 012)
    "conversations", "conversation_turns",                  # step 14 (migration 013)
    "saved_views",                                          # step 15 (migration 015)
    "boards", "user_preferences", "watch_rules"]            # step 16 (migration 016)
# NOT NULL columns without a default, per table (besides tenant_id)
EXTRA = {
    "model_versions": "version", "member_cards": "model_version, member_id",
    "value_index": "model_version, dimension_id, value", "approved_questions": "question_id",
    "session_turns": "turn_id, payload, user_id", "result_cache": "cache_key",
    "clarify_state": "clarify_state_id", "security_audit": "", "trace_turn": "trace_id",
    "trace_span": "span_id", "gateway_audit": "", "s2_routes": "model_version, dimension_id, route",
    "turn_statements": "turn_id, statements", "verdicts": "verdict_target_id, turn_id, user_id, verdict",
    "turn_ratings": "turn_id, user_id, rating",
    "replay_runs": "run_id, from_version, to_version, status",
    "publish_log": "from_version, to_version, outcome",
    "member_name_vectors": "model_version, member_id, term, embedding",
    "confirmed_numbers": "number_id, record", "confirmed_runs": "run_id, model_version, status",
    "data_problems": "target, kind, severity, text, state, repaired, source, as_of",
    "events": "position, event",
    "conversations": "user_id, conversation_id, title, turn_count, last_at, last_summary",
    "conversation_turns": "user_id, turn_id, conversation_id, seq, question, created_at, response, plans, access",
    "saved_views": "user_id, view_id, title, area, kind, visual, plan, question_part, model_version",
    "boards": "user_id, board_id, title, tiles", "user_preferences": "user_id",
    "watch_rules": "user_id, rule_id, area, measure, above, limit_value, enabled"}
VALUES = {
    "version": "1", "model_version": "1", "member_id": "'m'", "dimension_id": "'d'",
    "value": "'v'", "question_id": "'q'", "turn_id": "'t1'", "payload": "'{}'::jsonb",
    "user_id": "'u'", "cache_key": "'k'", "clarify_state_id": "'c'", "trace_id": "'tr'",
    "span_id": "'sp'", "route": "'live'", "verdict_target_id": "'card'", "verdict": "'correct'",
    "rating": "3", "run_id": "'r'", "from_version": "1", "to_version": "2", "status": "'passed'",
    "outcome": "'published'", "statements": "1",
    "term": "'t'", "embedding": "array_fill(0::real, ARRAY[384])::vector",
    "number_id": "'n'", "record": "'{}'::jsonb",
    "target": "'x'", "kind": "'k'", "severity": "'info'", "text": "'x'", "state": "'open'",
    "repaired": "false", "source": "'s'", "as_of": "'2025-01-01'",
    "position": "0", "event": "'{}'::jsonb",
    "conversation_id": "'c'", "title": "'x'", "turn_count": "1", "last_at": "now()", "last_summary": "'{}'::jsonb",
    "seq": "1", "question": "'x'", "created_at": "now()", "response": "'{}'::jsonb", "plans": "'{}'::jsonb",
    "access": "'{}'::jsonb",
    "view_id": "'v'", "area": "'a'", "kind": "'charts'", "visual": "'{}'::jsonb", "plan": "'{}'::jsonb",
    "question_part": "''",
    "board_id": "'b'", "title": "'x'", "tiles": "'{}'::jsonb", "rule_id": "'r'", "area": "'a'", "measure": "'m'",
    "above": "true", "limit_value": "1", "enabled": "true"}
CKPT_TABLES = ["checkpoints", "checkpoint_blobs", "checkpoint_writes"]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", HMAC_KEY)


@pytest.fixture
def world(admin_conn):
    """Rows for TENANT and OTHER in every table (superuser insert), plus checkpoint rows."""
    c = admin_conn
    c.execute("SET search_path = phase_b, public")
    PostgresSaver(c).setup()
    # 4c adds phase_b.turn_statements (migration 006). Until it is merged here, stand in for it with
    # a minimal table; once it exists, its own definition is used (update EXTRA if its columns differ).
    made_stub = c.execute("SELECT to_regclass('phase_b.turn_statements')").fetchone()[0] is None
    if made_stub:
        c.execute("CREATE TABLE phase_b.turn_statements (tenant_id text NOT NULL, "
                  "turn_id text NOT NULL, statements int NOT NULL, PRIMARY KEY (tenant_id, turn_id))")
    for tenant in (TENANT, OTHER):
        for tbl in TENANT_TABLES:
            cols = EXTRA[tbl]
            names = ", ".join(["tenant_id"] + ([cols] if cols else []))
            vals = ", ".join(["%s"] + [VALUES[x.strip()] for x in cols.split(",")] if cols else ["%s"])
            c.execute(f"INSERT INTO phase_b.{tbl} ({names}) VALUES ({vals})", (tenant,))
    for tbl in CKPT_TABLES:
        c.execute(f"DELETE FROM phase_b.{tbl}")
    threads = [f"{TENANT}:s1", f"{TENANT}:s2", f"{TENANT}x:s1", f"{TENANT}x", f"{OTHER}:s1"]
    for th in threads:
        c.execute("INSERT INTO phase_b.checkpoints (thread_id, checkpoint_ns, checkpoint_id, "
                  "checkpoint, metadata) VALUES (%s, '', 'c1', '{}', '{}')", (th,))
        c.execute("INSERT INTO phase_b.checkpoint_writes (thread_id, checkpoint_ns, checkpoint_id,"
                  " task_id, idx, channel, type, blob) VALUES (%s, '', 'c1', 't', 0, 'ch', 'x', 'b')",
                  (th,))
        c.execute("INSERT INTO phase_b.checkpoint_blobs (thread_id, checkpoint_ns, channel, version,"
                  " type) VALUES (%s, '', 'ch', 'v1', 'x')", (th,))
    yield c
    c.execute("TRUNCATE phase_b.deletion_log")
    for tbl in TENANT_TABLES + CKPT_TABLES:
        c.execute(f"DELETE FROM phase_b.{tbl}")
    if made_stub:
        c.execute("DROP TABLE phase_b.turn_statements")


def _n(c, tbl, tenant=None):
    if tenant is None:
        return c.execute(f"SELECT count(*) FROM phase_b.{tbl}").fetchone()[0]
    return c.execute(f"SELECT count(*) FROM phase_b.{tbl} WHERE tenant_id = %s", (tenant,)).fetchone()[0]


def test_delete_tenant_leaves_zero_rows_and_keeps_other_tenants(world):
    lf = Mock()
    dt.delete_tenant(world, TENANT, langfuse_delete=lf)
    for tbl in TENANT_TABLES:
        assert _n(world, tbl, TENANT) == 0, tbl
        assert _n(world, tbl, OTHER) == 1, tbl
    lf.assert_called_once_with(TENANT)


def test_every_tenant_table_is_known_to_the_deleter(world):
    found = {f"{r[0]}" for r in world.execute(
        "SELECT table_name FROM information_schema.columns WHERE table_schema='phase_b' "
        "AND column_name='tenant_id'")}
    assert found == set(TENANT_TABLES)                     # a new tenant table needs a test row


def test_turn_statements_of_4c_are_cleared_and_other_tenants_kept(world):
    assert _n(world, "turn_statements", TENANT) == 1 and _n(world, "turn_statements", OTHER) == 1
    dt.delete_tenant(world, TENANT, langfuse_delete=Mock())
    assert _n(world, "turn_statements", TENANT) == 0
    assert _n(world, "turn_statements", OTHER) == 1
    log = world.execute("SELECT tables_cleared FROM phase_b.deletion_log").fetchone()[0]
    assert "phase_b.turn_statements" in log


def test_checkpoints_match_exact_prefix_only(world):
    dt.delete_tenant(world, TENANT, langfuse_delete=Mock())
    for tbl in CKPT_TABLES:
        left = {r[0] for r in world.execute(f"SELECT thread_id FROM phase_b.{tbl}")}
        assert left == {f"{TENANT}x:s1", f"{TENANT}x", f"{OTHER}:s1"}, tbl


def test_like_wildcards_are_not_wildcards(world):
    world.execute("INSERT INTO phase_b.checkpoints (thread_id, checkpoint_ns, checkpoint_id, "
                  "checkpoint, metadata) VALUES ('tx:s', '', 'c9', '{}', '{}')")
    dt.delete_tenant(world, "t_", langfuse_delete=Mock())  # '_' is a LIKE wildcard, not here
    assert world.execute("SELECT count(*) FROM phase_b.checkpoints WHERE thread_id='tx:s'"
                         ).fetchone()[0] == 1


def test_bad_tenant_forms_and_non_autocommit_are_refused(world, pb_db):
    for bad in ("a:b", "a%", "x" * 65, "a b"):
        with pytest.raises(ValueError):
            dt.delete_tenant(world, bad, langfuse_delete=Mock())
    from tests.conftest import admin_conn_to
    with admin_conn_to(pb_db, autocommit=False) as c:
        with pytest.raises(ValueError):
            dt.delete_tenant(c, TENANT, langfuse_delete=Mock())


def test_checkpoint_tables_in_the_public_schema_are_cleared_too(world):
    world.execute("SET search_path = public")
    PostgresSaver(world).setup()
    world.execute("INSERT INTO public.checkpoints (thread_id, checkpoint_ns, checkpoint_id, "
                  "checkpoint, metadata) VALUES (%s, '', 'c1', '{}', '{}'), (%s, '', 'c1', '{}', '{}')",
                  (f"{TENANT}:p1", f"{OTHER}:p1"))
    try:
        dt.delete_tenant(world, TENANT, langfuse_delete=Mock())
        left = [r[0] for r in world.execute("SELECT thread_id FROM public.checkpoints")]
        assert left == [f"{OTHER}:p1"]
    finally:
        world.execute("DROP TABLE public.checkpoints, public.checkpoint_blobs, "
                      "public.checkpoint_writes, public.checkpoint_migrations")
        world.execute("SET search_path = phase_b, public")


def test_deletion_log_has_one_row_with_no_client_value(world):
    dt.delete_tenant(world, TENANT, langfuse_delete=Mock())
    rows = world.execute("SELECT tenant_hash, tables_cleared, row_counts FROM phase_b.deletion_log"
                         ).fetchall()
    assert len(rows) == 1
    expect = hmac.new(HMAC_KEY.encode(), b"deletion_log:" + TENANT.encode(),
                      hashlib.sha256).hexdigest()
    assert rows[0][0] == expect
    text = json.dumps([rows[0][0], rows[0][1], rows[0][2]])
    assert TENANT not in text and "secretname" not in text
    assert set(rows[0][2]["remaining"].values()) == {0}
    assert {f"phase_b.{t}" for t in TENANT_TABLES} <= set(rows[0][1])


def test_empty_tenant_is_refused(world):
    for bad in ("", "   ", None):
        with pytest.raises(ValueError):
            dt.delete_tenant(world, bad, langfuse_delete=Mock())
    assert _n(world, "verdicts", TENANT) == 1


def test_refused_without_the_admin_role(world, app_conn, owner_conn):
    for conn in (app_conn, owner_conn):
        with pytest.raises(dt.NotAdminRole):
            dt.delete_tenant(conn, TENANT, langfuse_delete=Mock())
    assert _n(world, "verdicts", TENANT) == 1 and _n(world, "deletion_log") == 0


def test_langfuse_failure_stops_before_the_database_is_touched(world):
    with pytest.raises(RuntimeError):
        dt.delete_tenant(world, TENANT, langfuse_delete=Mock(side_effect=RuntimeError("down")))
    assert _n(world, "verdicts", TENANT) == 1 and _n(world, "deletion_log") == 0


def test_missing_hmac_key_refuses_before_any_delete(world, monkeypatch):
    monkeypatch.delenv("PHASE_B_AUDIT_HMAC_KEY")
    from phase_b.flow.b0_auth import AuthConfigError
    with pytest.raises(AuthConfigError):
        dt.delete_tenant(world, TENANT, langfuse_delete=Mock())
    assert _n(world, "verdicts", TENANT) == 1
