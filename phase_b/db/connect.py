"""Runtime connections as phase_b_app, with per-transaction tenant scope."""
from __future__ import annotations

from contextlib import contextmanager

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from phase_b import config


def app_dsn(dbname: str) -> str:
    if config.APP_PASSWORD is None:
        raise RuntimeError("PHASE_B_APP_PASSWORD not set")
    params = conninfo_to_dict(config.ADMIN_DSN)
    params.update(dbname=dbname, user=config.APP_ROLE, password=config.APP_PASSWORD)
    return make_conninfo(**params)


def connect_app(dbname: str):
    return psycopg.connect(app_dsn(dbname))


@contextmanager
def tenant_scope(conn, tenant_id: str):
    """One transaction with app.tenant_id set; commits on success, rolls back on error.

    The tenant must come only from the verified token (B0).
    """
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise RuntimeError("tenant_scope needs an idle connection")
    if not tenant_id:
        raise ValueError("tenant_id must not be empty")
    with conn.transaction():
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
        yield conn
