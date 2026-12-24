"""Step 12 (spec block EF 5.2): GET /turns/{turn_id}/evidence. It reads the stored turn of this user: no AI, no
warehouse query (EVI-1)."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from phase_b.api.common import Api, HttpError
from phase_b.contracts.ui import EvidenceReply


def router(api: Api) -> APIRouter:
    out = APIRouter()

    @out.get("/turns/{turn_id}/evidence")
    async def evidence(turn_id: str, request: Request):
        def work(token, user):
            ctx = api.load(user)
            deps = api.turn_deps
            record = deps.conversations.read_turn(ctx, turn_id) if deps is not None else None
            if record is None:          # also the turn of another user: the same body
                raise HttpError(404, "not_found")
            head = {"turn_id": record.turn_id, "question": record.question}
            if not deps.access.allowed(ctx, record.access):
                reply = EvidenceReply(**head, state="hidden")
            else:
                reply = EvidenceReply(**(record.evidence or {}), **head, state="shown")
            return reply.model_dump(mode="json"), {}
        return await run_in_threadpool(api.handle, "api.evidence", request, work)

    return out
