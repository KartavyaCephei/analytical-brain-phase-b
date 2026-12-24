"""Auth, errors and spans that every route shares (moved out of app.py). One `Api` per app; a feature file gets it in
`router(api)`. After B0 a new route runs B1: `api.load(user)` (spec block EF 2.2)."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable, Literal

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator

from phase_b.api import spans
from phase_b.contracts.base import Contract
from phase_b.contracts.response import TurnResponse
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.flow import b0_auth, b1_load, disclosures
from phase_b.flow import b5_clarify as b5
from phase_b.tenant_tag import tenant_tag

log = logging.getLogger("phase_b.api.app")
SESSION_ID = r"^[A-Za-z0-9_-]{1,64}$"       # 5.1.2
UNAUTHORIZED = {"detail": "unauthorized"}


class AskBody(Contract):
    question: str
    session_id: str | None = Field(None, pattern=SESSION_ID)


class ClarifyBody(Contract):
    clarify_state_id: str
    option_index: int | None = None
    option_label: str | None = None
    free_text: str | None = None
    session_id: str | None = Field(None, pattern=SESSION_ID)     # used by the real resume_turn (4c) to load the session

    @model_validator(mode="after")
    def _one(self):
        b5.ClarifyAnswer(option_index=self.option_index, option_label=self.option_label,
                         free_text=self.free_text)          # raises unless exactly one is given
        return self


class VerdictBody(Contract):
    turn_id: str
    verdict_target_id: str
    # "clear" deletes the user's own verdict (offline/verdict.py)
    verdict: Literal["correct", "wrong", "clear", "wrong_member", "wrong_time", "wrong_number", "should_clarify",
                     "policy_leak", "not_covered_ok", "not_covered_wrong"]
    note: str | None = Field(None, max_length=500)
    turn_rating: int | None = None


class HttpError(Exception):
    """`raise HttpError(status, code)` inside `work`: the body is {"detail": code} (spec block EF 2.2)."""
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


@dataclass
class Api:
    dbname: str
    public_key: str
    span_exporter: Callable[[dict], None] | None = None
    turn_deps: object | None = None          # the served app: flow.turn.TurnDeps; the test app: None

    def __post_init__(self):
        self.export = self.span_exporter or spans.jsonl_exporter()

    def parse(self, model, raw: bytes):
        """Validate the body AFTER authentication, so an anonymous caller learns nothing."""
        try:
            return model.model_validate_json(raw)
        except ValueError:
            raise HttpError(422, "invalid_request") from None

    def authenticate(self, request: Request) -> tuple[str, UserContext]:
        """Bearer token only. No token -> an empty string, which B0 refuses and audits."""
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        conn = connect.connect_app(self.dbname)
        try:
            return token, b0_auth.verify_token(token, public_key=self.public_key, audit_conn=conn)
        finally:
            conn.close()

    def load(self, user: UserContext, session_id: str | None = None) -> b1_load.LoadedContext:
        """B1. A refusal (zero grants) is 403 no_access; no published model is 503."""
        conn = connect.connect_app(self.dbname)
        try:
            return b1_load.load(conn, user, session_id=session_id)
        except b1_load.LoadRefused as e:
            if e.reason == "no_published_model":
                raise HttpError(503, "no_published_model") from None
            raise HttpError(403, "no_access") from None
        finally:
            conn.close()

    def handle(self, step: str, request: Request, work: Callable[[str, UserContext], tuple[dict, dict]]):
        """Run `work(token, user)` -> (reply body, span fields); emit one allowlisted span; map errors to fixed
        bodies."""
        t0, span, status_code, body = time.monotonic(), {"step": step}, 200, None
        try:
            token, user = self.authenticate(request)
            body, extra = work(token, user)
            span.update(extra, status="ok")
        except b0_auth.AuthRefused:
            status_code, body = 401, UNAUTHORIZED
            span.update(status="refused", error_code="unauthorized")
        except b0_auth.AuthConfigError:
            status_code, body = 503, {"detail": "server_misconfigured"}
            span.update(status="error", error_code="auth_config")
        except HttpError as e:
            status_code, body = e.status, {"detail": e.code}
            span.update(status="refused" if e.status in (403, 409) else "error", error_code=e.code)
        except Exception as e:
            log.error("api error in %s: %s", step, type(e).__name__)   # class only: a message can hold a DSN or text
            status_code, body = 500, {"detail": "internal_error"}
            span.update(status="error", error_code="internal_error")
        span["latency_ms"] = int((time.monotonic() - t0) * 1000)
        self.export(spans.export_span(span))
        return JSONResponse(body, status_code=status_code)

    def turn_span(self, resp: TurnResponse, user: UserContext) -> dict:
        members = sorted({m for a in resp.answers if a.how_made for m in disclosures.public_definitions(a.how_made)})
        return {"route": ",".join(sorted({a.route for a in resp.answers})), "member_ids": members,
                "tokens_in": resp.metrics.tokens_in, "tokens_out": resp.metrics.tokens_out,
                "cost_usd": resp.metrics.cost_usd, "tags": [tenant_tag(user.tenant_id)]}
