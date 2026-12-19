"""Flow-level security audit events (SEC-8): B7 policy denials and B5 clarify mismatches.

The caller holds the tenant scope (`connect.tenant_scope`), so the event can share a transaction
with the action it records. `security_audit` is append-only for the app role (SELECT, INSERT).
The payload holds codes and ids only: never question text, SQL, values or tokens.
"""
from __future__ import annotations

from typing import Literal

from psycopg.types.json import Jsonb

# owner Q2 (step 4b): the event names
Event = Literal["policy_denied", "clarify_mismatch", "session_owner_mismatch"]
EVENTS: frozenset[str] = frozenset({"policy_denied", "clarify_mismatch", "session_owner_mismatch"})


def write_event(conn, tenant_id: str, user_id: str | None, event: Event, payload: dict) -> None:
    """Insert one `security_audit` row inside the caller's tenant scope."""
    if event not in EVENTS:
        raise ValueError(f"unknown security_audit event: {event!r}")
    conn.execute(
        "INSERT INTO phase_b.security_audit (tenant_id, user_id, event, payload) "
        "VALUES (%s, %s, %s, %s)",
        (tenant_id, user_id, event, Jsonb(payload)))
