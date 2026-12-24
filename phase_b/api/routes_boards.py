"""Step 16 (spec block EF 6.2): dashboards, the pinned board and the start page. Each route runs B0 and B1; the body is
read by the model only after them. The storage and its rules are in db/boards.py."""
from __future__ import annotations

from contextlib import closing
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool

from phase_b.api.common import Api, HttpError
from phase_b.config import LIMITS
from phase_b.contracts.ui_pages import (Board, BoardCreate, BoardList, BoardSave, BoardSummary, Pinned, PreviewTile,
                                        StartPage)
from phase_b.db import boards, connect, views
from phase_b.flow import board_options, fmt, view_titles
from phase_b.index import policy

_PREVIEW = 2
_ERRORS = {boards.NotFound: (404, "not_found"), boards.Conflict: (409, "conflict"),
           boards.LimitReached: (422, "limit_reached"), boards.UnknownView: (422, "invalid_request")}


def titles_of(api: Api, ctx, view_ids: list[str]) -> dict[str, str]:
    """The title of each view that this user has, or that is an existing standard view; a missing id is absent."""
    return view_titles.titles_of(lambda: connect.connect_app(api.dbname), ctx, view_ids)


def drop_views(conn, ctx, view_ids: list[str]) -> None:
    """Delete the saved views of a deleted board, in its transaction."""
    views.delete(conn, ctx, view_ids)


def _within_limit(body: BoardCreate) -> None:
    if len(body.tiles) > LIMITS.max_blocks_per_board:
        raise HttpError(422, "limit_reached")


def _board(row: dict) -> dict:
    return Board(**{k: v for k, v in row.items() if k != "updated_at"}).model_dump(mode="json")


def _summaries(api: Api, ctx, rows: list[dict]) -> dict:
    tenant = policy.get_model(ctx.manifest).tenant
    zone = ZoneInfo(tenant.calendar.timezone)
    previews = [[t["view_id"] for t in row["tiles"][:_PREVIEW]] for row in rows]
    titles = titles_of(api, ctx, list(dict.fromkeys(v for preview in previews for v in preview)))     # once for the list
    out = [BoardSummary(
        board_id=row["board_id"], title=row["title"], block_count=len(row["tiles"]), pinned=row["pinned"],
        start_page=row["start_page"],
        edited_text="Edited " + fmt.local_date(row["updated_at"].astimezone(zone).date(), tenant.locale),
        preview=[PreviewTile(view_id=v, title=titles.get(v, "")) for v in preview])
        for row, preview in zip(rows, previews)]
    return BoardList(boards=out, options=board_options.options(ctx)).model_dump(mode="json")


def router(api: Api) -> APIRouter:
    r = APIRouter()

    def known(ctx, view_ids: list[str]) -> dict[str, str]:
        return titles_of(api, ctx, view_ids)

    async def run(step: str, request: Request, work, status: int = 200):
        """`work(conn, ctx, raw)` -> the reply body."""
        raw = await request.body()
        nul = any("\x00" in v for v in request.path_params.values())      # Postgres has no such text: no such id

        def call(token, user):
            ctx = api.load(user)
            if nul:
                raise HttpError(404, "not_found")
            try:
                with closing(connect.connect_app(api.dbname)) as conn:
                    return work(conn, ctx, raw), {}
            except tuple(_ERRORS) as e:
                raise HttpError(*_ERRORS[type(e)]) from None

        resp = await run_in_threadpool(api.handle, step, request, call)
        if resp.status_code != 200:
            return resp
        if status == 204:
            return Response(status_code=204)
        resp.status_code = status
        return resp

    @r.get("/boards")
    async def list_boards(request: Request):
        return await run("api.boards.list", request,
                         lambda conn, ctx, raw: _summaries(api, ctx, boards.list_all(conn, ctx)))

    @r.post("/boards")
    async def create_board(request: Request):
        def work(conn, ctx, raw):
            body = api.parse(BoardCreate, raw)
            _within_limit(body)
            return _board(boards.create(conn, ctx, body.title, body.tiles, known))
        return await run("api.boards.create", request, work, 201)

    @r.get("/boards/{board_id}")
    async def open_board(board_id: str, request: Request):
        return await run("api.boards.open", request,
                         lambda conn, ctx, raw: _board(boards.read(conn, ctx, board_id)))

    @r.put("/boards/{board_id}")
    async def save_board(board_id: str, request: Request):
        def work(conn, ctx, raw):
            body = api.parse(BoardSave, raw)
            _within_limit(body)
            return _board(boards.save(conn, ctx, board_id, body.title, body.tiles, body.revision, known))
        return await run("api.boards.save", request, work)

    @r.delete("/boards/{board_id}")
    async def delete_board(board_id: str, request: Request):
        return await run("api.boards.delete", request,
                         lambda conn, ctx, raw: boards.delete(conn, ctx, board_id, drop_views), 204)

    @r.put("/boards/{board_id}/pin")
    async def pin_board(board_id: str, request: Request):
        def work(conn, ctx, raw):
            body = api.parse(Pinned, raw)
            boards.pin(conn, ctx, board_id, body.pinned)
            return body.model_dump(mode="json")
        return await run("api.boards.pin", request, work)

    @r.put("/preferences/start-page")
    async def start_page(request: Request):
        def work(conn, ctx, raw):
            body = api.parse(StartPage, raw)
            boards.set_start_page(conn, ctx, body.board_id)
            return body.model_dump(mode="json")
        return await run("api.boards.start_page", request, work)

    return r
