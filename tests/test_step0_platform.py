"""Step 0 tests (spec 14.1): platform base, RLS roles, tenants folder, embedding meta."""
from __future__ import annotations

import subprocess
from pathlib import Path

import psycopg
import pytest

from phase_b import config
from phase_b.db import connect
from phase_b.index.meta import EmbeddingMetaMismatch
from phase_b.startup import check_startup

REPO_ROOT = Path(__file__).resolve().parents[1]

REQUIRED_TABLES = {
    "model_versions", "member_cards", "value_index", "approved_questions",
    "session_turns", "result_cache", "clarify_state", "security_audit",
    "trace_turn", "trace_span", "gateway_audit", "s2_routes",
}


def test_runtime_role_cannot_bypass_rls(app_conn):
    assert app_conn.execute("SELECT current_user").fetchone()[0] == "phase_b_app"
    role = app_conn.execute(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    assert role == (False, False)

    tables = [r[0] for r in app_conn.execute(
        "SELECT DISTINCT table_name FROM information_schema.columns "
        "WHERE table_schema = 'phase_b' AND column_name = 'tenant_id'"
    ).fetchall()]
    assert tables, "no tenant tables found in schema phase_b"
    assert REQUIRED_TABLES <= set(tables)

    for t in tables:
        rls, force, owner = app_conn.execute(
            "SELECT c.relrowsecurity, c.relforcerowsecurity, pg_get_userbyid(c.relowner) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'phase_b' AND c.relname = %s",
            (t,),
        ).fetchone()
        assert rls, f"{t}: row level security off"
        assert force, f"{t}: FORCE row level security off"
        assert owner != "phase_b_app", f"{t}: owned by the runtime role"


def test_other_tenant_rows_invisible(pb_db, app_conn, admin_conn):
    try:
        with connect.tenant_scope(app_conn, "tA"):
            app_conn.execute(
                "INSERT INTO phase_b.session_turns (tenant_id, turn_id, user_id, payload) "
                "VALUES ('tA', 'turn-a', 'u', '{}'::jsonb)"
            )
        with connect.tenant_scope(app_conn, "tB"):
            app_conn.execute(
                "INSERT INTO phase_b.session_turns (tenant_id, turn_id, user_id, payload) "
                "VALUES ('tB', 'turn-b', 'u', '{}'::jsonb)"
            )

        with connect.tenant_scope(app_conn, "tA"):
            rows = app_conn.execute("SELECT tenant_id FROM phase_b.session_turns").fetchall()
        assert {r[0] for r in rows} == {"tA"}

        app_conn.rollback()
        rows = app_conn.execute("SELECT tenant_id FROM phase_b.session_turns").fetchall()
        app_conn.rollback()
        assert rows == []

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connect.tenant_scope(app_conn, "tA"):
                app_conn.execute(
                    "INSERT INTO phase_b.session_turns (tenant_id, turn_id, user_id, payload) "
                    "VALUES ('tB', 'turn-x', 'u', '{}'::jsonb)"
                )

        # tB cannot change or delete tA rows (0 rows affected, row remains)
        with connect.tenant_scope(app_conn, "tB"):
            assert app_conn.execute(
                "UPDATE phase_b.session_turns SET session_id = 'x' WHERE tenant_id = 'tA'"
            ).rowcount == 0
            assert app_conn.execute(
                "DELETE FROM phase_b.session_turns WHERE tenant_id = 'tA'"
            ).rowcount == 0
        assert admin_conn.execute(
            "SELECT count(*) FROM phase_b.session_turns WHERE tenant_id = 'tA'"
        ).fetchone()[0] == 1

        # tA cannot move its row to tB
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connect.tenant_scope(app_conn, "tA"):
                app_conn.execute(
                    "UPDATE phase_b.session_turns SET tenant_id = 'tB' WHERE tenant_id = 'tA'"
                )

        # a fresh connection that never set the variable sees nothing
        fresh = connect.connect_app(pb_db)
        try:
            assert fresh.execute("SELECT tenant_id FROM phase_b.session_turns").fetchall() == []
        finally:
            fresh.close()
    finally:
        app_conn.rollback()
        admin_conn.execute(
            "DELETE FROM phase_b.session_turns WHERE tenant_id IN ('tA', 'tB')"
        )


def test_tenants_folder_is_git_ignored():
    result = subprocess.run(
        ["git", "check-ignore", "-q", "tenants/x/model.yaml"], cwd=REPO_ROOT
    )
    assert result.returncode == 0


def test_embedding_dim_mismatch_fails_startup(pb_db, owner_conn, app_conn):
    try:
        owner_conn.execute(
            "UPDATE phase_b.index_meta SET embedding_model = 'bge-small', embedding_dim = 768"
        )
        with pytest.raises(EmbeddingMetaMismatch) as exc:
            check_startup(app_conn)
        assert exc.value.code == "embedding_dim_mismatch"
        app_conn.rollback()

        owner_conn.execute(
            "UPDATE phase_b.index_meta SET embedding_model = %s, embedding_dim = %s",
            (config.EMBEDDING_MODEL, config.EMBEDDING_DIM),
        )
        check_startup(app_conn)
    finally:
        app_conn.rollback()
        owner_conn.execute(
            "UPDATE phase_b.index_meta SET embedding_model = %s, embedding_dim = %s",
            (config.EMBEDDING_MODEL, config.EMBEDDING_DIM),
        )


AUDIT_TABLES = ["security_audit", "gateway_audit", "trace_turn", "trace_span"]


def test_config_defaults_present():
    import os

    expected = dict(
        max_sub_questions=3, max_why_sub_questions=1, max_planned_queries_per_card=4,
        max_total_warehouse_statements_per_turn=12, max_parallel_warehouse_statements=3,
        lookup_base=3, lookup_per_extra=1, lookup_max=5,
        max_kpi_cards_per_card=4, max_charts_per_card=3, max_charts_per_turn=6,
        max_narrative_tokens_per_card=180, max_why_narrative_tokens=250,
        max_synthesis_tokens=80, distinct_values_limit=100,
        live_lookup_limit=50, live_lookup_timeout_seconds=5,
        max_tool_steps=6, max_llm_calls=8, max_tokens=30000,
        max_wall_clock_seconds=45, per_query_timeout_seconds=10, rrf_k=60,
        session_ttl_minutes=30, clarify_ttl_minutes=30,
        small_catalog_max_members=120, not_covered_min_cosine=0.70,
        max_approved_examples=3, min_value_match_length=3, short_code_length=2,
    )
    actual = {k: getattr(config.LIMITS, k, "MISSING") for k in expected}
    assert actual == expected
    assert config.EMBEDDING_MODEL == "bge-small"
    assert config.EMBEDDING_DIM == 384
    if not os.environ.get("LLM_ADAPTER"):
        assert config.LLM_ADAPTER == "claude_agent_sdk_test"
    for var, tier in (("MODEL_B12_NARRATE", "haiku"), ("MODEL_TURN_SUMMARY", "haiku"),
                      ("MODEL_B4_PLAN", "sonnet"), ("MODEL_B11_WHY", "sonnet")):
        if not os.environ.get(var):
            assert tier in getattr(config, var)


def test_drop_database_refuses_other_names(monkeypatch):
    from phase_b.db import migrate

    def no_connect(*a, **k):
        raise AssertionError("connected before refusing")

    # any connection attempt fails the test, so no database can be touched
    monkeypatch.setattr(psycopg, "connect", no_connect)
    for name in ("cephei", "some_other_db"):
        with pytest.raises(ValueError):
            migrate.drop_database(config.ADMIN_DSN, name)
    with pytest.raises(ValueError):
        migrate.create_database(config.ADMIN_DSN, "cephei", drop=True)


def _tenant_tables(conn):
    return {r[0] for r in conn.execute(
        "SELECT DISTINCT table_name FROM information_schema.columns "
        "WHERE table_schema = 'phase_b' AND column_name = 'tenant_id'"
    ).fetchall()}


def test_rls_policies_complete(admin_conn):
    tables = _tenant_tables(admin_conn)
    assert tables
    for t in tables:
        rls, force, owner = admin_conn.execute(
            "SELECT c.relrowsecurity, c.relforcerowsecurity, pg_get_userbyid(c.relowner) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'phase_b' AND c.relname = %s", (t,)
        ).fetchone()
        assert rls and force, t
        assert owner == "phase_b_owner", t
        pols = admin_conn.execute(
            "SELECT cmd, roles, qual, with_check FROM pg_policies "
            # step 11: one more policy that only NARROWS the delete of a verdict to the own row
            "WHERE NOT (tablename = 'verdicts' AND policyname = 'own_delete' AND permissive = 'RESTRICTIVE') "
            "AND schemaname = 'phase_b' AND tablename = %s", (t,)
        ).fetchall()
        assert len(pols) == 1, t
        cmd, roles, qual, with_check = pols[0]
        assert cmd == "ALL" and set(roles) == {"phase_b_app"}, t
        assert qual is not None and with_check is not None, t

    granted = {r[0] for r in admin_conn.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'phase_b' AND c.relkind IN ('r','p') AND ("
        "has_table_privilege('phase_b_app', c.oid, 'SELECT') OR "
        "has_table_privilege('phase_b_app', c.oid, 'INSERT') OR "
        "has_table_privilege('phase_b_app', c.oid, 'UPDATE') OR "
        "has_table_privilege('phase_b_app', c.oid, 'DELETE') OR "
        "has_table_privilege('phase_b_app', c.oid, 'TRUNCATE') OR "
        "has_table_privilege('phase_b_app', c.oid, 'REFERENCES') OR "
        "has_table_privilege('phase_b_app', c.oid, 'TRIGGER'))"
    ).fetchall()}
    assert granted <= tables | {"index_meta"}


def test_app_role_privileges(pb_db, admin_conn):
    def priv(table, p):
        return admin_conn.execute(
            "SELECT has_table_privilege('phase_b_app', %s, %s)", (f"phase_b.{table}", p)
        ).fetchone()[0]

    for t in ("deletion_log", "schema_migrations"):
        for p in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
            assert not priv(t, p), (t, p)
    assert priv("index_meta", "SELECT")
    for p in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
        assert not priv("index_meta", p), p

    for schema in ("phase_b", "public"):
        assert not admin_conn.execute(
            "SELECT has_schema_privilege('phase_b_app', %s, 'CREATE')", (schema,)
        ).fetchone()[0], schema
    assert not admin_conn.execute(
        "SELECT has_database_privilege('phase_b_app', %s, 'TEMP')", (pb_db,)
    ).fetchone()[0]

    for t in AUDIT_TABLES:
        assert priv(t, "SELECT") and priv(t, "INSERT"), t
        assert not priv(t, "UPDATE") and not priv(t, "DELETE"), t

    assert admin_conn.execute(
        "SELECT rolreplication FROM pg_roles WHERE rolname = 'phase_b_app'"
    ).fetchone()[0] is False
    assert admin_conn.execute(
        "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member "
        "WHERE r.rolname = 'phase_b_app'"
    ).fetchone()[0] == 0


def test_tenant_scope_refuses_open_transaction(app_conn):
    app_conn.execute("SELECT 1")
    try:
        with pytest.raises(RuntimeError):
            with connect.tenant_scope(app_conn, "tA"):
                pass
    finally:
        app_conn.rollback()


def test_drop_guard_allows_only_the_throwaway_databases(monkeypatch):
    from phase_b.db import migrate

    def no_connect(*a, **k):
        raise AssertionError("connected")

    monkeypatch.setattr(psycopg, "connect", no_connect)
    for name in (config.DEV_DB, "phase_b_test_0a1b2c3d", "fixture_alpha_test_deadbeef",
                 "fixture_beta_test_12345678"):
        migrate._refuse_unless_droppable(config.ADMIN_DSN, name)  # must not raise
    for name in ("phase_b_test", "phase_b_test_x", "phase_b_test_0a1b2c3d_extra",
                 "xphase_b_test_0a1b2c3d", "phase_b_test_0A1B2C3D", "phase_b_test_0a1b2c3d\n",
                 "fixture_alpha_test", "fixture_beta_test",
                 "fixture_alpha", "fixture_beta", "fixture_test", "cephei", "postgres"):
        with pytest.raises(ValueError):
            migrate._refuse_unless_droppable(config.ADMIN_DSN, name)
