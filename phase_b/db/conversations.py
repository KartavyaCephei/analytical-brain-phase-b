"""Step 14 (spec block EF 5.4): the stored chats of a user: the turns with their values, the list and the bookmark.

Every query runs in `user_scope` and also names tenant and user (UI-12). A stored answer is returned as stored and is
never validated again (UI-14). Who may still see a turn is `access.allowed` (CNV-9): `list_page`, `turns_page` and
`read_turn` do not decide it, their callers do; `base_turns` does, because its turns go to the planner."""
from __future__ import annotations

import base64
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Callable

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from phase_b.contracts.ui import TurnRecord
from phase_b.db.user_scope import user_scope
from phase_b.flow import followup

SCHEMA_VERSION = 1
_MINE = "tenant_id = %(tenant)s AND user_id = %(user)s"
_RECORD = "turn_id, conversation_id, question, created_at, response, evidence, plans, access"
_ROUTE_LABELS = {"explain": "Explanation", "why": "Explanation", "distinct_values": "Values",
                 "catalog_overview": "Overview"}


class DbConversationStore:
    def __init__(self, store_connect: Callable, access) -> None:
        self._connect, self._access = store_connect, access

    @contextmanager
    def _scope(self, ctx):
        """(cursor with dict rows, the parameters that every query names)."""
        conn = self._connect()
        try:
            with user_scope(conn, ctx.tenant_id, ctx.user.user_id):
                yield conn.cursor(row_factory=dict_row), {"tenant": ctx.tenant_id, "user": ctx.user.user_id}
        finally:
            conn.close()

    # ---------------------------------------------------------------- write
    def save(self, ctx, record: TurnRecord) -> None:
        """The chat row first: its lock gives each turn its own `seq`, also for two turns at the same time."""
        doc = record.model_dump(mode="json")
        with self._scope(ctx) as (cur, me):
            seq = cur.execute(
                "INSERT INTO phase_b.conversations AS c (tenant_id, user_id, conversation_id, title, turn_count, "
                "last_at, last_summary) VALUES (%(tenant)s, %(user)s, %(id)s, %(question)s, 1, %(at)s, %(summary)s) "
                "ON CONFLICT (tenant_id, user_id, conversation_id) DO UPDATE SET turn_count = c.turn_count + 1, "
                "last_at = excluded.last_at, last_summary = excluded.last_summary RETURNING turn_count",
                {**me, "id": record.conversation_id, "question": record.question, "at": record.created_at,
                 "summary": Jsonb(_summary(doc))}).fetchone()["turn_count"]
            cur.execute(
                f"INSERT INTO phase_b.conversation_turns (tenant_id, user_id, seq, schema_version, {_RECORD}) VALUES "
                "(%(tenant)s, %(user)s, %(seq)s, %(version)s, %(turn_id)s, %(conversation_id)s, %(question)s, %(at)s, "
                "%(response)s, %(evidence)s, %(plans)s, %(access)s)",
                {**me, "seq": seq, "version": SCHEMA_VERSION, "at": record.created_at,
                 **{k: doc[k] for k in ("turn_id", "conversation_id", "question")},
                 **{k: Jsonb(doc[k]) for k in ("response", "plans", "access")},
                 "evidence": None if doc["evidence"] is None else Jsonb(doc["evidence"])})

    def set_saved(self, ctx, conversation_id: str, saved: bool) -> bool | None:
        """The new state, or None: no such chat of this user."""
        if _impossible(conversation_id):
            return None
        with self._scope(ctx) as (cur, me):
            row = cur.execute(f"UPDATE phase_b.conversations SET saved = %(saved)s WHERE {_MINE} "
                              "AND conversation_id = %(id)s RETURNING saved",
                              {**me, "saved": saved, "id": conversation_id}).fetchone()
        return None if row is None else row["saved"]

    # ---------------------------------------------------------------- read
    def list_page(self, ctx, *, saved: bool = False, q: str | None = None, cursor: str | None = None,
                  limit: int = 20) -> tuple[list[dict], str | None]:
        """The newest chats first, then by conversation_id. -> (rows, cursor of the next page or None). A bad cursor
        raises ValueError("bad_cursor"). `last_access` is the access record of the last turn."""
        where, args = "", {"limit": limit + 1}
        if cursor is not None:
            args["at"], args["after"] = _read_cursor(cursor)
            where += " AND (c.last_at < %(at)s OR (c.last_at = %(at)s AND c.conversation_id > %(after)s))"
        if saved:
            where += " AND c.saved"
        if q:
            if _impossible(q):
                return [], None
            args["q"] = q
            where += (" AND EXISTS (SELECT 1 FROM phase_b.conversation_turns s WHERE s.tenant_id = %(tenant)s "
                      "AND s.user_id = %(user)s AND s.conversation_id = c.conversation_id "
                      "AND strpos(lower(s.question), lower(%(q)s)) > 0)")
        with self._scope(ctx) as (cur, me):
            rows = cur.execute(
                "SELECT c.conversation_id, c.title, c.saved, c.turn_count, c.last_at, c.last_summary, "
                "coalesce(t.access, '{}'::jsonb) AS last_access FROM phase_b.conversations c "
                "LEFT JOIN phase_b.conversation_turns t ON t.tenant_id = c.tenant_id AND t.user_id = c.user_id "
                "AND t.conversation_id = c.conversation_id AND t.seq = c.turn_count "
                f"WHERE c.tenant_id = %(tenant)s AND c.user_id = %(user)s{where} "
                "ORDER BY c.last_at DESC, c.conversation_id LIMIT %(limit)s", {**me, **args}).fetchall()
        page = rows[:limit]
        return page, _cursor_after(page[-1]) if len(rows) > limit else None

    def turns_page(self, ctx, conversation_id: str, before_seq: int | None = None, limit: int = 10) -> dict | None:
        """The newest turns before `before_seq`, oldest first. None: no such chat of this user."""
        if _impossible(conversation_id):
            return None
        with self._scope(ctx) as (cur, me):
            args = {**me, "id": conversation_id, "before": before_seq, "limit": limit + 1}
            chat = cur.execute(f"SELECT saved FROM phase_b.conversations WHERE {_MINE} AND conversation_id = %(id)s",
                               args).fetchone()
            if chat is None:
                return None
            older = "" if before_seq is None else "AND seq < %(before)s "
            rows = cur.execute(f"SELECT seq, {_RECORD} FROM phase_b.conversation_turns WHERE {_MINE} "
                               f"AND conversation_id = %(id)s {older}ORDER BY seq DESC LIMIT %(limit)s",
                               args).fetchall()
        page = rows[:limit][::-1]
        older_before = page[0]["seq"] if len(rows) > limit else None
        return {"conversation_id": conversation_id, "saved": chat["saved"],
                "turns": [{"seq": r.pop("seq"), "record": r} for r in page],
                "older_before_seq": older_before}

    def read_turn(self, ctx, turn_id: str) -> TurnRecord | None:
        if _impossible(turn_id):
            return None
        with self._scope(ctx) as (cur, me):
            row = cur.execute(f"SELECT {_RECORD} FROM phase_b.conversation_turns WHERE {_MINE} AND turn_id = %(id)s",
                              {**me, "id": turn_id}).fetchone()
        if row is None:
            return None
        # a damaged access record: hidden, not an error
        return TurnRecord(**{**row, "access": row["access"] if isinstance(row["access"], dict) else {}})

    def base_turns(self, ctx, conversation_id: str) -> list[dict]:
        """CNV-12: the newest stored turn with data cards that the user may still see, in the form of
        `ctx.session_turns` (flow/s4_session.save_turn), or []."""
        if _impossible(conversation_id):
            return []
        with self._scope(ctx) as (cur, me):
            args = {**me, "id": conversation_id, "version": SCHEMA_VERSION}
            rows = cur.execute(
                "SELECT turn_id, created_at, response->'answers' AS answers, plans, access "
                f"FROM phase_b.conversation_turns WHERE {_MINE} AND conversation_id = %(id)s "
                "AND schema_version = %(version)s ORDER BY seq DESC", args)
            for row in rows:
                turn = _session_turn(ctx, row)
                if followup.active_cards([turn]) and self._access.allowed(ctx, row["access"]):
                    return [turn]
        return []


