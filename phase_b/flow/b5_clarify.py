"""B5 clarify (spec 3.1 B5, 7.3, 7.5, 12.4; plan Step 4b section 4).

Clarify state: a paused card is stored in `phase_b.clarify_state` (tenant scope, `user_id` set)
under a random, unguessable id. `resume` checks, in this order:
  (1) not found / other tenant (RLS hides it) / other user / NULL user_id
      -> refused, one `security_audit` row `clarify_mismatch` (codes and hashed ids only);
      a missing row and another user's row give the same result to the caller;
  (2) expired -> refused, ask again (no audit row);
  (3) already used -> refused (no audit row);
  (4) model_version or policy_hash changed -> restart that card from B2;
  (5) option picked -> JSON merge patch (RFC 7396) on the paused IR, re-validated as IRv1;
  (6) free text -> B2 -> B3 -> B4 with the paused context.
One-time use: the state content is deleted in the same transaction as the resume: the payload
is replaced in place by a content-free tombstone (same id, user and expiry), so that a replay or
a concurrent double submit is told apart from a guess (3 vs 1). The update must change exactly
one row, else the transaction rolls back and the result is `error` / `consume_failed`
(fail closed). Expired rows are never served;
their removal is a sweep, not B5.

Detectors are pure: role-playing tie, open current period (owner Q4), which active card (Q12).
No wall-clock call in this module: every time comes from the `now` / `today` argument.
"""
from __future__ import annotations

import copy
import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, Literal, Sequence

from psycopg.types.json import Jsonb
from pydantic import ValidationError, model_validator

from phase_b.config import LIMITS
from phase_b.contracts.base import Contract
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import ClarifyOption, PlannedSubQuestion
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.security_audit import write_event
from phase_b.flow.naming import member_names
from phase_b.index import policy

STATE_ID_BYTES = 32                      # secrets.token_urlsafe -> 43 characters
_TOMBSTONE_KEY = "used"


# ---------- models ----------
class ClarifyState(Contract):
    """The paused card (spec 7.3). `paused_ir` is None for a B4 `clarify` route card, which has
    no query plan: its options then carry the full IR as the patch."""
    turn_id: str
    sub_question_id: str
    paused_ir: IRv1 | None
    options: list[ClarifyOption]
    model_version: int
    policy_hash: str
    user_id: str
    question_span: str | None = None
    expires_at: datetime
    route: Literal["data", "why"] = "data"   # the card's route on resume; an old row without it is a data card
    paused_card: PlannedSubQuestion | None = None   # a comparison that waits for its baseline (an option label)
    notes: dict[str, str] = {}      # disclosure labels of B4 choices, still to be shown after the resume (ASK-3)


class ClarifyAnswer(Contract):
    """Exactly one of: an option by index, an option by label, or free text."""
    option_index: int | None = None
    option_label: str | None = None
    free_text: str | None = None

    @model_validator(mode="after")
    def _one(self):
        if sum(v is not None for v in (self.option_index, self.option_label, self.free_text)) != 1:
            raise ValueError("give exactly one of option_index, option_label, free_text")
        return self


Outcome = Literal["refused", "restart", "run_option", "free_text", "error"]
Code = Literal["invalid_clarify_state", "expired", "already_used", "unknown_option",
               "model_version_changed", "policy_hash_changed", "invalid_option_patch",
               "consume_failed"]


class ResumeResult(Contract):
    outcome: Outcome
    code: Code | None = None
    turn_id: str | None = None
    sub_question_id: str | None = None
    ir: IRv1 | None = None                 # run_option: the patched IR (that card only)
    paused_ir: IRv1 | None = None          # restart / free_text: the paused context
    question_span: str | None = None
    free_text: str | None = None
    option_index: int | None = None
    option_label: str | None = None        # run_option: the label of the picked option
    paused_card: PlannedSubQuestion | None = None
    route: Literal["data", "why"] = "data"
    notes: dict[str, str] = {}


