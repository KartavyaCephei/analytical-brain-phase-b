"""Gateway audit (spec stores; SEC-8, SEC-12). Append-only: the app role has SELECT and INSERT."""
from __future__ import annotations

from psycopg.types.json import Jsonb

from phase_b.db import connect
from phase_b.gateway.codec import encode_params


def write_statement(conn, ctx, sql: str, params, status: str, ms: int, row_count: int | None,
                    sql_hash: str, payload: dict | None = None) -> None:
    """One executed warehouse statement; the parameter values are stored (type-tagged)."""
    with connect.tenant_scope(conn, ctx.tenant_id):
        conn.execute(
            "INSERT INTO phase_b.gateway_audit "
            "(tenant_id, turn_id, user_id, sql, params, status, ms, row_count, sql_hash, payload) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (ctx.tenant_id, ctx.turn_id, ctx.user_id, sql, Jsonb(encode_params(params)), status,
             ms, row_count, sql_hash, Jsonb(payload) if payload is not None else None))


def write_refusal(conn, ctx, code: str, detail, sql_hash: str) -> None:
    """A gateway refusal (SEC-8): the code, detail, turn and hash; not the SQL text."""
    payload = {"code": code, "detail": detail, "turn_id": ctx.turn_id, "sql_hash": sql_hash}
    with connect.tenant_scope(conn, ctx.tenant_id):
        conn.execute(
            "INSERT INTO phase_b.security_audit (tenant_id, user_id, event, payload) "
            "VALUES (%s, %s, 'gateway_refusal', %s)",
            (ctx.tenant_id, ctx.user_id, Jsonb(payload)))
