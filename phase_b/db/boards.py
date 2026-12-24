"""Step 16: the dashboards of one user, with the pinned board and the start page (spec block EF 6.2, DSH-1, 2, 7).

Each function is one transaction with the tenant and the user of the token (UI-12); each query also names both. Writes
of one user run one after the other (`_one_writer`), so the revision, the limit and "is this view used on another
board" are decided on rows that nobody changes at the same time."""
from __future__ import annotations

import uuid
from typing import Callable

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from phase_b.config import LIMITS
from phase_b.contracts.ui_pages import Tile
from phase_b.db.user_scope import user_scope

SCHEMA_VERSION = 1
TitlesOf = Callable[[object, list[str]], dict[str, str]]       # (ctx, view ids) -> the titles of those that exist
_OWN = "tenant_id = %(tenant)s AND user_id = %(user)s"
_COLUMNS = """b.board_id, b.title, b.revision, b.tiles->'tiles' AS tiles, b.updated_at,
  coalesce(p.pinned_board_id = b.board_id, false) AS pinned,
  coalesce(p.start_board_id = b.board_id, false) AS start_page
  FROM phase_b.boards b LEFT JOIN phase_b.user_preferences p ON p.tenant_id = b.tenant_id AND p.user_id = b.user_id
  WHERE b.tenant_id = %(tenant)s AND b.user_id = %(user)s"""


class NotFound(Exception):
    """No such board of this user."""


class Conflict(Exception):
    """The revision is not the stored one."""


class LimitReached(Exception):
    pass


class UnknownView(Exception):
    """A new tile has a view that this user does not have."""


def _own(ctx, **more) -> dict:
    return {"tenant": ctx.tenant_id, "user": ctx.user.user_id, **more}


def _one_writer(conn, ctx) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                 (f"boards:{ctx.tenant_id}:{ctx.user.user_id}",))


def _stored(tiles: list[Tile]) -> Jsonb:
    return Jsonb({"schema_version": SCHEMA_VERSION,
                  "tiles": [t.model_copy(update={"tile_id": t.tile_id or uuid.uuid4().hex}).model_dump(mode="json")
                            for t in tiles]})


def _read(conn, ctx, board_id: str) -> dict:
    row = conn.cursor(row_factory=dict_row).execute(f"SELECT {_COLUMNS} AND b.board_id = %(board)s",
                                                    _own(ctx, board=board_id)).fetchone()
    if row is None:
        raise NotFound
    return row


def _refuse_unknown_views(ctx, tiles: list[Tile], titles_of: TitlesOf, stored: list[dict] = ()) -> None:
    """A tile that is already on the stored board may stay when its view is gone; a new one needs a view. Asked after
    `_one_writer`: the views of a deleted board go under the same lock, so none can go before the save."""
    there = {(t["tile_id"], t["view_id"]) for t in stored}
    new = list(dict.fromkeys(t.view_id for t in tiles if (t.tile_id, t.view_id) not in there))
    if new and not set(new) <= set(titles_of(ctx, new)):
        raise UnknownView


def list_all(conn, ctx) -> list[dict]:
    """Newest edit first."""
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        return conn.cursor(row_factory=dict_row).execute(
            f"SELECT {_COLUMNS} ORDER BY b.updated_at DESC, b.board_id", _own(ctx)).fetchall()


def read(conn, ctx, board_id: str) -> dict:
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        return _read(conn, ctx, board_id)


def create(conn, ctx, title: str, tiles: list[Tile], titles_of: TitlesOf) -> dict:
    board_id = uuid.uuid4().hex
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        _one_writer(conn, ctx)
        count = conn.execute(f"SELECT count(*) FROM phase_b.boards WHERE {_OWN}", _own(ctx)).fetchone()[0]
        if count >= LIMITS.max_boards:
            raise LimitReached
        _refuse_unknown_views(ctx, tiles, titles_of)
        conn.execute("INSERT INTO phase_b.boards (tenant_id, user_id, board_id, title, tiles) "
                     "VALUES (%(tenant)s, %(user)s, %(board)s, %(title)s, %(tiles)s)",
                     _own(ctx, board=board_id, title=title, tiles=_stored(tiles)))
        return _read(conn, ctx, board_id)


def save(conn, ctx, board_id: str, title: str, tiles: list[Tile], revision: int, titles_of: TitlesOf) -> dict:
    """DSH-2: the save with the stored revision wins; any other is a Conflict and changes nothing."""
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        _one_writer(conn, ctx)
        old = _read(conn, ctx, board_id)
        if old["revision"] != revision:
            raise Conflict
        _refuse_unknown_views(ctx, tiles, titles_of, old["tiles"])
        done = conn.execute(f"UPDATE phase_b.boards SET title = %(title)s, tiles = %(tiles)s, revision = revision + 1, "
                            f"updated_at = clock_timestamp() WHERE {_OWN} AND board_id = %(board)s "
                            "AND revision = %(revision)s",
                            _own(ctx, board=board_id, title=title, tiles=_stored(tiles), revision=revision))
        if done.rowcount != 1:
            raise Conflict
        return _read(conn, ctx, board_id)


def delete(conn, ctx, board_id: str, drop_views: Callable[[object, object, list[str]], None]) -> None:
    """Q-4: the board, the pin and the start page that point to it, and its saved views that no other board of this user
    uses: `drop_views(conn, ctx, view_ids)` runs in this transaction. A standard view ("std:") is not stored."""
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        _one_writer(conn, ctx)
        tiles = _read(conn, ctx, board_id)["tiles"]
        conn.execute(f"DELETE FROM phase_b.boards WHERE {_OWN} AND board_id = %(board)s", _own(ctx, board=board_id))
        conn.execute("UPDATE phase_b.user_preferences SET pinned_board_id = NULLIF(pinned_board_id, %(board)s), "
                     f"start_board_id = NULLIF(start_board_id, %(board)s) WHERE {_OWN}", _own(ctx, board=board_id))
        used = {r[0] for r in conn.execute("SELECT t->>'view_id' FROM phase_b.boards, "
                                           f"jsonb_array_elements(tiles->'tiles') t WHERE {_OWN}", _own(ctx))}
        views = dict.fromkeys(t["view_id"] for t in tiles)
        drop_views(conn, ctx, [v for v in views if v not in used and not v.startswith("std:")])


def pin(conn, ctx, board_id: str, pinned: bool) -> None:
    """One pinned board for each user. Un-pin of a board that is not the pinned one changes nothing."""
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        _one_writer(conn, ctx)
        _read(conn, ctx, board_id)
        if pinned:
            _prefer(conn, ctx, "pinned_board_id", board_id)
        else:
            conn.execute(f"UPDATE phase_b.user_preferences SET pinned_board_id = NULL WHERE {_OWN} "
                         "AND pinned_board_id = %(board)s", _own(ctx, board=board_id))


def set_start_page(conn, ctx, board_id: str | None) -> None:
    with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
        _one_writer(conn, ctx)
        if board_id is not None:
            _read(conn, ctx, board_id)
        _prefer(conn, ctx, "start_board_id", board_id)


def _prefer(conn, ctx, column: str, board_id: str | None) -> None:
    """`column` is a fixed name of this module, never input."""
    conn.execute(f"INSERT INTO phase_b.user_preferences (tenant_id, user_id, {column}) "
                 f"VALUES (%(tenant)s, %(user)s, %(board)s) "
                 f"ON CONFLICT (tenant_id, user_id) DO UPDATE SET {column} = EXCLUDED.{column}",
                 _own(ctx, board=board_id))
