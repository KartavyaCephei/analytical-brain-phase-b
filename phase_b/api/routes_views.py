"""Step 15 (spec block EF 6.1): POST /views, POST /views/{view_id}/run, GET .../extras, GET /values. Auth and B1 as on
every new route; what a user may see is decided in flow/saved_views.py and flow/standard_views.py."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from phase_b.api.common import Api, HttpError
from phase_b.contracts.ui import (ExtraBlock, ExtrasReply, ValueChoice, ValuesReply, ViewCreate, ViewCreated, ViewRun)
from phase_b.db import views as db_views
from phase_b.flow import saved_views as sv
from phase_b.flow import standard_views as std


def _create(deps, ctx, body: ViewCreate) -> ViewCreated:
    if body.standard is None:
        view_id, title, fixed = sv.create(deps, ctx, turn_id=body.turn_id, card_id=body.card_id, listed=body.list,
                                          index=body.index, chart_kind=body.chart_kind)
        return ViewCreated(view_id=view_id, title=title, fixed_period=fixed)
    need = std.setting(ctx, body.area, body.standard)
    if need is None or body.standard == "ranking_detail" \
            or body.standard == "main" or not std.may_see(ctx, body.area, need):
        raise sv.Refused(*sv.NOT_FOUND)
    return ViewCreated(view_id=f"std:{body.area}:{body.standard}", title=std.title_of(ctx, body.standard, need),
                       fixed_period=False)


async def _run(deps, ctx, view_id: str, body: ViewRun):
    """view_id: a stored id, "std:<area>:<kind>" or "x:<turn_id>:<card_id>:<kind>"."""
    parts = view_id.split(":", 2) if view_id.startswith("std:") else view_id.split(":")   # "metric:<measure id>"
    if parts[0] == "std" and len(parts) == 3:
        return await std.run_std(deps, ctx, view_id, parts[1], parts[2], body)
    if parts[0] == "x" and len(parts) == 4:
        return await std.run_extra(deps, ctx, view_id, parts[1], parts[2], parts[3], body)
    view = db_views.read(deps.store_connect, ctx, view_id)
    if view is None:                                  # also the view of another user: the same body
        raise sv.Refused(*sv.NOT_FOUND)
    return await sv.run_pinned(deps, ctx, view, body)


def router(api: Api) -> APIRouter:
    out = APIRouter()

    async def answer(request: Request, work):
        """`work(deps, ctx) -> reply`: auth, then B1; a refusal of a view is the fixed error body."""
        def run(token, user):
            ctx = api.load(user)
            if api.turn_deps is None:
                raise HttpError(404, "not_found")
            try:
                return work(api.turn_deps, ctx).model_dump(mode="json"), {}
            except sv.Refused as e:
                raise HttpError(e.status, e.code) from None
        return await run_in_threadpool(api.handle, "api.views", request, run)

    @out.post("/views")
    async def create(request: Request):
        raw = await request.body()
        res = await answer(request, lambda deps, ctx: _create(deps, ctx, api.parse(ViewCreate, raw)))
        if res.status_code == 200:
            res.status_code = 201
        return res

    @out.post("/views/{view_id}/run")
    async def run_view(view_id: str, request: Request):
        raw = await request.body()
        return await answer(request,
                            lambda deps, ctx: asyncio.run(_run(deps, ctx, view_id, api.parse(ViewRun, raw))))

    @out.get("/turns/{turn_id}/cards/{card_id}/extras")
    async def extra_blocks(turn_id: str, card_id: str, request: Request):
        def work(deps, ctx):
            found = std.extras(deps, ctx, turn_id, card_id)
            return ExtrasReply(blocks=[ExtraBlock(view_id=v, title=title, load=load) for _, v, title, load in found])
        return await answer(request, work)

    @out.get("/values")
    async def values(request: Request):
        area, dimension = request.query_params.get("area"), request.query_params.get("dimension")

        def work(deps, ctx):
            if not area or not dimension:
                raise HttpError(422, "invalid_request")
            label, found, cut = asyncio.run(sv.values(deps, ctx, area, dimension))
            return ValuesReply(label=label, values=[ValueChoice(value=v, label=v) for v in found], truncated=cut)
        return await answer(request, work)

    return out
