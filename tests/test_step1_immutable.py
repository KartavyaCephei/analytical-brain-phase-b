"""Step 1: published model versions are immutable at the database level."""
from __future__ import annotations

import psycopg
import pytest

from phase_b.db import connect


def test_app_role_cannot_update_or_delete_model_versions(app_conn, admin_conn):
    tenant = "tenant_immutable"
    try:
        with connect.tenant_scope(app_conn, tenant):
            app_conn.execute(
                "INSERT INTO phase_b.model_versions (tenant_id, version, manifest) "
                "VALUES (%s, 1, '{}'::jsonb)", (tenant,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connect.tenant_scope(app_conn, tenant):
                app_conn.execute("UPDATE phase_b.model_versions SET manifest = '{\"x\":1}'::jsonb")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connect.tenant_scope(app_conn, tenant):
                app_conn.execute("DELETE FROM phase_b.model_versions")
        with connect.tenant_scope(app_conn, tenant):
            assert app_conn.execute(
                "SELECT manifest FROM phase_b.model_versions").fetchone()[0] == {}
    finally:
        app_conn.rollback()
        admin_conn.execute("DELETE FROM phase_b.model_versions WHERE tenant_id = %s", (tenant,))
