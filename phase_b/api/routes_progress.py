"""Step 13 (spec block EF 5.3): POST /ask/stream, /clarify/stream. One JSON object per line.

Auth, body and B1 errors come before the stream, with their status (PRG-2). The turn runs in a thread of its own, so
that it goes on and is stored when the browser leaves (PRG-7). An error after the start is a last line with a code."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

from phase_b.api import spans
from phase_b.api.common import UNAUTHORIZED, Api, AskBody, ClarifyBody, HttpError
from phase_b.flow import b0_auth, viewer
from phase_b.flow import b5_clarify as b5
from phase_b.flow.progress import StreamProgress

log = logging.getLogger("phase_b.api.app")
POLL_SECONDS = 0.02
MAX_TURNS_AT_ONCE = 40                  # as the server's thread pool for /ask; a later turn waits
_TURNS = ThreadPoolExecutor(max_workers=MAX_TURNS_AT_ONCE, thread_name_prefix="turn-stream")


def router(api: Api) -> APIRouter:
    out = APIRouter()

    def before(model, request: Request, raw: bytes):
        """(token, user, body), or raises. B1 runs here: zero grants is 403 before any line."""
        token, user = api.authenticate(request)
        body = api.parse(model, raw)
        api.load(user)
        return token, user, body

    def run(token, body, deps):
        from phase_b.flow import turn                       # heavy import: only when a turn runs
        if isinstance(body, AskBody):
            return asyncio.run(turn.run_turn(token, body.question, body.session_id, deps=deps))
        answer = b5.ClarifyAnswer(option_index=body.option_index, option_label=body.option_label,
                                  free_text=body.free_text)
        return asyncio.run(turn.resume_turn(token, body.clarify_state_id, answer, deps=deps,
                                            session_id=body.session_id))

    def start(step: str, token, user, body):
        """The turn in a thread of the pool: it goes on when the request ends. Returns (progress, done, `last`: the
        last line when done)."""
        progress = StreamProgress(listen=True)
        deps = dataclasses.replace(api.turn_deps, progress=progress)
        done, last = threading.Event(), []

        def work():
            started, span, code = time.monotonic(), {"step": step}, None
            try:
                resp = run(token, body, deps)
                if isinstance(body, ClarifyBody) and [a.status for a in resp.answers] == ["policy_denied"]:
                    code, status = "invalid_clarify_state", "refused"
                else:
                    reply = viewer.for_viewer(resp.model_dump(mode="json"), user)
                    last.append(json.dumps({"type": "done", "response": reply}))
                    span.update(api.turn_span(resp, user), status="ok")
            except b0_auth.AuthRefused:
                code, status = "unauthorized", "refused"
            except Exception as e:      # noqa: BLE001 - class only: a message can hold a DSN or text
                log.error("api error in %s: %s", step, type(e).__name__)
                code, status = "internal_error", "error"
            try:
                if code is not None:
                    last.append(json.dumps({"type": "error", "code": code}))
                    span.update(status=status, error_code=code)
                span["latency_ms"] = int((time.monotonic() - started) * 1000)
                api.export(spans.export_span(span))
            finally:
                done.set()

        _TURNS.submit(work)
        return progress, done, last

    async def lines(progress, done, last):
        try:
            while True:
                finished = done.is_set()            # read first: every line of the turn is then in the queue
                line = progress.take()
                if line is not None:
                    yield line + "\n"
                elif finished:
                    break
                else:
                    await asyncio.sleep(POLL_SECONDS)
            for line in last:
                yield line + "\n"
        finally:
            progress.close()

    async def stream(step: str, model, request: Request):
        raw = await request.body()
        try:
            if api.turn_deps is None:
                raise HttpError(404, "not_found")
            token, user, body = await run_in_threadpool(before, model, request, raw)
        except b0_auth.AuthRefused:
            return JSONResponse(UNAUTHORIZED, status_code=401)
        except b0_auth.AuthConfigError:
            return JSONResponse({"detail": "server_misconfigured"}, status_code=503)
        except HttpError as e:
            return JSONResponse({"detail": e.code}, status_code=e.status)
        except Exception as e:      # noqa: BLE001
            log.error("api error in %s: %s", step, type(e).__name__)
            return JSONResponse({"detail": "internal_error"}, status_code=500)
        try:
            turn_parts = start(step, token, user, body)
        except Exception as e:      # noqa: BLE001 - the pool takes no new turn
            log.error("api error in %s: %s", step, type(e).__name__)
            return JSONResponse({"detail": "internal_error"}, status_code=500)
        return StreamingResponse(lines(*turn_parts), media_type="application/x-ndjson")

    @out.post("/ask/stream")
    async def ask(request: Request):
        return await stream("api.ask", AskBody, request)

    @out.post("/clarify/stream")
    async def clarify(request: Request):
        return await stream("api.clarify", ClarifyBody, request)

    return out
