"""Step 16: the watch rules of one user (spec block EF 6.2, DSH-8, UI-15).

Each function is one transaction with the tenant and the user of the token (UI-12); each query also names both. What the
user may watch is decided by flow/watch.py, not here."""
from __future__ import annotations

import uuid
from decimal import Decimal

from psycopg.rows import dict_row

from phase_b.config import LIMITS
from phase_b.contracts.ui_pages import WatchRuleBody
from phase_b.db.user_scope import user_scope

_OWN = "tenant_id = %(tenant)s AND user_id = %(user)s"
_COLUMNS = "rule_id, area, measure, scope_value, above, limit_value, enabled"


class NotFound(Exception):
    """No such rule of this user."""


class LimitReached(Exception):
    pass


def _own(ctx, **more) -> dict:
    return {"tenant": ctx.tenant_id, "user": ctx.user.user_id, **more}


def _row(body: WatchRuleBody) -> dict:
    return {**body.model_dump(exclude={"limit"}), "limit_value": Decimal(str(body.limit))}


def list_all(conn, ctx) -> list[dict]:
    """In creation order."""
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        return conn.cursor(row_factory=dict_row).execute(
            f"SELECT {_COLUMNS} FROM phase_b.watch_rules WHERE {_OWN} ORDER BY created_at, rule_id",
            _own(ctx)).fetchall()


def create(conn, ctx, body: WatchRuleBody) -> dict:
    row = {"rule_id": uuid.uuid4().hex, **_row(body)}
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        # creates of one user run one after the other, so the count cannot pass the limit
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                     (f"watch:{ctx.tenant_id}:{ctx.user.user_id}",))
        count = conn.execute(f"SELECT count(*) FROM phase_b.watch_rules WHERE {_OWN}", _own(ctx)).fetchone()[0]
        if count >= LIMITS.max_watch_rules:
            raise LimitReached
        conn.execute(f"INSERT INTO phase_b.watch_rules (tenant_id, user_id, {_COLUMNS}) VALUES (%(tenant)s, %(user)s, "
                     "%(rule_id)s, %(area)s, %(measure)s, %(scope_value)s, %(above)s, %(limit_value)s, %(enabled)s)",
                     _own(ctx, **row))
    return row


def update(conn, ctx, rule_id: str, body: WatchRuleBody) -> dict:
    row = {"rule_id": rule_id, **_row(body)}
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        done = conn.execute("UPDATE phase_b.watch_rules SET area = %(area)s, measure = %(measure)s, "
                            "scope_value = %(scope_value)s, above = %(above)s, limit_value = %(limit_value)s, "
                            f"enabled = %(enabled)s WHERE {_OWN} AND rule_id = %(rule_id)s", _own(ctx, **row))
        if done.rowcount != 1:
            raise NotFound
    return row


def delete(conn, ctx, rule_id: str) -> None:
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        done = conn.execute(f"DELETE FROM phase_b.watch_rules WHERE {_OWN} AND rule_id = %(rule_id)s",
                            _own(ctx, rule_id=rule_id))
        if done.rowcount != 1:
            raise NotFound
