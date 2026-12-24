"""Step 7 API: POST /ask, /clarify, /verdict. Signed-token auth only (B0, SEC-6): there is no other
login path, no header that names a tenant or user, no bypass. The tenant and user come ONLY from
the verified token. Refusals are audited by B0 (one `security_audit` row) and answered with a
fixed body that gives no reason. Internal errors give a fixed body too (no DSN, no SQL).

Two factories, one resume path each:
- `create_app(..., turn_deps=...)`: the SERVED app. /ask runs the real 4c `run_turn`, /clarify the real 4c
  `resume_turn` (which alone resumes the clarify state: b5.resume runs once per reply). `turn_deps` is required.
- `create_test_app(...)`: tests and the UI demo only. The stand-ins of `fake_turn.py`; /clarify resumes with
  b5.resume and hands the result to the stand-in `continue_clarify`, which must never resume again."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool

from phase_b.api import (routes_boards, routes_conversations, routes_evidence, routes_home, routes_me,
                         routes_progress, routes_views, routes_watch)
from phase_b.api.common import UNAUTHORIZED, Api, AskBody, ClarifyBody, HttpError as _Http, VerdictBody
from phase_b.api.fake_turn import fake_continue_clarify, fake_run_turn
from phase_b.contracts.response import TurnResponse
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.flow import b1_load, viewer
from phase_b.flow import b5_clarify as b5
from phase_b.offline import verdict as verdicts

__all__ = ["AskBody", "ClarifyBody", "VerdictBody", "UNAUTHORIZED", "create_app", "create_test_app"]
# one router file per feature
_FEATURES = (routes_me, routes_evidence, routes_progress, routes_conversations, routes_views, routes_boards,
             routes_watch, routes_home)


def create_app(*, dbname: str, public_key: str, turn_deps,
               span_exporter: Callable[[dict], None] | None = None) -> FastAPI:
    """The served app: /ask and /clarify call the real 4c run_turn / resume_turn with `turn_deps`
    (a phase_b.flow.turn.TurnDeps). There is no default and no fallback to the stand-ins."""
    if turn_deps is None:
        raise ValueError("turn_deps is required: the served app runs the real run_turn / resume_turn "
                         "(tests use create_test_app)")

    def ask_turn(token: str, user: UserContext, body: AskBody) -> TurnResponse:
        from phase_b.flow import turn as flow_turn          # heavy import: only when a turn runs
        return asyncio.run(flow_turn.run_turn(token, body.question, body.session_id, deps=turn_deps))

    def clarify_turn(token: str, user: UserContext, body: ClarifyBody) -> TurnResponse:
        """4c resume_turn does the whole resume (B1, the session check, b5.resume ONCE, the card). Its
        refusal card (policy_denied) is the same for a wrong user, an unknown id, an expired or a used
        state, so the caller gets one fixed 403 and learns nothing about which."""
        from phase_b.flow import turn as flow_turn
        answer = b5.ClarifyAnswer(option_index=body.option_index, option_label=body.option_label,
                                  free_text=body.free_text)
        resp = asyncio.run(flow_turn.resume_turn(token, body.clarify_state_id, answer,
                                                 deps=turn_deps, session_id=body.session_id))
        if [a.status for a in resp.answers] == ["policy_denied"]:
            raise _Http(403, "invalid_clarify_state")
        return resp

    app = _build_app(dbname=dbname, public_key=public_key, span_exporter=span_exporter,
                     ask_turn=ask_turn, clarify_turn=clarify_turn, turn_deps=turn_deps)
    app.state.turn_deps = turn_deps
    return app


def create_test_app(*, dbname: str, public_key: str,
                    run_turn: Callable[[str, str, str | None], TurnResponse] = fake_run_turn,
                    continue_clarify: Callable = fake_continue_clarify,
                    span_exporter: Callable[[dict], None] | None = None) -> FastAPI:
    """Tests and the UI demo only: the stand-ins of fake_turn.py. Never served. /clarify resumes the state
    with b5.resume (one time) and hands the result to `continue_clarify(token, result)`, which must not
    resume again (a continuation that calls resume_turn would consume the state twice: already_used)."""

    def ask_turn(token: str, user: UserContext, body: AskBody) -> TurnResponse:
        return run_turn(token, body.question, body.session_id)

    def clarify_turn(token: str, user: UserContext, body: ClarifyBody) -> TurnResponse:
        conn = connect.connect_app(dbname)
        try:
            try:
                ctx = b1_load.load(conn, user)
            except b1_load.LoadRefused:
                raise _Http(403, "invalid_clarify_state") from None
            result = b5.resume(conn, ctx, body.clarify_state_id, b5.ClarifyAnswer(
                option_index=body.option_index, option_label=body.option_label,
                free_text=body.free_text), now=datetime.now(UTC))
        finally:
            conn.close()
        if result.outcome == "refused":     # mismatch was audited inside resume()
            raise _Http({"invalid_clarify_state": 403, "unknown_option": 422}.get(result.code, 409),
                        result.code)
        if result.outcome == "error":
            raise _Http(500, result.code)
        return continue_clarify(token, result)

    return _build_app(dbname=dbname, public_key=public_key, span_exporter=span_exporter,
                      ask_turn=ask_turn, clarify_turn=clarify_turn, title="Phase B test API (stand-ins)")


def _build_app(*, dbname: str, public_key: str, span_exporter: Callable[[dict], None] | None,
               ask_turn: Callable[[str, UserContext, AskBody], TurnResponse],
               clarify_turn: Callable[[str, UserContext, ClarifyBody], TurnResponse],
               title: str = "Phase B API", turn_deps=None) -> FastAPI:
    """The routes, auth and spans shared by both factories. /ask calls `ask_turn`, /clarify calls
    `clarify_turn`: one function each, so there is exactly one resume path per app."""
    app = FastAPI(title=title, docs_url=None, redoc_url=None, openapi_url=None)
    api = Api(dbname=dbname, public_key=public_key, span_exporter=span_exporter, turn_deps=turn_deps)
    parse, handle = api.parse, api.handle

    @app.post("/ask")
    async def ask(request: Request):
        raw = await request.body()

        def work(token, user):
            resp = ask_turn(token, user, parse(AskBody, raw))
            return viewer.for_viewer(resp.model_dump(mode="json"), user), api.turn_span(resp, user)
        return await run_in_threadpool(handle, "api.ask", request, work)

    @app.post("/clarify")
    async def clarify(request: Request):
        raw = await request.body()

        def work(token, user):
            resp = clarify_turn(token, user, parse(ClarifyBody, raw))
            return viewer.for_viewer(resp.model_dump(mode="json"), user), api.turn_span(resp, user)
        return await run_in_threadpool(handle, "api.clarify", request, work)

    @app.post("/verdict")
    async def verdict(request: Request):
        raw = await request.body()

        def work(token, user):
            body = parse(VerdictBody, raw)
            conn = connect.connect_app(dbname)
            try:
                verdicts.record(conn, user.tenant_id, user.user_id, body.turn_id,
                                body.verdict_target_id, body.verdict, body.note)
                if body.turn_rating is not None:
                    verdicts.rate_turn(conn, user.tenant_id, user.user_id, body.turn_id,
                                       body.turn_rating)
            except verdicts.VerdictRefused:
                raise _Http(403, "verdict_refused") from None
            except ValueError:
                raise _Http(422, "invalid_request") from None
            finally:
                conn.close()
            return {"ok": True}, {"route": body.verdict}
        return await run_in_threadpool(handle, "api.verdict", request, work)

    for feature in _FEATURES:
        app.router.routes.extend(feature.router(api).routes)     # flat: include_router hides the paths from app.routes
    return app