def _impossible(text: str) -> bool:
    """Postgres cannot store this character, so nothing with it exists."""
    return "\x00" in text


# ================================================================ cursor
def _cursor_after(row: dict) -> str:
    doc = json.dumps([row["last_at"].astimezone(timezone.utc).isoformat(), row["conversation_id"]])
    return base64.urlsafe_b64encode(doc.encode()).decode()


def _read_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        at, after = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        moment = datetime.fromisoformat(at)
        if moment.tzinfo is None or _impossible(after) or not after.encode():
            raise ValueError
        return moment.astimezone(timezone.utc), after
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        raise ValueError("bad_cursor") from None


# ================================================================ forms made from a stored turn
def _session_turn(ctx, row: dict) -> dict:
    """The model version and the policy of today: `access.allowed` has just checked the turn against them."""
    cards = []
    for c in row["answers"] or []:
        plans = row["plans"].get(c["sub_question_id"]) or {}
        base, rerun = plans.get("base"), plans.get("rerun")
        cards.append({"sub_question_id": c["sub_question_id"], "route": c["route"], "status": c["status"],
                      "label": c["question_span"], "base": base,
                      "irs": [base] if base else list((rerun or {}).get("query_plans", [])), "runs": []})
    return {"turn_id": row["turn_id"], "saved_at": row["created_at"].astimezone(timezone.utc).isoformat(),
            "cards": cards, "model_version": ctx.model_version, "policy_hash": ctx.user.policy_hash}


