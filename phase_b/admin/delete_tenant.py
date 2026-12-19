"""SEC-11: remove every trace of one tenant. Runs ONLY as the admin role.

Why admin: every tenant table has FORCE ROW LEVEL SECURITY and no owner policy, so
`phase_b_owner` (and `phase_b_app`) see 0 rows and would delete nothing while reporting success.
The admin DSN is used by the offline CLI and the migration tools only, never by the runtime API.

Order: (1) Langfuse traces by tenant tag (if it fails, the database is untouched and the call can be
repeated); (2) one database transaction: delete from every table with a `tenant_id` column and
from every LangGraph checkpoint table (exact prefix `thread_id = '<tenant>:...'` through
`starts_with`, the tenant as a parameter, never LIKE); (3) assert 0 rows remain; (4) write ONE
`deletion_log` row. The row holds a keyed hash of the tenant (HMAC-SHA256 with the server secret
PHASE_B_AUDIT_HMAC_KEY, prefix "deletion_log:"), table names and counts. No client value."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
from typing import Callable

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from phase_b import config
from phase_b.flow import b0_auth

log = logging.getLogger(__name__)
SCHEMA = "phase_b"
LOG_TABLE = "deletion_log"
CHECKPOINT_SCHEMAS = ("phase_b", "public")   # LangGraph saver tables live in the connection's schema
MAX_LANGFUSE_PAGES = 1000


class NotAdminRole(Exception):
    pass


def tenant_tag(tenant_id: str) -> str:
    """The Langfuse tag the tracer (Step 4f) must put on every trace of this tenant."""
    return f"tenant:{tenant_id}"


def langfuse_delete_by_tenant_tag(tenant_id: str) -> None:
    """Delete all Langfuse traces that carry the tenant tag. No keys -> no-op (local mode)."""
    import httpx
    if not config.LANGFUSE_ENABLED:
        log.info("langfuse disabled: nothing to delete")
        return
    host = os.environ.get("LANGFUSE_HOST", "https://cloud.langfuse.com").rstrip("/")
    auth = (os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"])
    with httpx.Client(base_url=host, auth=auth, timeout=30) as http:
        for _ in range(MAX_LANGFUSE_PAGES):
            r = http.get("/api/public/traces", params={"tags": tenant_tag(tenant_id), "limit": 100})
            r.raise_for_status()
            # never trust the server's filter: delete only traces that carry the exact tag
            ids = [t["id"] for t in r.json().get("data", [])
                   if tenant_tag(tenant_id) in (t.get("tags") or [])]
            if not ids:
                return
            http.request("DELETE", "/api/public/traces", json={"traceIds": ids}).raise_for_status()
        raise RuntimeError("langfuse deletion did not finish within the page cap")


def tenant_hash(tenant_id: str) -> str:
    key = b0_auth._audit_hmac_key()
    return hmac.new(key.encode("utf-8"), b"deletion_log:" + tenant_id.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def _require_admin(conn) -> None:
    row = conn.execute("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
                       ).fetchone()
    if not row or not row[0]:
        raise NotAdminRole("delete_tenant needs the admin role (it must bypass RLS)")


def _tables(conn, column: str, schemas: tuple[str, ...]) -> list[tuple[str, str]]:
    """(schema, base table) that has `column`; views are left out."""
    return [(r[0], r[1]) for r in conn.execute(
        "SELECT c.table_schema, c.table_name FROM information_schema.columns c "
        "JOIN information_schema.tables t USING (table_schema, table_name) "
        "WHERE t.table_type = 'BASE TABLE' AND c.table_schema = ANY(%s) AND c.column_name = %s "
        "ORDER BY 1, 2", (list(schemas), column))]


def _count(conn, schema: str, table: str, where: sql.Composable, param: str) -> int:
    q = sql.SQL("SELECT count(*) FROM {}.{} WHERE ").format(
        sql.Identifier(schema), sql.Identifier(table)) + where
    return conn.execute(q, (param,)).fetchone()[0]


def delete_tenant(conn: psycopg.Connection, tenant_id: str, *,
                  langfuse_delete: Callable[[str], None] = langfuse_delete_by_tenant_tag) -> dict:
    """Delete the tenant. `conn` must be an admin connection (superuser or BYPASSRLS), idle."""
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("tenant_id must not be empty")
    if not re.fullmatch(config.TENANT_ID_PATTERN, tenant_id):   # no ':' -> prefixes cannot overlap
        raise ValueError("tenant_id has an invalid form")
    digest = tenant_hash(tenant_id)                      # fail early on a missing secret
    with conn.transaction():
        _require_admin(conn)
    if not conn.autocommit:      # else the caller could roll back after Langfuse is already gone
        raise ValueError("delete_tenant needs an autocommit connection")
    langfuse_delete(tenant_id)

    by_tenant = sql.SQL("tenant_id = %s")
    by_thread = sql.SQL("starts_with(thread_id, %s || ':')")
    with conn.transaction():
        _require_admin(conn)
        plan = [(sc, t, by_tenant) for sc, t in _tables(conn, "tenant_id", (SCHEMA,))]
        plan += [(sc, t, by_thread) for sc, t in _tables(conn, "thread_id", CHECKPOINT_SCHEMAS)]
        for sc, t, _w in plan:   # block concurrent writers until we commit (no row can slip in)
            conn.execute(sql.SQL("LOCK TABLE {}.{} IN SHARE ROW EXCLUSIVE MODE").format(
                sql.Identifier(sc), sql.Identifier(t)))
        deleted: dict[str, int] = {}
        for sc, table, where in plan:
            q = sql.SQL("DELETE FROM {}.{} WHERE ").format(
                sql.Identifier(sc), sql.Identifier(table)) + where
            deleted[f"{sc}.{table}"] = conn.execute(q, (tenant_id,)).rowcount
        remaining = {f"{sc}.{t}": _count(conn, sc, t, where, tenant_id) for sc, t, where in plan}
        if any(remaining.values()):
            raise RuntimeError("rows remain after delete_tenant; rolled back")
        conn.execute(
            sql.SQL("INSERT INTO {}.{} (tenant_hash, tables_cleared, row_counts) "
                    "VALUES (%s, %s, %s)").format(sql.Identifier(SCHEMA), sql.Identifier(LOG_TABLE)),
            (digest, Jsonb(sorted(deleted)), Jsonb({"deleted": deleted, "remaining": remaining})))
    return {"deleted": deleted, "remaining": remaining}
