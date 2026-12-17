"""Tenant scope for index queries: open one when the connection is idle, else join the caller's."""
from __future__ import annotations

from contextlib import contextmanager

import psycopg

from phase_b.db import connect


@contextmanager
def scoped(conn, tenant_id: str):
    if not tenant_id:
        raise ValueError("tenant_id must not be empty")
    if conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE:
        with connect.tenant_scope(conn, tenant_id):
            yield conn
    else:   # the caller owns the transaction; set the scope for it
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
        yield conn


def vec_text(vec) -> str:
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"
