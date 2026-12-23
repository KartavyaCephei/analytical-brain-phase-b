"""S4 session memory (spec 7.5, plan Step 4f).

Stores, per (tenant_id, user_id, session_id), what a follow-up needs: per card the route, status, label, the IRs and
the SQL with its parameters (for the S5 cache key). NEVER rows, never narrative text (rows and values stay in the
warehouse and in S5). Empty turns are kept. B1 reads the stored payloads of the user's own session only.

Follow-ups:
- `follow_up_target`: the active data cards come from the most recent turn WITH data cards inside the session TTL
  (a turn without a `data` route card, e.g. explain / catalog_overview / distinct_values / acknowledge, is skipped); the 4b `which_card`
  function decides (0 -> none, 1 -> single, 2+ -> clarify).
- `rerender_from_cache`: a display-only follow-up ("table only", "show in crores") re-renders from S5 with no
  statement while the cache entry is valid; otherwise it returns None and the trace says `rerun` (spec R2).
- `sweep_clarify`: deletes expired and used (tombstoned) clarify rows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from psycopg.types.json import Jsonb

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import PlanOutput
from phase_b.contracts.response import TurnResponse
from phase_b.contracts.run import QueryRun
from phase_b.db import connect
from phase_b.flow import b5_clarify, followup
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b6_resolve import ResolvedIR
from phase_b.flow.steps import TraceSink
from phase_b.gateway import cache
from phase_b.gateway.codec import decode_value, encode_params

@dataclass(frozen=True)
class Rerendered:
    rows: list[tuple]
    columns: list[str] | None
    statements: int = 0


def _decode_params(p):
    if isinstance(p, dict):
        return {k: decode_value(v) for k, v in p.items()}
    return [decode_value(v) for v in p] if p is not None else None


class SessionStoreImpl:
    """Implements flow.steps.SessionStore."""

    def __init__(self, store_connect: Callable, *, trace: TraceSink | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self._connect, self._trace, self._now = store_connect, trace, now

    # ---- write
    def save_turn(self, ctx: LoadedContext, *, session_id: str | None, turn_id: str, plan: PlanOutput | None,
                  runs_by_card: dict[str, list[QueryRun]], response: TurnResponse,
                  bases: dict[str, ResolvedIR] | None = None) -> None:
        """`bases`: per card with one plan, its final ResolvedIR; followup.base_of makes the saved plan from it."""
        cards = []
        for c in response.answers:
            runs = runs_by_card.get(c.sub_question_id, [])
            final = (bases or {}).get(c.sub_question_id)
            cards.append({
                "sub_question_id": c.sub_question_id, "route": c.route, "status": c.status,
                "label": c.question_span, "base": followup.base_of(final, ctx) if final else None,
                "irs": [r.ir.model_dump(mode="json") for r in runs if r.ir is not None],
                "runs": [{"run_id": r.run_id, "sql": r.sql, "params": encode_params(r.params)
                          if r.params is not None else None} for r in runs],
                **({"data_problems": [p.model_dump() for p in c.data_problems]} if c.data_problems else {})})
        payload = {"turn_id": turn_id, "saved_at": self._now().isoformat(), "cards": cards,
                   "model_version": ctx.model_version, "policy_hash": ctx.user.policy_hash}
        conn = self._connect()
        try:
            with connect.tenant_scope(conn, ctx.tenant_id):
                conn.execute("INSERT INTO phase_b.session_turns (tenant_id, turn_id, session_id, user_id, payload) "
                             "VALUES (%s,%s,%s,%s,%s)",
                             (ctx.tenant_id, turn_id, session_id, ctx.user.user_id, Jsonb(payload)))
        finally:
            conn.close()

    # ---- read (from what B1 loaded: this user's own turns of this session)
    def _active_turn(self, ctx: LoadedContext) -> dict | None:
        limit = self._now() - timedelta(minutes=LIMITS.session_ttl_minutes)
        for turn in reversed(ctx.session_turns):
            saved = turn.get("saved_at")
            if saved is None or datetime.fromisoformat(saved) < limit:
                return None                  # the newest turns come first: an old one means the session expired
            if any(c["route"] == "data" for c in turn["cards"]):
                return turn
        return None

    def has_active_ir(self, ctx: LoadedContext) -> bool:
        """Whether the current session has a data IR within its TTL."""
        turn = self._active_turn(ctx)
        return any(c["route"] == "data" and c.get("irs")
                   for c in (turn or {}).get("cards", []))

    def active_cards(self, ctx: LoadedContext) -> list[tuple[str, str]]:
        turn = self._active_turn(ctx)
        if turn is None:
            return []
        return [(c["sub_question_id"], c["label"] or c["sub_question_id"]) for c in turn["cards"]
                if c["route"] == "data"]

    def follow_up_target(self, ctx: LoadedContext) -> b5_clarify.WhichCard:
        return b5_clarify.which_card(self.active_cards(ctx))

    def last_ir(self, ctx: LoadedContext, card_id: str) -> IRv1 | None:
        turn = self._active_turn(ctx)
        for c in (turn or {}).get("cards", []):
            if c["sub_question_id"] == card_id and len(c["irs"]) == 1:
                return IRv1.model_validate(c["irs"][0])
        return None

    def rerender_from_cache(self, ctx: LoadedContext, card_id: str, *, turn_id: str, data_freshness: str | None
                            ) -> Rerendered | None:
        turn = self._active_turn(ctx)
        card = next((c for c in (turn or {}).get("cards", []) if c["sub_question_id"] == card_id), None)
        # only a card of exactly one run can be shown from one cached result (compare / combine cards run again)
        run = card["runs"][0] if card and len(card["runs"]) == 1 else None
        hit = None
        if run is not None and run["sql"]:
            key = cache.cache_key(ctx.tenant_id, ctx.model_version, run["sql"], _decode_params(run["params"]),
                                  ctx.user.policy_hash, data_freshness)
            conn = self._connect()
            try:
                hit = cache.get(conn, ctx.tenant_id, key, self._now())
            finally:
                conn.close()
        if hit is None:
            if self._trace is not None:
                self._trace.span(tenant_id=ctx.tenant_id, turn_id=turn_id, step="rerun", sub_question_id=card_id, reason="cache_miss")
            return None
        return Rerendered(rows=hit.rows, columns=hit.columns)


def sweep_clarify(conn, tenant_id: str, now: datetime) -> int:
    """Delete this tenant's expired and used clarify rows; returns the number deleted."""
    with connect.tenant_scope(conn, tenant_id):
        cur = conn.execute("DELETE FROM phase_b.clarify_state WHERE tenant_id = %s AND "
                           "(expires_at < %s OR payload ? 'used')", (tenant_id, now))
        return cur.rowcount
