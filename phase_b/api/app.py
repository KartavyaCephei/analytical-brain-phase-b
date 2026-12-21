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
import logging
import time
from datetime import UTC, datetime
from typing import Callable, Literal

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import model_validator

from phase_b.api import spans
from phase_b.api.fake_turn import fake_continue_clarify, fake_run_turn
from phase_b.contracts.base import Contract
from phase_b.contracts.response import TurnResponse
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.flow import b0_auth, b1_load
from phase_b.flow import b5_clarify as b5
from phase_b.offline import verdict as verdicts
from phase_b.flow import disclosures
from phase_b.tenant_tag import tenant_tag

log = logging.getLogger(__name__)
UNAUTHORIZED = {"detail": "unauthorized"}


class AskBody(Contract):
    question: str
    session_id: str | None = None


class ClarifyBody(Contract):
    clarify_state_id: str
    option_index: int | None = None
    option_label: str | None = None
    free_text: str | None = None
    session_id: str | None = None          # used by the real resume_turn (4c) to load the session

    @model_validator(mode="after")
    def _one(self):
        b5.ClarifyAnswer(option_index=self.option_index, option_label=self.option_label,
                         free_text=self.free_text)          # raises unless exactly one is given
        return self


class VerdictBody(Contract):
    turn_id: str
    verdict_target_id: str
    verdict: Literal["correct", "wrong_member", "wrong_time", "wrong_number", "should_clarify",
                     "policy_leak", "not_covered_ok", "not_covered_wrong"]
    note: str | None = None
    turn_rating: int | None = None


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
                     ask_turn=ask_turn, clarify_turn=clarify_turn)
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
               title: str = "Phase B API") -> FastAPI:
    """The routes, auth and spans shared by both factories. /ask calls `ask_turn`, /clarify calls
    `clarify_turn`: one function each, so there is exactly one resume path per app."""
    app = FastAPI(title=title, docs_url=None, redoc_url=None, openapi_url=None)
    export = span_exporter or spans.jsonl_exporter()

    def parse(model, raw: bytes):
        """Validate the body AFTER authentication, so an anonymous caller learns nothing."""
        try:
            return model.model_validate_json(raw)
        except ValueError:
            raise _Http(422, "invalid_request") from None

    def authenticate(request: Request) -> tuple[str, UserContext]:
        """Bearer token only. No token -> an empty string, which B0 refuses and audits."""
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        conn = connect.connect_app(dbname)
        try:
            return token, b0_auth.verify_token(token, public_key=public_key, audit_conn=conn)
        finally:
            conn.close()

    def handle(step: str, request: Request, work: Callable[[str, UserContext], tuple[dict, dict]]):
        """Run `work(token, user)`; emit one allowlisted span; map errors to fixed bodies."""
        t0, span, status_code, body = time.monotonic(), {"step": step}, 200, None
        try:
            token, user = authenticate(request)
            body, extra = work(token, user)
            span.update(extra, status="ok")
        except b0_auth.AuthRefused:
            status_code, body = 401, UNAUTHORIZED
            span.update(status="refused", error_code="unauthorized")
        except b0_auth.AuthConfigError:
            status_code, body = 503, {"detail": "server_misconfigured"}
            span.update(status="error", error_code="auth_config")
        except _Http as e:
            status_code, body = e.status, {"detail": e.code}
            span.update(status="refused" if e.status in (403, 409) else "error", error_code=e.code)
        except Exception as e:
            log.error("api error in %s: %s", step, type(e).__name__)   # class only: a message can hold a DSN or text
            status_code, body = 500, {"detail": "internal_error"}
            span.update(status="error", error_code="internal_error")
        span["latency_ms"] = int((time.monotonic() - t0) * 1000)
        export(spans.export_span(span))
        return JSONResponse(body, status_code=status_code)

    def turn_span(resp: TurnResponse, user: UserContext) -> dict:
        members = sorted({m for a in resp.answers if a.how_made for m in disclosures.public_definitions(a.how_made)})
        return {"route": ",".join(sorted({a.route for a in resp.answers})), "member_ids": members,
                "tokens_in": resp.metrics.tokens_in, "tokens_out": resp.metrics.tokens_out,
                "cost_usd": resp.metrics.cost_usd, "tags": [tenant_tag(user.tenant_id)]}

    @app.post("/ask")
    async def ask(request: Request):
        raw = await request.body()

        def work(token, user):
            resp = ask_turn(token, user, parse(AskBody, raw))
            return resp.model_dump(mode="json"), turn_span(resp, user)
        return await run_in_threadpool(handle, "api.ask", request, work)

    @app.post("/clarify")
    async def clarify(request: Request):
        raw = await request.body()

        def work(token, user):
            resp = clarify_turn(token, user, parse(ClarifyBody, raw))
            return resp.model_dump(mode="json"), turn_span(resp, user)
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

    return app


class _Http(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code
