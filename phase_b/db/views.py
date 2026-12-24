"""Step 15: the table saved_views. Every statement runs with tenant and user set (UI-12) and also names the user."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from typing import Callable

from psycopg.types.json import Jsonb

from phase_b.db.user_scope import user_scope


@dataclass(frozen=True)
class SavedView:
    view_id: str
    title: str
    area: str
    kind: str
    visual: dict
    plan: dict
    question_part: str
    model_version: int


_FIELDS = "view_id, title, area, kind, visual, plan, question_part, model_version"


def save(store_connect: Callable, ctx, view: SavedView) -> None:
    with closing(store_connect()) as conn, user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        conn.execute(
            f"INSERT INTO phase_b.saved_views (tenant_id, user_id, {_FIELDS}) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (ctx.tenant_id, ctx.user.user_id, view.view_id, view.title, view.area, view.kind, Jsonb(view.visual),
             Jsonb(view.plan), view.question_part, view.model_version))


def read(store_connect: Callable, ctx, view_id: str) -> SavedView | None:
    """None: no such view of this user (also the view of another user)."""
    with closing(store_connect()) as conn, user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        row = conn.execute(f"SELECT {_FIELDS} FROM phase_b.saved_views "
                           "WHERE tenant_id = %s AND user_id = %s AND view_id = %s",
                           (ctx.tenant_id, ctx.user.user_id, view_id)).fetchone()
    return None if row is None else SavedView(*row)


def titles(store_connect: Callable, ctx, view_ids: list[str]) -> list[tuple[str, str, dict]]:
    """(view id, stored title, plan) of the views of this user."""
    with closing(store_connect()) as conn, user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        return conn.execute("SELECT view_id, title, plan FROM phase_b.saved_views "
                            "WHERE tenant_id = %s AND user_id = %s AND view_id = ANY(%s)",
                            (ctx.tenant_id, ctx.user.user_id, view_ids)).fetchall()


def delete(conn, ctx, view_ids: list[str]) -> None:
    """Runs in the transaction of the caller (db/boards.py), which has the tenant and the user set."""
    conn.execute("DELETE FROM phase_b.saved_views WHERE tenant_id = %s AND user_id = %s AND view_id = ANY(%s)",
                 (ctx.tenant_id, ctx.user.user_id, view_ids))
