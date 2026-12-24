"""Step 17 (spec block EF 6.3): GET /home. Auth and B1 as on every new route; the page is made in flow/home.py."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from phase_b.api.common import Api, HttpError
from phase_b.flow import home
from phase_b.flow import saved_views as sv


def router(api: Api) -> APIRouter:
    out = APIRouter()

    @out.get("/home")
    async def get_home(request: Request):
        def run(token, user):
            ctx = api.load(user)
            if api.turn_deps is None:
                raise HttpError(404, "not_found")
            try:
                return home.page(api.turn_deps, ctx, request.query_params.get("area")).model_dump(mode="json"), {}
            except sv.Refused as e:
                raise HttpError(e.status, e.code) from None
        return await run_in_threadpool(api.handle, "api.home", request, run)

    return out
