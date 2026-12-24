"""Step 14 (spec block EF 5.4): GET /conversations, GET /conversations/{id}/turns, PUT /conversations/{id}/saved.

Only the chats of this user. Opening a chat reads the stored rows: no AI, no warehouse query (CNV-5). A turn that the
user may not see now (CNV-9) goes out without its answer and its verdicts. The stored reply is never validated again
(UI-14)."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from babel.dates import format_time
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import Field

from phase_b.api.common import Api, HttpError
from phase_b.contracts.base import Contract
from phase_b.contracts.ui import ConversationItem, ConversationList, ConversationTurn, ConversationTurns, Saved
from phase_b.db import connect
from phase_b.flow import b6_resolve, fmt, viewer
from phase_b.index import policy

LIST_PAGE, TURN_PAGE = 20, 10


class ListQuery(Contract):
    saved: bool = False
    q: str | None = Field(None, max_length=200, pattern=r"^[^\x00]*$")     # the database takes no NUL
    cursor: str | None = None


class TurnsQuery(Contract):
    before_seq: int | None = Field(None, ge=1, le=2**31 - 1)


def _query(model, request: Request):
    """Checked after auth, as a body is (UI-8)."""
    try:
        return model.model_validate(dict(request.query_params))
    except ValueError:
        raise HttpError(422, "invalid_request") from None


def _clock(ctx):
    """-> (date text, date and time text) of a stored instant, in the locale of the client and the zone of the user."""
    tenant = policy.get_model(ctx.manifest).tenant
    zone = ZoneInfo(b6_resolve.effective_timezone(None, ctx.user.timezone, tenant.calendar.timezone))

    def local(value) -> datetime:
        return (datetime.fromisoformat(value) if isinstance(value, str) else value).astimezone(zone)

    def date_text(value) -> str:
        return fmt.local_date(local(value).date(), tenant.locale)

    def asked_at_text(value) -> str:
        clock = format_time(local(value).time(), format="short", locale=fmt._locale(tenant.locale))
        return f"{date_text(value)}, {clock}"

    return date_text, asked_at_text


def router(api: Api) -> APIRouter:
    out = APIRouter()

    def store():
        """None: this app keeps no chats (the test app)."""
        found = getattr(api.turn_deps, "conversations", None)
        return found if hasattr(found, "list_page") else None

    def may_see(ctx, record) -> bool:
        return api.turn_deps.access.allowed(ctx, record)

    def verdicts_of(ctx, turn_ids: list[str]) -> dict[str, dict[str, str]]:
        """turn id -> {verdict target id: verdict}, of this user only (CNV-16)."""
        found: dict[str, dict[str, str]] = {}
        if not turn_ids:
            return found
        conn = connect.connect_app(api.dbname)
        try:
            with connect.tenant_scope(conn, ctx.tenant_id):
                rows = conn.execute(
                    "SELECT turn_id, verdict_target_id, verdict FROM phase_b.verdicts "
                    "WHERE tenant_id = %s AND user_id = %s AND turn_id = ANY(%s)",
                    (ctx.tenant_id, ctx.user.user_id, turn_ids)).fetchall()
        finally:
            conn.close()
        for turn_id, target, verdict in rows:
            found.setdefault(turn_id, {})[target] = verdict
        return found

    @out.get("/conversations")
    async def conversations(request: Request):
        def work(token, user):
            ctx = api.load(user)
            query, chats = _query(ListQuery, request), store()
            rows, next_cursor = [], None
            if chats is not None:
                try:
                    rows, next_cursor = chats.list_page(ctx, saved=query.saved, q=query.q or None,
                                                        cursor=query.cursor or None, limit=LIST_PAGE)
                except ValueError:          # a cursor that the store cannot read
                    raise HttpError(422, "invalid_request") from None
            date_text, _ = _clock(ctx)
            items = []
            for row in rows:
                summary = row["last_summary"] or {}
                seen = summary if may_see(ctx, row["last_access"]) else {}
                items.append(ConversationItem(
                    conversation_id=row["conversation_id"], title=row["title"], date_text=date_text(row["last_at"]),
                    question_count=row["turn_count"], kind_label=summary.get("kind_label") or "", saved=row["saved"],
                    scope_line=seen.get("scope_line"), value_text=seen.get("value_text"), spark=seen.get("spark")))
            return ConversationList(items=items, next_cursor=next_cursor).model_dump(mode="json"), {}
        return await run_in_threadpool(api.handle, "api.conversations", request, work)

    @out.get("/conversations/{conversation_id}/turns")
    async def turns(conversation_id: str, request: Request):
        def work(token, user):
            ctx = api.load(user)
            query, chats = _query(TurnsQuery, request), store()
            page = None
            if chats is not None and "\x00" not in conversation_id:
                page = chats.turns_page(ctx, conversation_id, before_seq=query.before_seq, limit=TURN_PAGE)
            if page is None:            # also the chat of another user: the same body
                raise HttpError(404, "not_found")
            shown = {t["record"]["turn_id"] for t in page["turns"] if may_see(ctx, t["record"]["access"])}
            verdicts = verdicts_of(ctx, sorted(shown))
            _, asked_at_text = _clock(ctx)
            answers = []
            for t in page["turns"]:
                record = t["record"]
                head = {"seq": t["seq"], "turn_id": record["turn_id"], "question": record["question"],
                        "asked_at_text": asked_at_text(record["created_at"])}
                if record["turn_id"] in shown:
                    answers.append(ConversationTurn(
                        **head, state="shown", response=viewer.for_viewer(record["response"], user),
                        verdicts=verdicts.get(record["turn_id"], {})))
                else:
                    answers.append(ConversationTurn(**head, state="hidden"))
            reply = ConversationTurns(conversation_id=page["conversation_id"], saved=page["saved"], turns=answers,
                                      older_before_seq=page["older_before_seq"])
            return reply.model_dump(mode="json"), {}
        return await run_in_threadpool(api.handle, "api.conversation_turns", request, work)

    @out.put("/conversations/{conversation_id}/saved")
    async def saved(conversation_id: str, request: Request):
        raw = await request.body()

        def work(token, user):
            ctx = api.load(user)
            body, chats = api.parse(Saved, raw), store()
            now = None
            if chats is not None and "\x00" not in conversation_id:
                now = chats.set_saved(ctx, conversation_id, body.saved)
            if now is None:
                raise HttpError(404, "not_found")
            return Saved(saved=now).model_dump(mode="json"), {}
        return await run_in_threadpool(api.handle, "api.conversation_saved", request, work)

    return out
