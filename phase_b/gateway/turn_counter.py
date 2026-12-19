"""Shared per-turn statement counter (spec 7.3 #2) in the store, under RLS (table phase_b.turn_statements).

The store is the one shared place: every process and worker that serves the same (tenant, turn) counts
against the same row. Each call opens its own tenant_scope transaction on `conn`.

Race (two processes, same turn): `reserve` is one statement, INSERT ... ON CONFLICT DO UPDATE ...
WHERE statements < limit RETURNING. Postgres takes the row lock for the conflicting row and re-checks the
WHERE on the latest committed version, so concurrent callers are serialised on that row and at most
`limit` reservations succeed. A refused reservation changes nothing (the WHERE fails, no row is returned),
so it never consumes a slot.

Nothing resets a turn's count (owner decision 19 Dec 2026). Old rows are removed only by age: `cleanup`
deletes the tenant's rows not updated for LIMITS.turn_statements_ttl_hours.
"""
from __future__ import annotations

from datetime import datetime

from phase_b.config import LIMITS
from phase_b.db import connect
from phase_b.gateway.guard import GatewayRefusal

CAP_CODE = "statement_cap_exceeded"        # refusal code at the per-turn statement cap

_RESERVE = (
    "INSERT INTO phase_b.turn_statements AS t (tenant_id, turn_id, statements) VALUES (%s, %s, 1) "
    "ON CONFLICT (tenant_id, turn_id) DO UPDATE SET statements = t.statements + 1, updated_at = now() "
    "WHERE t.statements < %s "
    "RETURNING t.statements"
)
_CLEANUP = (
    "DELETE FROM phase_b.turn_statements WHERE tenant_id = %s "
    "AND updated_at < COALESCE(%s::timestamptz, now()) - make_interval(hours => %s)"
)


def reserve(conn, tenant_id: str, turn_id: str, limit: int) -> int:
    """Atomically take one slot and return the new count. When `limit` slots are already taken,
    raise GatewayRefusal("statement_cap_exceeded") and change nothing."""
    if not turn_id:
        raise ValueError("turn_id must not be empty")
    if limit < 1:
        raise GatewayRefusal(CAP_CODE, {"limit": limit})
    with connect.tenant_scope(conn, tenant_id):
        row = conn.execute(_RESERVE, (tenant_id, turn_id, limit)).fetchone()
    if row is None:
        raise GatewayRefusal(CAP_CODE, {"limit": limit})
    return int(row[0])


def count(conn, tenant_id: str, turn_id: str) -> int:
    """Statements counted so far for this turn of this tenant (0 when none)."""
    with connect.tenant_scope(conn, tenant_id):
        row = conn.execute(
            "SELECT statements FROM phase_b.turn_statements WHERE tenant_id = %s AND turn_id = %s",
            (tenant_id, turn_id)).fetchone()
    return int(row[0]) if row else 0


def cleanup(conn, tenant_id: str, *, now: datetime | None = None) -> int:
    """Delete this tenant's rows whose updated_at is older than LIMITS.turn_statements_ttl_hours
    before `now` (the store's clock when None). Return the number of rows deleted.

    Runs under tenant_scope; FORCE RLS keeps every other tenant's rows out of reach. A turn lasts at most
    max_wall_clock_seconds, so a row of an active turn is never that old. A TTL below 1 hour is refused."""
    ttl = LIMITS.turn_statements_ttl_hours
    if ttl < 1:
        raise ValueError("turn_statements_ttl_hours must be at least 1")
    with connect.tenant_scope(conn, tenant_id):
        return conn.execute(_CLEANUP, (tenant_id, now, ttl)).rowcount
