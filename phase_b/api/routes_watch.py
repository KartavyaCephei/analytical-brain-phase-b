"""Step 16 (spec block EF 6.2): the watchlist."""
from __future__ import annotations

import asyncio
from contextlib import closing

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool

from phase_b.api.common import Api, HttpError
from phase_b.contracts.ui import ViewRun
from phase_b.contracts.ui_pages import WatchRuleBody, WatchRules
from phase_b.db import connect
from phase_b.db import watch as store
from phase_b.engine import hidden
from phase_b.flow import saved_views, watch


def run_plan(api: Api, ctx, plan) -> float | None:
    """The one number of a plan, run as a saved view: no AI, the rights of `ctx.user`, the result cache (SAV-2, 3, 7).
    None: no data. A run that failed raises, and the rule is "unavailable"."""
    if api.turn_deps is None:
        raise RuntimeError("no engine")
    ran = asyncio.run(saved_views.run_card(api.turn_deps, ctx, plan.model_copy(update={"question_span": ""}),
                                           ViewRun(), now=api.turn_deps.now()))
    status = ran if isinstance(ran, str) else saved_views.status_of(ran.card)
    if status == "empty":
        return None
    if status != "ok":
        raise RuntimeError(status)
    shaped, = ran.shaped.values()
    value = hidden.number(shaped.rows[0].get(plan.query_plans[0].measures[0])) if shaped.rows else None
    return None if value is None else float(value)


def router(api: Api) -> APIRouter:
    out = APIRouter()

    async def answer(step: str, request: Request, work, status: int = 200):
        """`work(conn, ctx, raw) -> reply`, after B0 and B1; `status`: the status of success (204: no body)."""
        raw = await request.body()
        nul = any("\x00" in v for v in request.path_params.values())      # Postgres has no such text: no such id

        def run(token, user):
            ctx = api.load(user)
            if nul:
                raise HttpError(404, "not_found")
            with closing(connect.connect_app(api.dbname)) as conn:
                try:
                    return work(conn, ctx, raw), {}
                except store.NotFound:
                    raise HttpError(404, "not_found") from None
                except store.LimitReached:
                    raise HttpError(422, "limit_reached") from None

        res = await run_in_threadpool(api.handle, step, request, run)
        if res.status_code != 200 or status == 200:
            return res
        if status == 204:
            return Response(status_code=204)
        res.status_code = status
        return res

    def body_of(conn, ctx, raw) -> tuple[WatchRuleBody, watch.Sight]:
        body, sight = api.parse(WatchRuleBody, raw), watch.look(conn, ctx)
        if not watch.allowed(sight, body):          # unknown, hidden and not offered give the same reply
            raise HttpError(422, "invalid_request")
        return body, sight

    @out.get("/watch-rules")
    async def list_rules(request: Request):
        def work(conn, ctx, raw):
            sight = watch.look(conn, ctx)
            rules = [watch.shown(sight, r) for r in store.list_all(conn, ctx)]
            return WatchRules(rules=rules, options=watch.options(sight)).model_dump(mode="json")
        return await answer("api.watch.list", request, work)

    @out.post("/watch-rules")
    async def create(request: Request):
        def work(conn, ctx, raw):
            body, sight = body_of(conn, ctx, raw)
            return watch.shown(sight, store.create(conn, ctx, body)).model_dump(mode="json")
        return await answer("api.watch.create", request, work, 201)

    @out.post("/watch-rules/check")
    async def check(request: Request):
        def work(conn, ctx, raw):
            sight = watch.look(conn, ctx)
            rules = store.list_all(conn, ctx)
            return watch.check(ctx, rules, lambda c, plan: run_plan(api, c, plan), sight).model_dump(mode="json")
        return await answer("api.watch.check", request, work)

    @out.put("/watch-rules/{rule_id}")
    async def change(rule_id: str, request: Request):
        def work(conn, ctx, raw):
            body, sight = body_of(conn, ctx, raw)
            return watch.shown(sight, store.update(conn, ctx, rule_id, body)).model_dump(mode="json")
        return await answer("api.watch.change", request, work)

    @out.delete("/watch-rules/{rule_id}")
    async def delete(rule_id: str, request: Request):
        def work(conn, ctx, raw):
            store.delete(conn, ctx, rule_id)
            return {}
        return await answer("api.watch.delete", request, work, 204)

    return out