# ---------- helpers ----------
def merge_patch(target, patch):
    """RFC 7396 JSON merge patch. Inputs are not changed."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    out = copy.deepcopy(target) if isinstance(target, dict) else {}
    for k, v in patch.items():
        if v is None:
            out.pop(k, None)
        else:
            out[k] = merge_patch(out.get(k), v)
    return out


def _aware(now: datetime) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be a time-zone-aware datetime")
    return now


def _policy_hash(ctx: LoadedContext) -> str:
    if not ctx.user.policy_hash:
        raise ValueError("context has no policy_hash (B1 load not run)")
    return ctx.user.policy_hash


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ---------- write ----------
def write_state(conn, ctx: LoadedContext, *, turn_id: str, sub_question_id: str,
                paused_ir: IRv1 | None, options: list[ClarifyOption], now: datetime,
                question_span: str | None = None, route: Literal["data", "why"] = "data",
                paused_card: PlannedSubQuestion | None = None, notes: dict[str, str] | None = None) -> str:
    """Store a paused card; return its clarify_state_id (random, unguessable)."""
    now = _aware(now)
    labels = [o.label for o in options]
    if len(set(labels)) != len(labels):
        raise ValueError("clarify option labels must be unique")
    if not ctx.user.user_id:
        raise ValueError("clarify state needs a user_id")
    state = ClarifyState(
        turn_id=turn_id, sub_question_id=sub_question_id, paused_ir=paused_ir,
        options=list(options), model_version=ctx.model_version, policy_hash=_policy_hash(ctx),
        user_id=ctx.user.user_id, question_span=question_span, route=route, paused_card=paused_card,
        notes=notes or {},
        expires_at=now + timedelta(minutes=LIMITS.clarify_ttl_minutes))
    state_id = secrets.token_urlsafe(STATE_ID_BYTES)
    with connect.tenant_scope(conn, ctx.tenant_id):
        conn.execute(
            "INSERT INTO phase_b.clarify_state "
            "(tenant_id, clarify_state_id, user_id, payload, expires_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            (ctx.tenant_id, state_id, state.user_id, Jsonb(state.model_dump(mode="json")),
             state.expires_at))
    return state_id


# ---------- resume ----------
_MISMATCH = ResumeResult(outcome="refused", code="invalid_clarify_state")


def _pick(state: ClarifyState, answer: ClarifyAnswer) -> int | None:
    if answer.option_index is not None:
        i = answer.option_index
        return i if 0 <= i < len(state.options) else None
    hits = [i for i, o in enumerate(state.options) if o.label == answer.option_label]
    return hits[0] if len(hits) == 1 else None


class ConsumeFailed(RuntimeError):
    """The one-time-use update did not change exactly one row (fail closed)."""


def _consume(conn, tenant_id: str, state_id: str, user_id: str, expires_at) -> None:
    """Delete the state content in place: the payload (paused IR, options, ids) is replaced by
    a content-free tombstone; id, user and expiry stay. In place (UPDATE, not DELETE + INSERT)
    so that a concurrent resume waiting on the row lock re-reads the tombstone ('already_used')
    instead of finding no row (a false 'clarify_mismatch'). Exactly one row must change, else
    ConsumeFailed is raised inside the transaction, so that it rolls back (no partial state)."""
    cur = conn.execute(
        "UPDATE phase_b.clarify_state SET payload = %s "
        "WHERE tenant_id = %s AND clarify_state_id = %s AND user_id = %s AND expires_at = %s",
        (Jsonb({_TOMBSTONE_KEY: True}), tenant_id, state_id, user_id, expires_at))
    if cur.rowcount != 1:
        raise ConsumeFailed(f"clarify state consume changed {cur.rowcount} rows, expected 1")


def resume(conn, ctx: LoadedContext, clarify_state_id: str, answer: ClarifyAnswer, *,
           now: datetime) -> ResumeResult:
    """Resume one paused card. One transaction: the audit row of a mismatch is committed with
    it (the result is returned, not raised), and the consumed state is deleted in it. If the
    one-time-use update does not change exactly one row, the transaction rolls back and the
    result is an error without any state content (fail closed)."""
    try:
        return _resume(conn, ctx, clarify_state_id, answer, now=now)
    except ConsumeFailed:
        return ResumeResult(outcome="error", code="consume_failed")


def _resume(conn, ctx: LoadedContext, clarify_state_id: str, answer: ClarifyAnswer, *,
            now: datetime) -> ResumeResult:
    now = _aware(now)
    current_hash = _policy_hash(ctx)
    user_id = ctx.user.user_id
    with connect.tenant_scope(conn, ctx.tenant_id):
        row = conn.execute(
            "SELECT user_id, payload, expires_at FROM phase_b.clarify_state "
            "WHERE tenant_id = %s AND clarify_state_id = %s FOR UPDATE",
            (ctx.tenant_id, clarify_state_id)).fetchone()
        # (1) not found (also another tenant: RLS), NULL user_id, or another user
        reason = ("not_found" if row is None else "null_user" if row[0] is None
                  else "user_mismatch" if row[0] != user_id else None)
        if reason is not None:
            write_event(conn, ctx.tenant_id, user_id, "clarify_mismatch",
                        {"reason": reason, "state_id_sha256": _sha(clarify_state_id)})
            return _MISMATCH.model_copy()
        row_user, payload, expires_at = row
        # (2) expired
        if expires_at <= now:
            return ResumeResult(outcome="refused", code="expired")
        # (3) already used
        if (payload or {}).get(_TOMBSTONE_KEY) is True:
            return ResumeResult(outcome="refused", code="already_used")
        state = ClarifyState.model_validate(payload)
        if state.user_id != row_user:          # payload and column must agree; fail closed
            write_event(conn, ctx.tenant_id, user_id, "clarify_mismatch",
                        {"reason": "user_mismatch", "state_id_sha256": _sha(clarify_state_id)})
            return _MISMATCH.model_copy()
        base = dict(turn_id=state.turn_id, sub_question_id=state.sub_question_id, route=state.route)
        # (4) model or policy changed -> restart that card from B2
        changed = ("model_version_changed" if state.model_version != ctx.model_version
                   else "policy_hash_changed" if state.policy_hash != current_hash else None)
        if changed is not None:
            _consume(conn, ctx.tenant_id, clarify_state_id, row_user, expires_at)
            return ResumeResult(outcome="restart", code=changed, paused_ir=state.paused_ir,
                                question_span=state.question_span, **base)
        # (6) free text -> B2 -> B3 -> B4 with the paused context
        if answer.free_text is not None:
            _consume(conn, ctx.tenant_id, clarify_state_id, row_user, expires_at)
            return ResumeResult(outcome="free_text", paused_ir=state.paused_ir,
                                question_span=state.question_span, free_text=answer.free_text,
                                **base)
        # (5) option picked -> patched IR, re-validated (then B6 -> B7 for that card only)
        index = _pick(state, answer)
        if index is None:                      # user error: the state stays usable
            return ResumeResult(outcome="refused", code="unknown_option", **base)
        _consume(conn, ctx.tenant_id, clarify_state_id, row_user, expires_at)
        doc = state.paused_ir.model_dump(mode="json") if state.paused_ir is not None else {}
        try:
            ir = IRv1.model_validate(merge_patch(doc, state.options[index].ir_patch))
        except ValidationError:
            return ResumeResult(outcome="error", code="invalid_option_patch",
                                option_index=index, **base)
        return ResumeResult(outcome="run_option", ir=ir, option_index=index,
                            option_label=state.options[index].label, paused_card=state.paused_card,
                            notes=state.notes, **base)


# ---------- detector: role-playing tie (spec 3.1 B5) ----------
@dataclass
class RoleTie:
    kind: Literal["none", "primary", "only_allowed", "clarify"]
    filter_index: int | None = None
    members: list[str] = field(default_factory=list)       # matched roles the user may see
    primary: str | None = None                             # "primary": the allowed primary role
    chosen: str | None = None                              # "primary" / "only_allowed": the role
    ir_patch: dict = field(default_factory=dict)           # the patch to `chosen`
    options: list[ClarifyOption] = field(default_factory=list)


_VALUE_OPS = frozenset({"eq", "in"})


def _role_group(info: policy.ModelInfo, view: str, member: str) -> list[str]:
    ext = info.dim_ext.get(member)
    if ext is None or not ext.shared_dimension_id or view not in info.views:
        return []
    return [d for d in info.views[view].dimensions
            if (e := info.dim_ext.get(d)) is not None
            and e.shared_dimension_id == ext.shared_dimension_id]


def _filters_with(ir: IRv1, index: int, member: str) -> dict:
    filters = [f.model_dump(mode="json") for f in ir.filters]
    filters[index]["member"] = member
    return {"filters": filters}


def role_playing_tie(model, ir: IRv1, matches: dict[str, Iterable[str]],
                     user: UserContext) -> RoleTie:
    """A filter value that matches 2 or more role-playing dimensions of the IR's view (same
    `shared_dimension_id`). `matches`: dimension id -> values found for it (S2 / live lookup).
    Policy is applied here, not trusted from the caller: only roles that `user` may see in the
    IR's view count (policy.member_views: allowed views, row access, column blocks); a role the
    user cannot see is never chosen, never an option, and a primary role the user cannot see
    is ignored. Of the allowed roles: 0 -> no tie for that filter; 1 -> that role
    ("only_allowed", no clarify); one primary -> tie-break patch to it; else clarify (one
    option per allowed role, sorted). The first tied filter wins; one clarify at a time."""
    info = policy.get_model(model)
    visible = {m for m, views in policy.member_views(info, user).items() if ir.view in views}
    found = {d: {str(v) for v in vals} for d, vals in matches.items()}
    for i, f in enumerate(ir.filters):
        if f.op not in _VALUE_OPS or not f.values:
            continue
        values = {str(v) for v in f.values}
        matched = [d for d in _role_group(info, ir.view, f.member)
                   if values <= found.get(d, set())]
        if len(matched) < 2:
            continue
        roles = sorted(d for d in matched if d in visible)
        if not roles:
            continue
        if len(roles) == 1:
            return RoleTie(kind="only_allowed", filter_index=i, members=roles, chosen=roles[0],
                           ir_patch=_filters_with(ir, i, roles[0]))
        primaries = [d for d in roles if info.dim_ext[d].is_primary_role]
        if len(primaries) == 1:
            return RoleTie(kind="primary", filter_index=i, members=roles, primary=primaries[0],
                           chosen=primaries[0], ir_patch=_filters_with(ir, i, primaries[0]))
        names = member_names(info, roles, {d: [ir.view] for d in roles})
        return RoleTie(kind="clarify", filter_index=i, members=roles,
                       options=[ClarifyOption(label=names[d], ir_patch=_filters_with(ir, i, d))
                                for d in roles])
    return RoleTie(kind="none")


# ---------- detector: open current period (spec 12.4, owner Q4) ----------
OPEN_PERIOD_UNITS = frozenset({"month", "quarter", "half", "year"})
OPTION_CURRENT_TO_DATE = "current_period_to_date"
OPTION_PREVIOUS_FULL = "previous_full_period"


def open_period_ambiguity(today: date, tr: TimeRange | None, period_start: date, *,
                          names_year: bool) -> list[ClarifyOption] | None:
    """Options when an open current period may mean the earlier one: the range is the current
    period to date (relative, `to_date`, offset 0, unit month or longer), today is in the first
    `open_period_clarify_days` days of it, and the question names no year. Else None (the
    default `to_date` stays). `period_start` is the first day of the current period (B6)."""
    if names_year or tr is None or tr.kind != "relative" or tr.anchor != "to_date":
        return None
    if tr.offset != 0 or tr.unit not in OPEN_PERIOD_UNITS:
        return None
    elapsed = (today - period_start).days
    if not 0 <= elapsed < LIMITS.open_period_clarify_days:
        return None
    return [
        ClarifyOption(label=OPTION_CURRENT_TO_DATE, ir_patch={}),
        ClarifyOption(label=OPTION_PREVIOUS_FULL,
                      ir_patch={"time": {"anchor": "completed", "n": 1, "offset": 0}}),
    ]


# ---------- detector: which active card (spec 7.5, owner Q12) ----------
@dataclass
class WhichCard:
    kind: Literal["none", "single", "clarify"]
    card_id: str | None = None
    card_ids: list[str] = field(default_factory=list)
    options: list[ClarifyOption] = field(default_factory=list)


def which_card(active_cards: Sequence[tuple[str, str]]) -> WhichCard:
    """`active_cards`: (sub_question_id, label) of the active data cards (4f supplies them).
    0 -> new question; 1 -> that card; 2 or more -> clarify (option i picks card_ids[i])."""
    cards = list(active_cards)
    if not cards:
        return WhichCard(kind="none")
    if len(cards) == 1:
        return WhichCard(kind="single", card_id=cards[0][0])
    return WhichCard(kind="clarify", card_ids=[c for c, _ in cards],
                     options=[ClarifyOption(label=label, ir_patch={}) for _, label in cards])
