"""UI-12: one transaction with the tenant AND the user set, for the tables of the new UI. Their row security checks
both; each query also names user_id."""
from __future__ import annotations

from contextlib import contextmanager

from phase_b.db import connect


@contextmanager
def user_scope(conn, tenant_id: str, user_id: str):
    """Tenant and user must come only from the verified token (B0)."""
    if not user_id:
        raise ValueError("user_id must not be empty")
    with connect.tenant_scope(conn, tenant_id):
        conn.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
        yield conn