def _summary(doc: dict) -> dict:
    """What a list row shows of the last turn: its first card with an answer, else its first card."""
    cards = doc["response"].get("answers") or []
    card = next((c for c in cards if c["status"] in ("ok", "partial")), cards[0] if cards else None)
    if card is None:
        return {"kind_label": "No answer", "scope_line": None, "value_text": None, "spark": None}
    return {"kind_label": _kind_label(card, doc["plans"].get(card["sub_question_id"]) or {}),
            "scope_line": card.get("scope_line"), "value_text": _value_text(card), "spark": _spark(card)}


def _kind_label(card: dict, plans: dict) -> str:
    if card["status"] == "clarify":
        return "Question back"
    if card["status"] not in ("ok", "partial") or card["route"] not in (*_ROUTE_LABELS, "data"):
        return "No answer"
    if card["route"] != "data":
        return _ROUTE_LABELS[card["route"]]
    rerun = plans.get("rerun") or {}
    irs = rerun.get("query_plans") or [plans.get("base") or {}]
    if rerun.get("combine") or any(ir.get("compare") for ir in irs):
        return "Comparison"
    if any(ir.get("time_grain") for ir in irs):
        return "Trend"
    return "Breakdown" if any(ir.get("dimensions") for ir in irs) else "Number"


def _value_text(card: dict) -> str | None:
    """The ready text of the first number of the card; a raw value is never formatted here."""
    data = (card.get("kpi_cards") or [{}])[0].get("data") or {}
    text = data.get("text") or []
    return text[0][0] if text and text[0] else None


def _spark(card: dict) -> list[float] | None:
    """The first line of the first line chart. None when a point is hidden or not known: no line over a gap."""
    chart = next((c for c in card.get("charts") or [] if c["kind"] == "line" and c.get("data")), None)
    if chart is None:
        return None
    columns, rows = chart["data"]["columns"], chart["data"]["rows"]
    wanted = (chart.get("series") or [chart["measure"]])[0]
    at = columns.index(wanted) if wanted in columns else len(columns) - 1
    points = [row[at] for row in rows] if columns else []
    if len(points) < 2 or any(isinstance(p, bool) or not isinstance(p, (int, float)) for p in points):
        return None
    return [float(p) for p in points]
