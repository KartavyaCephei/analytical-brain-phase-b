"""STEP 4c: run_turn / resume_turn / gateway_context (spec 3.1 flow table B0-B15, plan Step 4c).

One question runs B0 verify -> B1 load -> B2 normalize -> B3 retrieve -> B4 plan, then one pipeline per
planned sub-question (a card) through `graph.run_cards`, then metrics, the answer step, the session store and the
trace. A card never fails the turn: an unexpected error in a card is that card's status `error` and the error
class is kept in the TraceSink.

Rules kept here:
- turn_id and trace_id are made on the server (uuid4 hex) BEFORE B4. Nothing from the LLM output is used for them.
- The gateway context of every statement takes `policy_hash` from B1 (`ctx.user.policy_hash`), never from
  another place (`gateway_context`).
- B7 runs on every card (also on every resumed card, with `clarify_base` = the paused IR of the stored state).
- A data card is B6 -> the 4b detectors -> B7 on the FINAL IRs -> run (spec 3.1), so B7 checks what runs.
- Every warehouse statement of the turn (data runs, shape, live lookups) uses one GatewayContext with the server
  turn_id and B1's policy_hash, and counts in the shared turn counter. The live lookup and the distinct-values
  source are built per turn from it (TurnDeps.live_for / distinct_for), on the turn's event loop.
- A run that raises is that run status `error` (class name only); its siblings still run (per-run isolation).
- A card runs its blocking database work on its own connection (`deps.store_connect()`), in a worker thread, so
  that cards in parallel never share a connection.
- The statement count of the turn is read from the shared counter in the store (turn_counter).
- Shape (4d), narrate and number check (4e), answer, session and trace (4f) are the interfaces of flow/steps.py.
  Tables, charts and HowMade are made by those steps; this module leaves them empty.
- Result rows live only in memory for one card of one turn: shape returns a ShapedRun, and the card's own
  `shaped` map (run_id -> ShapedRun, built locally per card) goes to card visuals, narrate and number check. It is
  never put on _Turn, TurnDeps, the session store or the trace.
"""
from __future__ import annotations

import asyncio
import dataclasses
import functools
import hashlib
import logging
import re
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, get_args

import psycopg

from phase_b import config
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import ClarifyOption, CrossFactCombine, NotCoveredReason, PlannedSubQuestion
from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse
from phase_b.contracts.run import QueryRun, RowsMeta, TableSpec
from phase_b.contracts.ui import TurnRecord
from phase_b.db import connect
from phase_b.engine import capabilities, unit_guard
from phase_b.engine.crossview import SIDE_NAMES, run_crossview
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.period_sides import split_compare, to_compare_rows
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.flow import b0_auth, b1_load, b2_normalize, b3_rerank, b3_retrieve, b4_plan, b5_clarify, b6_resolve
from phase_b.flow import b7_gates, b7_validate, disclosures, followup, graph, naming, notes, plan_build, routes, security_audit
from phase_b.flow import benchmarks, card_view, dates, notices, problems
from phase_b.flow.b10_shape import TIME_KEY, derived_key, period_text, split_derived_key
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b4_tools import make_tools
from phase_b.flow.b5_clarify import ClarifyAnswer
from phase_b.flow.freshness import Freshness
from phase_b.flow.routes import DistinctValuesSource
from phase_b.flow.steps import (Access, AnswerStep, CardVisualsStep, ConversationStore, EvidenceRecorder, Narration,
                                NarrateStep, NoAccess, NoConversations, NoEvidence, NoProgress, NumberCheckStep,
                                Progress, SessionStore, ShapedRun, ShapeStep, TraceSink)
from phase_b.flow.text_repair import drop_parts
from phase_b.gateway import turn_counter
from phase_b.gateway.gateway import GatewayContext
from phase_b.index import policy, s2
from phase_b.index.s2 import LiveLookup
from phase_b.llm.base import LLM
from phase_b.llm.recording import TURN_LOG, recorded
from phase_b.llm.usage import UsageLog
from phase_b.rca.loop import WhyResult, run_why
from phase_b.rca.tools import RcaContext, periods_of

log = logging.getLogger("phase_b.turn")

_NOT_COVERED = frozenset(get_args(NotCoveredReason))
_OK_RUN = ("ok", "empty")
_FAIL_ORDER = ("policy_denied", "not_covered", "schema_drift", "error")      # worst first
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b|\bFY\s?\d{2}\b", re.IGNORECASE)
_ROLE_OPS = ("eq", "in")

# plain texts of the detector clarify cards (no client terms)
Q_ROLE_TIE = "More than one field fits this value. Which one do you mean?"
Q_OPEN_PERIOD = "The current period has just started. Do you mean the period so far, or the previous full period?"
NOTICE_NO_MATCH = "No data matches a value given for a filter."
Q_VALUE_AMBIGUOUS = "More than one value fits what you wrote. Which one do you mean?"
NOTICE_NUMBER_CHECK = "The summary was withheld because a number in it did not match the data."
NOTICE_NARRATIVE_FAILED = "The summary is not available."
NOTICE_NOT_SAVED = "This answer could not be saved for follow-up questions. Please ask the next question in full."
# a cross-view derived value that is None (a NULL side total) and has no engine label (owner, 19 Dec 2026);
# the second one is for a NULL non-baseline side (provisional, owner to confirm)
LABEL_BASELINE_MISSING = "baseline missing"
LABEL_VALUE_MISSING = "value missing"
_VISUAL_FIELDS = ("kpi_cards", "charts", "tables", "overflow_tables")
# the verdict of a card: the visuals step can never change these
_VERDICT_FIELDS = ("sub_question_id", "question_span", "route", "status", "partial", "narrative", "narrative_notice",
                   "verdict_target_id", "side_status", "not_covered_reason", "not_covered_detail",
                   "offered_alternative", "clarify_state_id", "clarify_question", "clarify_options", "how_made")
NOTICE_WHY_PARTIAL = "The answer is partial: the analysis stopped before it was complete."
Q_WHY_BASELINE = "Compared with what?"
WHY_BASELINE_KINDS = ("previous_period", "same_period_last_year", "arbitrary_periods")
# no `target` compare kind in IR v1: on resume that option is not_covered deferred_feature:target_baseline
WHY_TARGET_OPTION = "target"
WHY_BASELINE_OPTIONS = (("previous period", {"compare": {"kind": "previous_period"}}),
                        ("same period last year", {"compare": {"kind": "same_period_last_year"}}),
                        (WHY_TARGET_OPTION, {}))


@dataclass
class TurnDeps:
    public_key: str
    store_connect: Callable[[], psycopg.Connection]
    engine: CubeEngine
    llm: LLM
    embed_fn: Callable
    live_for: Callable[[LoadedContext, GatewayContext], LiveLookup]            # built per turn
    distinct_for: Callable[[LoadedContext, GatewayContext], DistinctValuesSource]   # built per turn
    shape: ShapeStep
    card_visuals: CardVisualsStep
    narrate: NarrateStep
    number_check: NumberCheckStep
    answer: AnswerStep
    session: SessionStore
    trace: TraceSink
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    rerank_fn: Callable[[str, list[str]], list[float]] | None = None          # None: no re-ranker
    # hooks of the new UI (spec block EF, section 4): nothing happens by default
    progress: Progress = field(default_factory=NoProgress)
    evidence: EvidenceRecorder = field(default_factory=NoEvidence)
    conversations: ConversationStore = field(default_factory=NoConversations)
    access: Access = field(default_factory=NoAccess)
    freshness_for: Callable[[LoadedContext, GatewayContext], Freshness] | None = None      # per turn; None: no date


# ================================================================ small helpers
def gateway_context(ctx: LoadedContext, turn_id: str, *,
                    data_freshness: str | None = None) -> GatewayContext:
    """The context of every warehouse statement of a turn. `policy_hash` is the one B1 made for this user and
    grants (ctx.user.policy_hash); it is never computed or taken from elsewhere. It must be set: a context
    without it would let the cache serve one user's rows to another."""
    if not ctx.user.policy_hash:
        raise ValueError("the context has no policy_hash (B1 load not run)")
    info = policy.get_model(ctx.manifest)
    return GatewayContext(
        tenant_id=ctx.tenant_id, user_id=ctx.user.user_id, turn_id=turn_id,
        model_version=ctx.model_version, policy_hash=ctx.user.policy_hash,
        data_freshness=data_freshness, warehouse_policy=info.tenant.warehouse_policy)


async def _db(deps: TurnDeps, fn, *args, **kwargs):
    """Run fn(conn, ...) on a NEW connection in a worker thread; the connection is closed afterwards."""
    def work():
        with closing(deps.store_connect()) as conn:
            return fn(conn, *args, **kwargs)
    return await asyncio.to_thread(work)


def _card(sq_id: str, span: str, route: str, status: str, **kw) -> AnswerCard:
    return AnswerCard(sub_question_id=sq_id, question_span=span, route=route, status=status,
                      narrative=kw.pop("narrative", None), narrative_notice=kw.pop("narrative_notice", None),
                      how_made=None, verdict_target_id=kw.pop("verdict_target_id", sq_id), **kw)


def _not_covered_fields(code: str | None, detail: str | None) -> dict:
    """reason / detail of a not_covered card. A code that starts with deferred_feature is the reason
    `deferred_feature` with the full code as detail."""
    code = code or "deferred_feature"
    if code.startswith("deferred_feature"):
        return {"not_covered_reason": "deferred_feature",
                "not_covered_detail": code if ":" in code else (detail or code)}
    if code in _NOT_COVERED:
        return {"not_covered_reason": code, "not_covered_detail": detail or None}
    return {"not_covered_reason": "deferred_feature", "not_covered_detail": f"deferred_feature:{code}"}


def _status_card(sq: PlannedSubQuestion, status: str, code: str | None = None, detail: str | None = None,
                 **kw) -> AnswerCard:
    extra = _not_covered_fields(code, detail) if status == "not_covered" else {}
    return _card(sq.sub_question_id, sq.question_span, sq.route, status, **extra, **kw)


def _error_card(sq: PlannedSubQuestion) -> AnswerCard:
    return _card(sq.sub_question_id, sq.question_span, sq.route, "error")


async def _span(deps: TurnDeps, tenant_id: str, turn_id: str, step: str, *, sub_question_id: str | None = None,
                run_id: str | None = None, **fields) -> None:
    """A trace span must never break the turn. The sink may block: it runs in a worker thread."""
    try:
        await asyncio.to_thread(deps.trace.span, tenant_id=tenant_id, turn_id=turn_id, step=step,
                                sub_question_id=sub_question_id, run_id=run_id, **fields)
    except Exception:       # noqa: BLE001 - the trace sink is not allowed to fail a turn
        pass


def _exc_fields(e: BaseException) -> dict:
    """Class name and stable code only: no message text (it could hold SQL or data)."""
    out = {"error": type(e).__name__}
    code = getattr(e, "code", None)
    if isinstance(code, str):
        out["error_code"] = code
    return out


def _worst(statuses: list[str]) -> str:
    for s in _FAIL_ORDER:
        if s in statuses:
            return s
    return "error"


# ================================================================ one turn
@dataclass
class _Turn:
    """What every card of one turn shares. `gctx` carries the server turn_id and B1's policy_hash; `live` and
    `distinct` are built for this turn from it (TurnDeps.live_for / distinct_for), on the turn's event loop."""
    deps: TurnDeps
    ctx: LoadedContext
    turn_id: str
    gctx: GatewayContext
    live: LiveLookup
    distinct: DistinctValuesSource
    now: datetime
    narrations: list[Narration] = field(default_factory=list)
    side_labels: dict[str, dict[str, str]] = field(default_factory=dict)      # run_id -> further sides' IRs
    shaped: dict[str, ShapedRun] = field(default_factory=dict)      # all cards, rows in memory for this turn only
    bases: dict[str, b6_resolve.ResolvedIR] = field(default_factory=dict)      # card with one plan -> what a follow-up starts from
    why_usage: list[WhyResult] = field(default_factory=list)          # B11 LLM use, added to the turn metrics
    choice_notes: dict[str, dict[str, str]] = field(default_factory=dict)      # card -> B4's "default used" note
    question: str = ""              # for the writer, its check and the B7 gates
    guard_units: dict = field(default_factory=dict)     # run_id -> currencies / units of its rows (step 9, BEN-23)
    refusal_texts: dict[str, str] = field(default_factory=dict)      # run_id -> the full text of the engine's refusal
    spans: tuple[str, ...] = ()     # question_span of every card of the turn, for the B7 gates
    # for the stored turn (CNV-1)
    asked: str = ""                 # what the user sent: the question, the chosen option or the free text
    store: bool = True              # False: a refusal of the user, not an answer
    planned: dict[str, PlannedSubQuestion] = field(default_factory=dict)      # card -> the card of B4
    reruns: dict[str, PlannedSubQuestion] = field(default_factory=dict)       # data card -> what a view runs again (5.4)
    rules_removed: frozenset[str] = frozenset()     # followup.removed_rules, for the B7 gate of the rules
    fresh: Freshness | None = None

    async def span(self, step: str, **kw) -> None:
        await _span(self.deps, self.ctx.tenant_id, self.turn_id, step, **kw)

    async def db(self, fn, *args, **kwargs):
        return await _db(self.deps, fn, *args, **kwargs)


def _start(deps: TurnDeps, ctx: LoadedContext, turn_id: str, now: datetime) -> _Turn:
    """Called on the turn's event loop (the live lookup binds to it)."""
    gctx = gateway_context(ctx, turn_id)
    return _Turn(deps=deps, ctx=ctx, turn_id=turn_id, gctx=gctx, live=deps.live_for(ctx, gctx),
                 distinct=deps.distinct_for(ctx, gctx), now=now,
                 fresh=deps.freshness_for(ctx, gctx) if deps.freshness_for else None)


async def _count_unknown_problems(t: _Turn) -> None:
    """HON-05: a number only."""
    ignored = problems.unknown(t.ctx.manifest, t.ctx.data_problems) if t.ctx.data_problems else 0
    if ignored:
        await t.span("data_problems", ignored=ignored)


class _CardDates:
    """HON-50, HON-52: the freshness statements of one card run after the last data query of its plans and before
    any of them is shaped."""

    def __init__(self, t: _Turn, irs: list[IRv1], plans: int):
        self.t, self.irs, self.waiting = t, irs, plans
        self.fresh: Freshness | None = getattr(t, "fresh", None)
        self.queried = asyncio.Event()
        self.date: asyncio.Task | None = None

    def done(self) -> None:
        self.waiting -= 1
        if self.waiting == 0:
            self.queried.set()

    async def plan(self, job: Callable):
        """Run one plan; `job(stamp)` calls `stamp(run)` after its data query, when it has one."""
        arrived = False

        async def stamp(run: QueryRun) -> QueryRun:
            nonlocal arrived
            arrived = True
            self.done()
            await self.queried.wait()           # also without freshness: a total (in shape) comes after every data query
            if self.fresh is None:
                return run
            if self.date is None:
                self.date = asyncio.ensure_future(self.fresh.for_card(self.irs, self.t.now))
            found = await self.date
            return run if found is None else found.stamp(policy.get_model(self.t.ctx.manifest), run)

        try:
            return await job(stamp)
        finally:
            if not arrived:
                self.done()


# ================================================================ hooks of the new UI
# They never fail a turn. Only the class name of an error is logged: a message could hold data.
def _emit(t: _Turn, type_: str, **event) -> None:
    try:
        t.deps.progress.emit(t.turn_id, {"type": type_, **event})
    except Exception as e:      # noqa: BLE001
        log.warning("progress hook failed: %s", type(e).__name__)


def _note(t: _Turn, card_id: str | None, kind: str, started: float, **facts) -> None:
    """One evidence step; `started`: time.monotonic() at its start."""
    try:
        t.deps.evidence.step(t.turn_id, card_id, kind, _ms(started), {"ctx": t.ctx, **facts})
    except Exception as e:      # noqa: BLE001
        log.warning("evidence hook failed: %s", type(e).__name__)


def _rerun(sq: PlannedSubQuestion, irs: list[IRv1], found: list) -> PlannedSubQuestion:
    """5.4: the planned card with the stored values that B6 and the detectors resolved. Time and compare stay as
    planned, and the filters that B6 added (defaults, at the end of the list) are not taken. `found`: per plan, the
    ValueResolutions of B6."""
    plans = []
    for planned, ir, resolutions in zip(sq.query_plans, irs, found):
        dropped = [(r.member, r.op, [i.given for i in r.items]) for r in resolutions
                   if r.source == "filters" and all(i.status == "no_match" for i in r.items)]
        kept = sum(1 for f in planned.filters
                   if (f.member, f.op, [v for v in f.values or [] if isinstance(v, str)]) not in dropped)
        update: dict = {"filters": list(ir.filters[:kept])}
        if planned.compare is not None and ir.compare is not None:
            update["compare"] = planned.compare.model_copy(update={
                "filter_left": ir.compare.filter_left, "filter_right": ir.compare.filter_right})
        plans.append(planned.model_copy(update=update))
    return sq.model_copy(update={"query_plans": plans})


# ================================================================ run results -> QueryRun
def _run_of(sq: PlannedSubQuestion, i: int, ir: IRv1 | None, status: str, *, sql=None, params=None,
            statements: int = 0, cache_hit: bool = False, code: str | None = None) -> QueryRun:
    purpose = sq.purposes[i] if i < len(sq.purposes) else "headline_kpi"
    return QueryRun(run_id=f"{sq.sub_question_id}_r{i}", sub_question_id=sq.sub_question_id, purpose=purpose,
                    ir=ir, sql=sql, params=params, statements=statements, rows_meta=None, shape=None,
                    status=status, error_code=code, cache_hit=cache_hit)


async def _single(t: _Turn, sq: PlannedSubQuestion, i: int, ir: IRv1, resolved,
                  engine_notes: list[str], stamp: Callable | None = None) -> tuple[QueryRun, ShapedRun | None]:
    """One run. Returns the run and, when it ran ok or empty, its ShapedRun (rows in memory only).
    `resolved` is this plan's B6 ResolvedIR; shape gets it for the tz, today, time range and compare."""
    res = await t.deps.engine.run(ir, t.ctx.user, t.gctx, today=resolved.today)
    run = _run_of(sq, i, ir, res.status, sql=res.sql, params=res.params,
                  statements=0 if res.from_cache else (1 if res.sql else 0), cache_hit=res.from_cache,
                  code=res.error_code)
    engine_notes += res.notes
    if getattr(res, "notice", None):
        t.refusal_texts[run.run_id] = res.notice
    if res.status not in _OK_RUN:
        return run, None
    if ir is not None and ir.benchmark is not None:        # step 9 (BEN-23): the currencies / units of the number, for its target
        t.guard_units[run.run_id] = res.guard_units
    # B2: the engine's cut flag reaches B10, which discloses it (owner, 21 Dec 2026)
    run = run.model_copy(update={"rows_meta": RowsMeta(row_count=len(res.rows), truncated=res.truncated,
                                                       grand_total=None)})
    run = await stamp(run) if stamp is not None else run
    shaped = await t.deps.shape.shape(t.ctx, t.gctx, run, res.rows, res.columns, resolved)
    for failed in (a for a in shaped.aux_runs if a.status == "error"):
        await t.span("total_failed", sub_question_id=sq.sub_question_id, run_id=run.run_id, error_code=failed.error_code)
    if res.row_units:
        shaped = _with_units(t, shaped, res.row_units, ir.measures)
    return shaped.run, shaped


def _with_units(t: _Turn, shaped: ShapedRun, units: dict, measures: list[str]) -> ShapedRun:
    """CUR-6: the units that the rows gave. ShapedRun.unit is the one of the first measure; the others have theirs on
    their columns."""
    columns, info = shaped.columns, policy.get_model(t.ctx.manifest)
    for m in measures[1:]:
        columns = naming.row_unit_columns(columns, m, unit_guard.shown_unit(units, m, naming.fixed_unit(info, m)))
    return dataclasses.replace(shaped, unit=unit_guard.shown_unit(units, measures[0], shaped.unit), columns=columns)


def _derived_labels(res, combine) -> dict[str, str]:
    """The engine labels, plus a label for a None value (a NULL side total) without one: LABEL_BASELINE_MISSING
    when the baseline side total is NULL (or unknown), else LABEL_VALUE_MISSING. An op of one of several measures
    ("<op>:<measure>") looks at its own measure only."""
    labels = dict(res.derived_labels)
    base = (res.side_totals or {}).get(combine.baseline_side_index) or {}
    for key, value in res.derived_metrics.items():
        if value is None and key not in labels:
            measure = split_derived_key(key)[1]
            used = [base.get(measure)] if measure else list(base.values()) or [None]
            labels[key] = LABEL_BASELINE_MISSING if None in used else LABEL_VALUE_MISSING
    return labels


async def _cross(t: _Turn, sq: PlannedSubQuestion, irs: list[IRv1], resolved, engine_notes: list[str],
                 stamp: Callable):
    """The cross-view run: query plans compared with each other. `resolved` is the B6 ResolvedIR of the first side (the
    run's IR)."""
    def table(res):
        if res.case == 2:
            return res.columns, res.rows
        idx = sq.combine.side_indices       # cases 1 and 3: the engine total of each side, one row without groups
        totals = tuple(res.side_totals.get(i, {}).get(m) for i in idx for m in irs[i].measures)
        return _total_columns(irs, idx), [totals]
    # the run id uses the first side index, as the error path in _run_plans does: never a clash with a single plan
    first = sq.combine.side_indices[0]
    # the group filters of every side limit the joined rows: B10 and the facts read them from the run
    having = [h for i in sq.combine.side_indices for h in irs[i].having]
    ir = irs[first].model_copy(update={"having": having})
    return await _joined(t, sq, first, ir, irs, sq.combine, table, resolved, engine_notes, stamp)


async def _compared(t: _Turn, sq: PlannedSubQuestion, i: int, ir: IRv1, resolved,
                    engine_notes: list[str], stamp: Callable) -> tuple[QueryRun, ShapedRun | None]:
    """A comparison inside one query plan (CMP-1): two sides with exact dates. The run keeps the asked IR."""
    code = capabilities.refusal(ir, None, t.ctx.manifest, t.deps.engine.dialect)
    if ir.compare.kind == "segments" and ir.compare.filter_left == ir.compare.filter_right:
        code = code or capabilities.SINGLE_VIEW_COMPARE         # both sides are the same data
    elif ir.compare.kind != "segments" and ir.time_grain and None in (resolved.compare.current, resolved.compare.previous):
        code = code or "incompatible_grain"                     # all time has no first bucket to count from
    if code is not None:
        return _run_of(sq, i, ir, "not_covered", code=code), None
    ordered = ir                    # without an order of its own, a breakdown shows the largest current values first
    if ir.dimensions and ir.rank is None and not ir.order_by and ir.time_grain is None:      # a trend: time order
        ordered = ir.model_copy(update={"order_by": [(ir.measures[0], "desc")]})
    sides, combine = split_compare(ordered, resolved.compare)
    run, _, shaped = await _joined(t, sq, i, ir, sides, combine, lambda res: to_compare_rows(res, ir), resolved,
                                   engine_notes, stamp, by_position=True, requested_grain=ir.time_grain)
    return run, shaped


async def _joined(t: _Turn, sq: PlannedSubQuestion, i: int, ir: IRv1, sides: list[IRv1], combine: CrossFactCombine,
                  table: Callable, resolved, engine_notes: list[str], stamp: Callable, **how):
    """Run the sides as one result. Returns (run, CrossViewResult, ShapedRun | None). `ir`: the IR of the run;
    `table`: CrossViewResult -> (columns, rows) for shape; `how`: more arguments of run_crossview."""
    res = await run_crossview(t.deps.engine, sides, combine, t.ctx.user, t.gctx, today=resolved.today, card=True, **how)
    if res.case == 2 and ir.time_grain is not None and res.columns and not how.get("by_position"):
        # the joined time column is "<time dimension>.<grain after the roll-up>"; B10 knows it as TIME_KEY
        at = len(ir.dimensions)
        ir = ir.model_copy(update={"time_grain": res.columns[at].rsplit(".", 1)[1].removeprefix("fiscal_")})
        res = dataclasses.replace(res, columns=[*res.columns[:at], TIME_KEY, *res.columns[at + 1:]])
    run = _run_of(sq, i, ir, res.status, sql=res.sql, params=res.params, statements=res.statements,
                  code=res.error_code)
    engine_notes += res.notes
    if getattr(res, "notice", None):
        t.refusal_texts[run.run_id] = res.notice
    if res.status not in _OK_RUN:
        return run, res, None
    # one key for derived values (owner, 19 Dec 2026): the engine keys them by op (with several measures by op and
    # measure); the run keys them by b10_shape.derived_key(op, measure of the run's IR), the key visuals and B13 read
    measure = ir.measures[0]

    def run_key(key: str) -> str:
        return key if split_derived_key(key)[1] else derived_key(key, measure)

    metrics = {run_key(k): v for k, v in res.derived_metrics.items()}
    labels = {run_key(k): text for k, text in _derived_labels(res, combine).items()}
    run = run.model_copy(update={"derived_metrics": metrics, "derived_labels": labels})
    columns, rows = table(res)
    to_shape = run.model_copy(update={"rows_meta": RowsMeta(row_count=len(rows), truncated=len(rows) < len(res.rows),
                                                            grand_total=None)})
    if res.case != 2:
        to_shape = to_shape.model_copy(update={"ir": ir.model_copy(update={"dimensions": [], "time_grain": None})})
    to_shape = await stamp(to_shape)
    shaped = await t.deps.shape.shape(t.ctx, t.gctx, to_shape, rows, columns, resolved)
    if res.units:       # CUR-6: a fixed symbol is never shown on numbers that have a currency of their own
        shaped = _with_units(t, shaped, res.units, ir.measures if ir.compare is not None else [measure])
    # the engine's cross-view values win over anything shape set; the ShapedRun carries the same run
    final = shaped.run.model_copy(update={"ir": ir, "derived_metrics": metrics,
                                          "derived_labels": {**shaped.run.derived_labels, **labels}})
    return final, res, dataclasses.replace(shaped, run=final)


def _total_columns(irs: list[IRv1], sides: list[int]) -> list[str]:
    """One key per side total. A measure that is on several sides needs the side in the key, in the form of the
    stitched rows ("a:<measure>", the letter = the place in `sides`); else the keys are the measures."""
    plain = [m for i in sides for m in irs[i].measures]
    if len(set(plain)) == len(plain):
        return plain
    return [f"{letter}:{m}" for letter, i in zip(SIDE_NAMES, sides) for m in irs[i].measures]


def _side_columns(t: _Turn, sr: ShapedRun, irs: list[IRv1], resolved: list, combine: CrossFactCombine) -> ShapedRun:
    """NAM-3, NAM-4: a cross-view run has one column set per side; only here are all side IRs and dates known, and
    which side is the baseline of the ops."""
    sides = combine.side_indices
    info = policy.get_model(t.ctx.manifest)
    keys = dict.fromkeys(k for row in sr.rows for k in row)
    cols = naming.describe_columns(info, sr.run, [*keys, *sr.run.derived_metrics],
                                   [naming.with_period(irs[i], resolved[i]) for i in sides])
    first = irs[sides[0]].measures[0]
    if sum(first in irs[i].measures for i in sides) > 1:        # the label is for all sides, not for side a
        label = naming.display_name(info, first)
    else:
        label = next((c.name for c in cols if c.key.removeprefix("a:") == first), sr.measure_label)
    if combine.ops:
        b = combine.baseline_side_index
        theirs = {(side, m) for side in (SIDE_NAMES[sides.index(b)], None) for m in irs[b].measures}
        cols = [dataclasses.replace(c, baseline=naming.split_side(c.key) in theirs) for c in cols]
    subtitle = _side_periods(cols, bool(combine.ops)) if sr.run.shape == "scalar" else None
    return dataclasses.replace(sr, columns=cols, measure_label=label, subtitle=subtitle or sr.subtitle)


def _side_periods(cols: list, ops: bool) -> str | None:
    """The periods of the side totals ("a:<measure>"), when they differ; with ops the baseline is last, after the
    words "compared with"."""
    values = [c for c in cols if naming.split_side(c.key)[0]]
    texts = list(dict.fromkeys(period_text(c.period) for c in sorted(values, key=lambda c: c.baseline)))
    if len(texts) < 2:
        return None
    if ops:
        texts[-1] = f"compared with {texts[-1]}"
    return " | ".join(texts)


# ================================================================ B6 filter values (S2 / live lookup, deny rules applied)
@dataclass
class _Values:
    """Outcome of B6 value resolution for one plan. kind: ok | empty | clarify | refused."""
    ir: IRv1
    kind: str = "ok"
    options: list[ClarifyOption] = field(default_factory=list)
    codes: list[str] = field(default_factory=list)
    dropped: int = 0
    dropped_given: list[str] = field(default_factory=list)      # the user's own words of the dropped values


def _resolve_all(conn, live: LiveLookup, ctx: LoadedContext, irs: list[IRv1]) -> list[list]:
    return [b6_resolve.resolve_values(ir, ctx, conn=conn, live=live) for ir in irs]


def _put_lists(ir: IRv1, lists: dict[str, list]) -> IRv1:
    upd: dict = {"filters": [f for f in lists["filters"] if f is not None]}
    if ir.compare is not None:
        upd["compare"] = ir.compare.model_copy(update={
            "filter_left": [f for f in lists["compare.filter_left"] if f is not None],
            "filter_right": [f for f in lists["compare.filter_right"] if f is not None]})
    return ir.model_copy(update=upd)


def _patch_of(source: str, flist: list) -> dict:
    docs = [f.model_dump(mode="json", exclude_none=True) for f in flist if f is not None]
    return {"filters": docs} if source == "filters" else {"compare": {source.split(".", 1)[1]: docs}}


def _apply_values(ir: IRv1, ress: list) -> _Values:
    """Put the resolved values into the IR. An unresolved value never stays in it: a `no_match` value is dropped
    (eq / in: when no value is left the card has no rows -> `empty`; neq / not_in: the value excludes nothing, the
    filter goes), an `ambiguous` value pauses the card (one option per real value)."""
    if any(r.status == "refused" for r in ress):
        return _Values(ir, "refused", codes=[c for r in ress for c in r.refusal_codes])
    lists = {"filters": list(ir.filters)}
    if ir.compare is not None:
        lists |= {"compare.filter_left": list(ir.compare.filter_left),
                  "compare.filter_right": list(ir.compare.filter_right)}
    handled: set[tuple[str, int]] = set()
    empty, dropped, ambiguous = False, 0, None
    dropped_given: list[str] = []
    for r in ress:
        flist, given = lists[r.source], [i.given for i in r.items]
        k = next((j for j, f in enumerate(flist)
                  if f is not None and (r.source, j) not in handled and f.member == r.member and f.op == r.op
                  and [v for v in f.values if isinstance(v, str)] == given), None)
        if k is None:
            return _Values(ir, "refused", codes=["value_resolution_mismatch"])      # fail closed
        handled.add((r.source, k))
        f, items = flist[k], iter(r.items)
        keep, amb = [], None
        for v in f.values:
            if not isinstance(v, str):
                keep.append(v)
                continue
            it = next(items)
            if it.status == "ok":
                keep.append(it.value)
            elif it.status == "ambiguous":
                keep.append(v)
                amb = amb or it
            else:
                dropped += 1
                dropped_given.append(it.given)
        if amb is not None:
            ambiguous = ambiguous or (r.source, k, amb)
        if not keep:
            empty = empty or f.op in ("eq", "in")
            flist[k] = None
        else:
            flist[k] = f.model_copy(update={"values": keep})
    if empty:
        return _Values(ir, "empty", dropped=dropped, dropped_given=dropped_given)
    new_ir = _put_lists(ir, lists)
    if ambiguous is None:
        return _Values(new_ir, "ok", dropped=dropped, dropped_given=dropped_given)
    source, k, amb = ambiguous
    options = []
    for cand in sorted(set(amb.candidates)):
        alt = list(lists[source])
        alt[k] = alt[k].model_copy(update={"values": [cand if v == amb.given else v for v in alt[k].values]})
        options.append(ClarifyOption(label=cand, ir_patch=_patch_of(source, alt)))
    return _Values(new_ir, "clarify", options=options, dropped=dropped, dropped_given=dropped_given)


# ================================================================ detectors (4b B5), after B6
def _detect(conn, live: LiveLookup, ctx: LoadedContext, sq: PlannedSubQuestion, resolved) -> tuple:
    """Returns (ir, options, question). `options` is None when nothing asks. A tie-break (primary role or the only
    allowed role) is applied to the IR in place of a question."""
    ir = resolved.ir
    info = policy.get_model(ctx.manifest)
    matches: dict[str, set[str]] = {}
    for f in ir.filters:
        if f.op not in _ROLE_OPS or not f.values:
            continue
        group = b5_clarify._role_group(info, ir.view, f.member)
        if len(group) < 2:
            continue
        for d in group:
            for v in f.values:
                try:
                    with connect.tenant_scope(conn, ctx.tenant_id):
                        found = s2.lookup_values(d, str(v), ctx.manifest, ctx.user, live, conn=conn,
                                                 tenant_id=ctx.tenant_id, version=ctx.model_version)
                except s2.LookupRefused:
                    continue
                if any(s2.normalize(x) == s2.normalize(str(v)) for x in found):
                    matches.setdefault(d, set()).add(str(v))
    if matches:
        tie = b5_clarify.role_playing_tie(ctx.manifest, ir, matches, ctx.user)
        if tie.kind == "clarify":
            return ir, tie.options, Q_ROLE_TIE
        if tie.kind in ("primary", "only_allowed"):
            doc = b5_clarify.merge_patch(ir.model_dump(mode="json"), tie.ir_patch)
            ir = IRv1.model_validate(doc)
    tr = ir.time
    if resolved.time.source == "ir" and isinstance(tr, TimeRange) and tr.kind == "relative" \
            and tr.unit in b5_clarify.OPEN_PERIOD_UNITS:
        cal = b6_resolve.calendar_of(ctx.settings)
        first = b6_resolve.resolve_time(tr.model_copy(update={"n": 1}), cal, resolved.today)
        if first is not None:
            opts = b5_clarify.open_period_ambiguity(
                resolved.today, tr, first[0], names_year=bool(_YEAR.search(sq.question_span)))
            if opts:
                return ir, opts, Q_OPEN_PERIOD
    return ir, None, None


def _write_clarify(conn, ctx: LoadedContext, turn_id: str, sq: PlannedSubQuestion, paused_ir: IRv1 | None,
                   options: list[ClarifyOption], now: datetime,
                   paused_card: PlannedSubQuestion | None = None, notes: dict[str, str] | None = None) -> str:
    return b5_clarify.write_state(conn, ctx, turn_id=turn_id, sub_question_id=sq.sub_question_id,
                                  paused_ir=paused_ir, options=options, now=now,
                                  question_span=sq.question_span,
                                  route="why" if sq.route == "why" else "data", paused_card=paused_card, notes=notes)


# ================================================================ one card
async def _validate(t: _Turn, sq: PlannedSubQuestion, clarify_base: IRv1 | None):
    """B7 on `sq` as given (for a data card: its FINAL IRs, after B6 and the detectors)."""
    return await t.db(lambda conn: b7_validate.validate(conn, t.ctx, sq, turn_id=t.turn_id,
                                                        clarify_base=clarify_base, question=t.question or None,
                                                        spans=t.spans,
                                                        rules_removed=getattr(t, "rules_removed", frozenset())))


def _refusal(sq: PlannedSubQuestion, vr) -> AnswerCard | None:
    """The card of a B7 result that is not ok (None when B7 is ok or asks to clarify)."""
    if vr.status == "policy_denied":
        return _status_card(sq, "policy_denied")
    if vr.status == "not_covered" and vr.notice:     # a gate: its code is not a NotCoveredReason (spec 3.5)
        detail = vr.code if vr.code == b7_gates.GENERAL else f"{b7_gates.GENERAL}:{vr.code}"
        return _status_card(sq, "not_covered", b7_gates.GENERAL, detail, narrative_notice=vr.notice)
    if vr.status == "not_covered":
        return _status_card(sq, "not_covered", vr.code, vr.detail or None,
                            offered_alternative=vr.offered_alternative)
    if vr.status == "error":
        return _status_card(sq, "error")
    return None


async def _card_pipeline(t: _Turn, sq: PlannedSubQuestion, *, clarify_base: IRv1 | None = None,
                         detect: bool = True) -> tuple[AnswerCard, list[QueryRun]]:
    """Route -> card. A data card is B6 -> detectors -> B7 on the final IRs -> run (spec 3.1); the other routes
    are B7 -> route. Raises on an unexpected error (the caller turns it into an error card)."""
    paused_card = None
    if plan_build.pending_baseline(sq):       # a comparison without a baseline asks, it is never guessed (PLN-5)
        paused_card, sq = sq, plan_build.ask_baseline(sq)
    if sq.route in ("data", "why"):           # why: B6 -> B7 -> baseline check -> B11 (no detectors)
        return await _data_card(t, sq, clarify_base=clarify_base, detect=detect and sq.route == "data")
    vr = await _validate(t, sq, clarify_base)
    refused = _refusal(sq, vr)
    if refused is not None:
        return refused, []
    if vr.status == "clarify":
        sid = await t.db(_write_clarify, t.ctx, t.turn_id, sq, None, list(sq.clarify_options), t.now, paused_card)
        return _card(sq.sub_question_id, sq.question_span, sq.route, "clarify", clarify_state_id=sid,
                     clarify_question=sq.clarify_question, clarify_options=list(sq.clarify_options)), []
    # ---- B7 ok: by route
    if sq.route == "catalog_overview":
        return routes.catalog_overview(t.ctx, sub_question_id=sq.sub_question_id,
                                       question_span=sq.question_span), []
    if sq.route == "acknowledge":
        return routes.acknowledge(t.ctx, sub_question_id=sq.sub_question_id,
                                  question_span=sq.question_span), []
    if sq.route == "explain":
        return routes.explain(t.ctx, sq.explain_members, sub_question_id=sq.sub_question_id,
                              question_span=sq.question_span), []
    if sq.route == "distinct_values":
        asked = await t.db(lambda conn: b6_resolve.without_hidden_codes(sq.distinct_values, t.ctx, conn=conn))
        res = await t.db(routes.distinct_values, t.ctx, asked, t.distinct,
                         sub_question_id=sq.sub_question_id, question_span=sq.question_span)
        return res.card, ([res.run] if res.run is not None else [])
    return _status_card(sq, "not_covered", "deferred_feature", f"deferred_feature:{sq.route}"), []


async def _lookup_failed(t: _Turn, sq: PlannedSubQuestion, irs: list[IRv1], clarify_base: IRv1 | None,
                         e: s2.LookupFailed) -> AnswerCard:
    """The values of a filter could not be read: the error card of a failed query, never "no value". B7 comes first, as
    on every B6 error path."""
    refused = _refusal(sq, await _validate(t, sq.model_copy(update={"query_plans": irs}), clarify_base))
    if refused is not None:
        return refused
    await t.span("b6_lookup_failed", sub_question_id=sq.sub_question_id, error_code=e.code)
    return _status_card(sq, "error")


async def _data_card(t: _Turn, sq: PlannedSubQuestion, *, clarify_base: IRv1 | None,
                     detect: bool) -> tuple[AnswerCard, list[QueryRun]]:
    # ---- the dates of the measures, before B6
    split = dates.split(policy.get_model(t.ctx.manifest), t.ctx.user, sq)
    if isinstance(split, b7_gates.Refused):
        # B7 first on the given plan, as on the B6 error path below
        refused = _refusal(sq, await _validate(t, sq, clarify_base))
        return refused or _refusal(sq, b7_validate._gate_result(split)), []
    sq = split
    started = time.monotonic()
    # ---- B6 on every plan
    try:
        resolved = [b6_resolve.resolve_ir(p, t.ctx, now=t.now) for p in sq.query_plans]
    except (b6_resolve.DeferredFeature, b6_resolve.ResolveError) as e:
        # B7 first on the planned IRs, so that a refused member is refused (and audited) as without B6
        refused = _refusal(sq, await _validate(t, sq, clarify_base))
        if refused is not None:
            return refused, []
        if isinstance(e, b6_resolve.DeferredFeature):
            return _status_card(sq, "not_covered", e.reason), []
        await t.span("b6_refused", sub_question_id=sq.sub_question_id, error_code=e.reason)
        return _status_card(sq, "error"), []
    irs = [r.ir for r in resolved]
    # ---- B6 filter values: S2 or the live lookup (deny rules applied, counted in the turn); never an unresolved value
    try:
        found = await t.db(_resolve_all, t.live, t.ctx, irs)
    except s2.LookupFailed as e:
        return await _lookup_failed(t, sq, irs, clarify_base, e), []
    outs = [_apply_values(ir, res) for ir, res in zip(irs, found)]
    if any(o.kind == "refused" for o in outs):
        refused = _refusal(sq, await _validate(t, sq.model_copy(update={"query_plans": irs}), clarify_base))
        if refused is not None:
            return refused, []
        code = next(c for o in outs for c in o.codes)
        await t.span("b6_values_refused", sub_question_id=sq.sub_question_id, error_code=code)
        return _status_card(sq, "not_covered", f"deferred_feature:value_resolution_{code}"), []
    chosen = t.choice_notes.get(sq.sub_question_id, {})
    plan_notes = {i: {**chosen, **notes.dropped_note(o.dropped_given, sq.question_span), **notes.default_notes_of(r)}
                  for i, (o, r) in enumerate(zip(outs, resolved))}
    empties = {i for i, o in enumerate(outs) if o.kind == "empty"}
    if empties:
        refused = _refusal(sq, await _validate(t, sq.model_copy(update={"query_plans": irs}), clarify_base))
        if refused is not None:
            return refused, []
        await t.span("b6_no_match", sub_question_id=sq.sub_question_id, error_code="value_no_match",
                     plans=sorted(empties))
        if len(empties) == len(irs) or sq.combine is not None or sq.route == "why":
            runs = [notes.with_notes(_run_of(sq, i, irs[i], "empty", code="value_no_match"), plan_notes[i])
                    for i in range(len(irs))] \
                if sq.combine is None else []
            card = _status_card(sq, "empty", narrative_notice=NOTICE_NO_MATCH,
                                verdict_target_id=runs[0].run_id if runs else sq.sub_question_id)
            card = _with_problems(t, sq, card, irs, [dataclasses.replace(r, ir=ir) for r, ir in zip(resolved, irs)])
            return await _visuals(t, card, {}), runs    # no statement ran: no rows, no narration
    irs = [irs[i] if o.kind == "empty" else o.ir for i, o in enumerate(outs)]
    options = question = None
    clar = next((o for o in outs if o.kind == "clarify"), None)
    if clar is not None:
        if len(irs) != 1 or sq.combine is not None:
            return _status_card(sq, "not_covered", "deferred_feature:ambiguous_value_multi_plan"), []
        options, question = clar.options, Q_VALUE_AMBIGUOUS
    # ---- the 4b detectors (one plan, no combine)
    if detect and options is None and len(irs) == 1 and sq.combine is None:
        try:
            ir, options, question = await t.db(_detect, t.live, t.ctx, sq, dataclasses.replace(resolved[0], ir=irs[0]))
        except s2.LookupFailed as e:
            return await _lookup_failed(t, sq, irs, clarify_base, e), []
        irs = [ir]
    final = sq.model_copy(update={"query_plans": irs})
    # ---- B7 on the final IRs (also when a detector asks: a refused IR is never paused)
    vr = await _validate(t, final, clarify_base)
    refused = _refusal(final, vr)
    if refused is not None:
        return refused, []
    if options:
        sid = await t.db(_write_clarify, t.ctx, t.turn_id, sq, irs[0], list(options), t.now, notes=chosen)
        return _card(sq.sub_question_id, sq.question_span, sq.route, "clarify", clarify_state_id=sid,
                     clarify_question=question, clarify_options=list(options)), []
    if vr.status != "ok":       # B7 returns clarify only for route clarify (b7_validate): fail closed
        return _status_card(sq, "error"), []
    # shape gets the B6 facts (tz, today, time range, compare) with the FINAL IR of each plan (after B6 values and
    # the detectors, which change filters only)
    _note(t, sq.sub_question_id, "scope", started, planned=sq, irs=irs, resolved=resolved, plan_notes=plan_notes)
    _emit(t, "interpreted", card=sq.sub_question_id, ctx=t.ctx, irs=irs)
    if sq.route == "why":
        return await _why_card(t, sq, irs[0], resolved[0].today)
    if not empties:
        t.reruns[sq.sub_question_id] = _rerun(sq, irs, found)
    final_resolved = [dataclasses.replace(r, ir=ir) for r, ir in zip(resolved, irs)]
    if len(irs) == 1:
        t.bases[sq.sub_question_id] = final_resolved[0]
    return await _run_plans(t, sq, irs, final_resolved, skip=empties, plan_notes=plan_notes)


async def _why_card(t: _Turn, sq: PlannedSubQuestion, base: IRv1, today) -> tuple[AnswerCard, list[QueryRun]]:
    """B11 on the baseline (query_plans[0] after B6 and B7). Without a compare baseline the card asks which one
    (the IR is paused); nothing runs."""
    if base.compare is None or base.compare.kind not in WHY_BASELINE_KINDS:
        options = [ClarifyOption(label=label, ir_patch=patch) for label, patch in WHY_BASELINE_OPTIONS]
        sid = await t.db(_write_clarify, t.ctx, t.turn_id, sq, base, options, t.now)
        return _card(sq.sub_question_id, sq.question_span, "why", "clarify", clarify_state_id=sid,
                     clarify_question=Q_WHY_BASELINE, clarify_options=options), []
    rc = RcaContext(engine=t.deps.engine, ctx=t.ctx, gctx=t.gctx, loop=asyncio.get_running_loop(), baseline=base,
                    today=today, runs=[])
    started = time.monotonic()
    res = await run_why(rc, sq.question_span, recorded(t.deps.llm, "why", card=sq.sub_question_id))
    t.why_usage.append(res)
    await t.span("b11", sub_question_id=sq.sub_question_id, status=res.status, partial_reason=res.partial_reason,
                 steps=res.steps, llm_calls=res.llm_calls)
    runs = [r.model_copy(update={"run_id": f"{sq.sub_question_id}_r{i}", "sub_question_id": sq.sub_question_id})
            for i, r in enumerate(res.runs)]
    _note(t, sq.sub_question_id, "calculate", started, runs=runs)
    refused = [r for r in runs if r.error_code in unit_guard.CODES]
    if refused:         # CUR-8: a step over two currencies refuses the card; no finding and no earlier number is kept
        code = refused[0].error_code
        return _status_card(sq, "not_covered", code, verdict_target_id=refused[0].run_id,
                            offered_alternative=_offer(t, code, refused[0].ir)), refused
    card = _status_card(sq, res.status, partial=res.partial,
                        verdict_target_id=runs[0].run_id if runs else sq.sub_question_id)
    if res.status not in ("ok", "partial", "empty"):
        return card, runs
    if res.answer is None:
        return card.model_copy(update={"narrative": None, "narrative_notice": NOTICE_WHY_PARTIAL}), runs
    # the B11 findings are the narrative of the card (no second narration); the number check as on every card
    shaped = _why_shaped(rc, runs)
    t.shaped.update(shaped)
    started = time.monotonic()
    _emit(t, "checking", card=sq.sub_question_id)
    try:
        text = await _good_findings(t, res.answer.findings, runs, shaped)
    except Exception as e:      # noqa: BLE001 - the data stays; the summary is lost
        await t.span("narrate_error", sub_question_id=sq.sub_question_id, **_exc_fields(e))
        return card.model_copy(update={"narrative": None, "narrative_notice": NOTICE_NARRATIVE_FAILED}), runs
    _note(t, sq.sub_question_id, "check", started, passed=text is not None)
    _emit(t, "checked", card=sq.sub_question_id, passed=text is not None)
    if text is None:
        return card.model_copy(update={"narrative": None, "narrative_notice": NOTICE_NUMBER_CHECK}), runs
    return card.model_copy(update={"narrative": text}), runs


async def _good_findings(t: _Turn, findings: list[str], runs: list[QueryRun], shaped: dict[str, ShapedRun]) -> str | None:
    """TXT-20: a finding that fails the number check goes, with the next one when that points back to it. None: none is
    left."""
    async def good(text: str) -> bool:
        return await asyncio.to_thread(t.deps.number_check.check, t.ctx, text, runs, shaped, t.question)

    text = "\n".join(findings)
    if await good(text):
        return text
    failed = [i for i, finding in enumerate(findings) if not await good(finding)]
    text = "\n".join(drop_parts(findings, failed))
    return text if text.strip() and await good(text) else None


def _offer(t: _Turn, code: str | None, ir: IRv1) -> str | None:
    """CUR-7: the offer of a guard refusal, from what this user may see."""
    model = policy.get_model(t.ctx.manifest)
    return unit_guard.offer(code, model, policy.allowed_members(model, t.ctx.user), ir)


def _why_shaped(rc: RcaContext, runs: list[QueryRun]) -> dict[str, ShapedRun]:
    """B11 runs carry no rows: their observation numbers are in derived_metrics, which the number check reads
    from each ShapedRun.run. One ShapedRun per run, with no rows; the subtitle has both periods."""
    periods = " compared with ".join(period_text((p.start, p.end)) for p in periods_of(rc))
    return {r.run_id: ShapedRun(run=r, rows=[], subtitle=periods, measure_label=", ".join(r.ir.measures), unit=None,
                                dimension_label=None) for r in runs}


async def _empty_run(sq: PlannedSubQuestion, i: int, ir: IRv1) -> tuple[QueryRun, None]:
    """B6 no-match plan: no statement ran, so there are no rows and no ShapedRun."""
    return _run_of(sq, i, ir, "empty", code="value_no_match"), None


async def _no_query(sq: PlannedSubQuestion, i: int, ir: IRv1, stamp: Callable) -> tuple[QueryRun, None]:
    return await _empty_run(sq, i, ir)


def _with_problems(t: _Turn, sq: PlannedSubQuestion, card: AnswerCard, irs: list[IRv1], resolved: list) -> AnswerCard:
    """HON-16: data cards with an answer only."""
    if sq.route != "data" or card.status not in ("ok", "partial", "empty") or not getattr(t.ctx, "data_problems", None):
        return card
    return card.model_copy(update={"data_problems": problems.for_card(
        t.ctx.manifest, t.ctx.user, t.ctx.data_problems, irs, resolved)})


async def _run_plans(t: _Turn, sq: PlannedSubQuestion, irs: list[IRv1], resolved: list,
                     skip: set[int] = frozenset(), plan_notes: dict | None = None
                     ) -> tuple[AnswerCard, list[QueryRun]]:
    """Every run of the card in parallel. Per-run isolation (S3): a run that raises is that run status error (class
    name only) and the card is partial when some runs are ok."""
    engine_notes: list[str] = []
    started = time.monotonic()
    cross_idx = set(sq.combine.side_indices) if sq.combine is not None else set()
    jobs: dict = {}
    plans = (sq.combine is not None) + sum(1 for i in range(len(irs)) if i not in cross_idx or i in skip)
    dated = _CardDates(t, irs, plans)
    if sq.combine is not None:
        jobs["cross"] = dated.plan(functools.partial(_cross, t, sq, irs, resolved[sq.combine.side_indices[0]],
                                                     engine_notes))
    for i, ir in enumerate(irs):
        if i in skip:                                   # B6: no value matched, no statement runs for this plan
            jobs[i] = dated.plan(functools.partial(_no_query, sq, i, ir))
        elif i not in cross_idx:
            run_plan = _single if ir.compare is None else _compared
            jobs[i] = dated.plan(functools.partial(run_plan, t, sq, i, ir, resolved[i], engine_notes))
    results = dict(zip(jobs, await asyncio.gather(*jobs.values(), return_exceptions=True)))
    runs: list[QueryRun] = []
    shaped: dict[str, ShapedRun] = {}           # this card only; rows stay in memory (never stored or traced)
    side_status: dict[int, str] = {}
    offered: str | None = None
    for key, res in results.items():
        if isinstance(res, BaseException) and not isinstance(res, Exception):
            raise res                                   # cancellation and the like are not a run error
        i = sq.combine.side_indices[0] if key == "cross" else key
        sr = None
        if isinstance(res, Exception):
            run = _run_of(sq, i, irs[i], "error", code=type(res).__name__)
            await t.span("run_error", sub_question_id=sq.sub_question_id, run_id=run.run_id, **_exc_fields(res))
        elif key == "cross":
            run, cres, sr = res
            side_status, offered = dict(cres.side_status), cres.offered_alternative
            if sr is not None and sr.columns:          # B10 described side a; redo it with every side
                sr = _side_columns(t, sr, irs, resolved, sq.combine)
        else:
            run, sr = res
        label = (notes.merged(plan_notes or {}, sq.combine.side_indices) if key == "cross"
                 else (plan_notes or {}).get(i, {}))
        if key == "cross":      # for HowMade only: added when the answer step is called, after narrate and check
            t.side_labels[run.run_id] = notes.side_ir_labels(irs, sq.combine.side_indices)
        run = notes.with_notes(run, label)
        if sr is not None and sr.run.status in _OK_RUN:      # shape may mark a run error: its rows are not shown
            shaped[run.run_id] = dataclasses.replace(sr, run=notes.with_notes(sr.run, label))
        runs.append(run)
    snap = {**notes.snapshot_note(engine_notes), **notes.rule_note(engine_notes),
            **(notes.duplicate_note(shaped.values()) if sq.combine is None else {})}
    if snap:
        runs = [notes.with_notes(r, snap) for r in runs]
        shaped = {k: dataclasses.replace(v, run=notes.with_notes(v.run, snap)) for k, v in shaped.items()}
    if engine_notes:
        await t.span("engine_notes", sub_question_id=sq.sub_question_id, notes=len(engine_notes))
    _note(t, sq.sub_question_id, "calculate", started, runs=runs)
    statuses = [r.status for r in runs]
    bad = [s for s in statuses if s not in _OK_RUN]
    if not bad:
        status, partial = ("empty" if all(s == "empty" for s in statuses) else "ok"), False
    elif len(bad) == len(statuses):
        status, partial = _worst(bad), False
    else:
        status, partial = "partial", True
    code = next((r.error_code for r in runs if r.status == "not_covered"), None)
    if status == "not_covered" and code is None:
        code = "deferred_feature"
    text = disclosures.NOT_SUPPORTED.get(code)
    if status == "not_covered":
        refused = next((r for r in runs if r.error_code == code and r.ir is not None), None)
        own = getattr(t, "refusal_texts", {}).get(refused.run_id) if refused is not None else None
        text = own or text
        if offered is None and own is None:             # a refusal inside a rule: another grouping does not help
            offered = refused and _offer(t, code, refused.ir)
    card = _status_card(sq, status, code, None, side_status=side_status, partial=partial,
                        offered_alternative=offered,
                        narrative_notice=text if status == "not_covered" else None,
                        verdict_target_id=runs[0].run_id if runs else sq.sub_question_id)
    if status == "empty":       # spec 7.6 / 10: an empty card has no LLM text; it shows B10's note + suggestions
        empty_notes = list(dict.fromkeys(sr.message for sr in shaped.values() if sr.message))
        if empty_notes:
            card = card.model_copy(update={"narrative_notice": " ".join(empty_notes)})
    judgement = None
    if status in ("ok", "partial") and sq.combine is None and len(irs) == 1 and irs[0].benchmark is not None:
        judgement = await _judge(t, irs[0], resolved[0], runs[0].run_id, shaped)
        if judgement is not None and judgement.refused:                    # BEN-27: merge_key_ambiguous
            return _status_card(sq, "not_covered", judgement.refused, None,
                                narrative_notice=disclosures.NOT_SUPPORTED.get(judgement.refused)), runs
        if judgement is not None and judgement.facts:
            labels = {f"{disclosures.NOTE}benchmark": " ".join(judgement.facts)}
            runs = [notes.with_notes(r, labels) if r.run_id == runs[0].run_id else r for r in runs]
            shaped = {k: dataclasses.replace(v, run=notes.with_notes(v.run, labels)) for k, v in shaped.items()}
    if status in ("ok", "partial", "empty"):
        t.shaped.update(shaped)
        started = time.monotonic()
        card = await _visuals(t, card, shaped)
        if judgement is not None:                                       # step 9 (spec EF 5.1.2)
            card = card.model_copy(update={"benchmark": judgement.note()})
            if judgement.table is not None:
                card = card.model_copy(update={"tables": [*card.tables, judgement.table]})
        if status in ("ok", "partial") and irs:
            shown, more = await _notices(t, sq, irs[0], resolved[0])
            if shown or more:
                card = card.model_copy(update={"notices": [*card.notices, *shown],
                                               "notes": [*card.notes, *([more] if more else [])]})
        _show(t, card, started, shaped)
        card = await _narrate(t, card, runs, shaped)
    return _with_problems(t, sq, card, irs, resolved), runs


async def _judge(t: _Turn, ir: IRv1, resolved, run_id: str, shaped: dict[str, ShapedRun]):
    """Step 9: the comparison with the benchmark that the plan asks for (flow/benchmarks.py). None: no rows."""
    sr = shaped.get(run_id)
    if sr is None:
        return None
    try:
        return await benchmarks.judge(t.deps.engine, t.ctx, t.gctx, ir, resolved, sr,
                                      guard_units=t.guard_units.get(run_id))
    except Exception as e:      # noqa: BLE001 - BEN-10: the number stays; the trace keeps the class only
        await t.span("benchmark_error", sub_question_id=sr.run.sub_question_id, run_id=run_id, **_exc_fields(e))
        return benchmarks.not_judged(ir.benchmark)


async def _notices(t: _Turn, sq: PlannedSubQuestion, ir: IRv1, resolved) -> tuple[list, str | None]:
    """Step 9 (BEN-41 to BEN-45): the dated notices of the period of a data card, and "and <n> more". A notice is extra
    information: when the events cannot be read, the card keeps its data and the trace keeps the error class."""
    try:
        return await t.db(notices.for_card, t.ctx, ir, resolved.time.start, resolved.time.end)
    except Exception as e:      # noqa: BLE001 - the data stays; the notices are lost and traced
        await t.span("notices_error", sub_question_id=sq.sub_question_id, **_exc_fields(e))
        return [], None


def _without_values(response: TurnResponse) -> TurnResponse:
    """The response with every visual and table `data` removed (spec 16 amendment 12): row values go only to the
    user who asked, never to S4."""
    def bare(v):
        if isinstance(v, TableSpec):
            return v.model_copy(update={"data": None, "grand_total_text": None})
        return v.model_copy(update={"data": None, "axis_ticks": None, "alternatives": []})

    def card(c: AnswerCard) -> AnswerCard:
        return c.model_copy(update={"headline": None, "benchmark": None,      # a value chip holds a row value
                                    "follow_ups": [f for f in c.follow_ups if not f.startswith(card_view.ONLY)],
                                    **{f: [bare(v) for v in getattr(c, f)] for f in _VISUAL_FIELDS}})
    return response.model_copy(update={"answers": [card(c) for c in response.answers]})


async def _visuals(t: _Turn, card: AnswerCard, shaped: dict[str, ShapedRun]) -> AnswerCard:
    """Card visuals (4d). The verdict fields are always taken back from the input card, so the step can never change
    the status, the narrative or the ids. A failure keeps the card, its status and its runs, with no visuals (like
    narrate)."""
    try:
        built = t.deps.card_visuals.build(t.ctx, card, shaped)
    except Exception as e:      # noqa: BLE001 - the data and the runs stay; the visuals are lost
        await t.span("visuals_error", sub_question_id=card.sub_question_id, **_exc_fields(e))
        return card.model_copy(update={f: [] for f in _VISUAL_FIELDS})
    return built.model_copy(update={f: getattr(card, f) for f in _VERDICT_FIELDS})


def _show(t: _Turn, card: AnswerCard, started: float, shaped: dict[str, ShapedRun]) -> None:
    """PRG-4: the values of the card's visuals, after the shape step."""
    visuals = [*card.charts, *card.kpi_cards]
    if not visuals and not card.tables:
        return
    _note(t, card.sub_question_id, "chart", started, card=card)
    if visuals:
        try:                # UI-1: the ready texts of the lines; like a hook (_emit) they never fail a turn
            info = policy.get_model(t.ctx.manifest)
            visuals = [card_view.visual(info, v, shaped) for v in visuals]
        except Exception as e:      # noqa: BLE001 - B14 makes the texts of the reply and does raise
            log.warning("progress texts failed: %s", type(e).__name__)
        _emit(t, "records", card=card.sub_question_id, ctx=t.ctx, visuals=visuals)
        _emit(t, "chart", card=card.sub_question_id, visual=visuals[0])


async def _narrate(t: _Turn, card: AnswerCard, runs: list[QueryRun],
                   shaped: dict[str, ShapedRun]) -> AnswerCard:
    """narrate (4e) then number check (4e), both on the card's own shaped map. A failure of either keeps the data
    and drops the summary. The LLM use of every Narration is added to the turn metrics."""
    sq_id = card.sub_question_id
    started = time.monotonic()
    try:
        narration = await t.deps.narrate.narrate(t.ctx, card, runs, shaped, t.question)
    except Exception as e:      # noqa: BLE001 - the data stays; the summary is lost
        await t.span("b12", sub_question_id=sq_id, status="error", ms=_ms(started), llm_calls=0,
                     **_exc_fields(e))
        return card.model_copy(update={"narrative": None, "narrative_notice": NOTICE_NARRATIVE_FAILED})
    t.narrations.append(narration)
    _note(t, sq_id, "write", started, narration=narration)
    given = " ".join(r.derived_labels.get(f"{disclosures.NOTE}benchmark", "") for r in runs)
    # ASK-106, ASK-107: the headline passes the same checks as the narrative; both stay, whatever the narrative does
    card = card.model_copy(update={
        "headline": await _checked_headline(t, sq_id, narration.headline, given, runs, shaped) or card.headline,
        "follow_ups": list(dict.fromkeys([*card.follow_ups, *narration.follow_ups]))})
    text = narration.text if narration.text and narration.text.strip() else None
    if text is not None and _judges_without_a_fact(text, given, _names_shown(shaped)):      # BEN-3: facts come as notes
        await t.span("b13", sub_question_id=sq_id, status="fail", ms=0, error_code="judging_word")
        return card.model_copy(update={"narrative": None, "narrative_notice": NOTICE_NUMBER_CHECK})
    await t.span("b12", sub_question_id=sq_id, status="ok" if text else "no_text", ms=_ms(started),
                 llm_calls=narration.llm_calls, error_code=narration.reason or (None if text else "no_text"))
    if text is None:            # nothing for B13 to check
        await t.span("b13", sub_question_id=sq_id, status="skipped", ms=0)
        if card.narrative_notice or card.status not in ("ok", "partial"):
            return card.model_copy(update={"narrative": None})   # the card's own notice stays (e.g. empty)
        # never a silent drop: an ok / partial card says the summary is missing
        return card.model_copy(update={"narrative": None,
                                       "narrative_notice": narration.notice or NOTICE_NARRATIVE_FAILED})
    started = time.monotonic()
    _emit(t, "checking", card=sq_id)
    try:
        good = await asyncio.to_thread(t.deps.number_check.check, t.ctx, text, runs, shaped, t.question)
    except Exception as e:      # noqa: BLE001 - the data stays; the summary is lost
        await t.span("b13", sub_question_id=sq_id, status="error", ms=_ms(started), **_exc_fields(e))
        return card.model_copy(update={"narrative": None, "narrative_notice": NOTICE_NARRATIVE_FAILED})
    await t.span("b13", sub_question_id=sq_id, status="pass" if good else "fail", ms=_ms(started))
    _note(t, sq_id, "check", started, passed=good)
    _emit(t, "checked", card=sq_id, passed=good)
    if not good:
        return card.model_copy(update={"narrative": None, "narrative_notice": NOTICE_NUMBER_CHECK})
    return card.model_copy(update={"narrative": text})


async def _checked_headline(t: _Turn, sq_id: str, headline: str | None, given: str, runs: list[QueryRun],
                            shaped: dict[str, ShapedRun]) -> str | None:
    """None: none written or it failed; B14 then gives the title of the first visual (ASK-105)."""
    if not headline or not headline.strip() or _judges_without_a_fact(headline, given, _names_shown(shaped)):
        return None
    try:
        good = await asyncio.to_thread(t.deps.number_check.check, t.ctx, headline, runs, shaped, t.question)
    except Exception as e:      # noqa: BLE001 - as the check of the narrative: the data stays, the text is lost
        await t.span("b13", sub_question_id=sq_id, status="error", **_exc_fields(e))
        return None
    return headline if good else None


_JUDGING = re.compile(r"\b(" + "|".join(benchmarks.JUDGING) + r")\b", re.IGNORECASE)


def _names_shown(shaped: dict[str, ShapedRun]) -> set[str]:
    """The row values and labels of the card."""
    return {v for sr in shaped.values()
            for v in (sr.measure_label, sr.dimension_label, *(x for row in sr.rows for x in row.values()))
            if isinstance(v, str)}


def _judges_without_a_fact(text: str, facts: str, names: set[str]) -> bool:
    """BEN-3: a judging word in the text that no fact of code gave to the writer. A word inside a name that the card
    shows ("Good Foods") is no judgement. A name that is only the judging word itself does not count as such a name."""
    for name in sorted(names, key=len, reverse=True):
        if _JUDGING.search(name) and re.search(r"\w", _JUDGING.sub("", name)):
            text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", text, flags=re.IGNORECASE)
    allowed = {m.group(1).lower() for m in _JUDGING.finditer(facts)}
    return any(m.group(1).lower() not in allowed for m in _JUDGING.finditer(text))


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _card_fn(t: _Turn, *, detect: bool = True, clarify_base: IRv1 | None = None):
    async def run_card(sq: PlannedSubQuestion, index: int = 0) -> tuple[AnswerCard, list[QueryRun]]:
        started = time.monotonic()
        t.planned[sq.sub_question_id] = sq
        try:
            card, runs = await _card_pipeline(t, sq, clarify_base=clarify_base, detect=detect)
        except Exception as e:      # noqa: BLE001 - one failing card never fails the turn
            await t.span("card_error", sub_question_id=sq.sub_question_id, index=index, **_exc_fields(e))
            card, runs = _error_card(sq), []
        if card.status in ("ok", "partial") and not (card.narrative or "").strip() and not card.narrative_notice:
            # safety net for every route: an ok card never has neither a narrative nor a notice
            await t.span("narrative_missing", sub_question_id=sq.sub_question_id, route=card.route)
            card = card.model_copy(update={"narrative": None, "narrative_notice": NOTICE_NARRATIVE_FAILED})
        await t.span("card", sub_question_id=sq.sub_question_id, index=index, route=sq.route,
                     status=card.status, ms=int((time.monotonic() - started) * 1000))
        return card, runs
    return run_card


# ================================================================ the turn
def _refused_card(span: str, status: str = "policy_denied", sq_id: str = "sq_1", **kw) -> AnswerCard:
    return _card(sq_id, span, "data", status, **kw)


async def _verify(deps: TurnDeps, token: str):
    return await _db(deps, lambda conn: b0_auth.verify_token(token, public_key=deps.public_key,
                                                             audit_conn=conn))


async def _load(deps: TurnDeps, user, session_id: str | None) -> LoadedContext:
    ctx = await _db(deps, lambda conn: b1_load.load(conn, user, session_id=session_id))
    # an expired turn, or one of another model version or policy, never reaches the prompt or a follow-up
    return dataclasses.replace(ctx, session_turns=followup.usable_turns(ctx, deps.now()))


async def _stored_base(t: _Turn, session_id: str | None) -> bool:
    """CNV-12: when no usable session turn has data cards, the newest stored turn that the user may still see is the
    base. True: this context now starts with the stored turn; newer session turns stay after it."""
    if session_id is None or followup.active_cards(t.ctx.session_turns):
        return False
    try:
        turns = await asyncio.to_thread(t.deps.conversations.base_turns, t.ctx, session_id)
    except Exception as e:      # noqa: BLE001 - the question is then planned as a new one
        await t.span("conversation_store_error", **_exc_fields(e))
        return False
    if not turns:
        return False
    t.ctx = dataclasses.replace(t.ctx, session_turns=[*turns, *t.ctx.session_turns])
    return True


async def _plan(t: _Turn, question: str, steps_ms: dict, *, session_ir_active: bool = False):
    """B2 -> B3 -> B4. Returns (plan_result, None) or (None, refusal cards)."""
    deps, ctx = t.deps, t.ctx
    started = time.monotonic()
    norm = b2_normalize.normalize(question)
    reranked: dict | None = None

    def choose(hits: list[str], exact: set[str]) -> list[str]:      # catalog_mode "always_search": inside B3
        nonlocal reranked
        hits, reranked = b3_rerank.order(norm.text, ctx, hits, exact, deps.rerank_fn)
        return hits

    search = config.CATALOG_MODE == "always_search"
    pack = await t.db(lambda conn: b3_retrieve.retrieve(
        conn, ctx.tenant_id, ctx.model_version, ctx.manifest, ctx.user, norm, deps.embed_fn,
        session_ir_active=session_ir_active, choose=choose if search and deps.rerank_fn else None,
        keep=followup.base_members(ctx.session_turns or []) if session_ir_active else frozenset()))
    steps_ms["b2_b3"] = int((time.monotonic() - started) * 1000)
    await t.span("b3", not_covered=pack.not_covered, reason=pack.reason, ms=steps_ms["b2_b3"],
                 code=pack.signals.get("fallback"), top_cosine=pack.top_cosine,
                 member_ids=[m.member_id for m in pack.members if not m.member_id.startswith("view:")][:50])
    _note(t, None, "search", started, pack=pack)
    if not search:
        pack, reranked = await asyncio.to_thread(b3_rerank.apply, pack, norm.text, ctx, deps.rerank_fn)
    if reranked is not None:
        await t.span("rerank", **reranked)
    if pack.not_covered:
        return None, [_card("sq_1", question, "not_covered", "not_covered",
                            **_not_covered_fields(pack.reason, None))]
    started = time.monotonic()
    tools = make_tools(deps.store_connect, ctx, t.live, deps.embed_fn)
    res = await b4_plan.plan(question, pack, ctx, recorded(deps.llm, "plan"), tools)
    t.choice_notes = res.notes
    steps_ms["b4"] = int((time.monotonic() - started) * 1000)
    await t.span("b4", status=res.status, error_code=res.error_code, ms=steps_ms["b4"])
    _note(t, None, "interpret", started, status=res.status, plan=res.plan)
    return res, None


def _metrics(b4, narrations: list[Narration], statements: int, runs: list[QueryRun], steps_ms: dict,
             started: float, why: list[WhyResult] = ()) -> TurnMetrics:
    """LLM use = B4 + every B11 loop + every Narration (spec 7.6, 13); the answer step may add its own."""
    llm = b4.llm if b4 is not None else None
    return TurnMetrics(
        llm_calls=(((llm.llm_calls or 1) if llm else 1) if b4 is not None else 0)     # B4: 2 after a retry
        + sum(w.llm_calls for w in why) + sum(n.llm_calls for n in narrations),
        tool_calls=(len(llm.tool_calls) if llm else 0) + sum(w.steps for w in why),
        tokens_in=((llm.input_tokens or 0) if llm else 0) + sum(w.tokens_in for w in why)
        + sum(n.tokens_in for n in narrations),
        tokens_out=((llm.output_tokens or 0) if llm else 0) + sum(w.tokens_out for w in why)
        + sum(n.tokens_out for n in narrations),
        cost_usd=((llm.cost_usd or 0.0) if llm else 0.0) + sum(w.cost_usd or 0.0 for w in why)
        + sum(n.cost_usd for n in narrations),
        warehouse_statements=statements, cache_hits=sum(1 for r in runs if r.cache_hit),
        latency_ms=int((time.monotonic() - started) * 1000), per_step_ms=dict(steps_ms))


async def _llm_spans(t: _Turn) -> None:
    """LOG-1: one span for each LLM call of the turn; LOG-5: usage that the provider did not give is unknown, not 0."""
    log = TURN_LOG.get()
    for c in log.calls() if log is not None else ():
        await t.span(f"llm_{c.step}", status="ok" if c.status == "ok" else "error", error_code=None if c.status == "ok" else c.status,
                     model=c.model or None, attempt=c.attempt, ms=c.ms, tokens_in=c.tokens_in, tokens_out=c.tokens_out,
                     cost_usd=c.cost_usd, usage_unknown=True if None in (c.tokens_in, c.tokens_out, c.cost_usd) else None)


async def _finish(deps: TurnDeps, t: _Turn | None, turn_id: str, trace_id: str, session_id,
                  cards: list[AnswerCard], runs: list[QueryRun], overflow: list[str], b4, steps_ms: dict,
                  started: float) -> TurnResponse:
    ctx = t.ctx if t is not None else None
    statements = 0
    if ctx is not None:
        statements = await _db(deps, turn_counter.count, ctx.tenant_id, turn_id)
    metrics = _metrics(b4, t.narrations if t is not None else [], statements, runs, steps_ms, started,
                       t.why_usage if t is not None else [])
    runs_by_card: dict[str, list[QueryRun]] = {c.sub_question_id: [] for c in cards}
    for r in runs:
        r = notes.with_notes(r, t.side_labels.get(r.run_id, {})) if t is not None else r
        runs_by_card.setdefault(r.sub_question_id, []).append(r)
    response = await deps.answer.build(ctx=ctx, turn_id=turn_id, trace_id=trace_id, cards=cards,
                                       runs_by_card=runs_by_card, overflow_clauses=overflow, metrics=metrics,
                                       shaped=t.shaped if t is not None else None)
    response = card_view.stamp(response, session_id or turn_id, t.now if t is not None else deps.now(),
                               {**t.planned, **t.reruns} if t is not None else {})
    if t is not None:
        await _llm_spans(t)
        await t.span("answer", cards=len(cards), statements=statements)
        saved = True
        try:
            await asyncio.to_thread(deps.session.save_turn, ctx, session_id=session_id, turn_id=turn_id,
                                    plan=b4.plan if b4 is not None else None, runs_by_card=runs_by_card,
                                    response=_without_values(response), bases=t.bases)
        except Exception as e:      # noqa: BLE001 - the finished answer stays; the user is told, the log has the error
            saved = False
            await t.span("session", saved=False, **_exc_fields(e))
            response = _with_not_saved_notice(response)
        if saved:
            await t.span("session", saved=True)
        response = await _keep(t, session_id, response, runs_by_card, noticed=not saved)
    return response


async def _keep(t: _Turn, session_id: str | None, response: TurnResponse, runs_by_card: dict[str, list[QueryRun]],
                *, noticed: bool) -> TurnResponse:
    """The evidence and the stored turn (CNV-1). Evidence that fails is left out; a turn that cannot be stored gets
    the notice of today, once (CNV-11)."""
    deps, ctx = t.deps, t.ctx
    calls = TURN_LOG.get()
    calls = calls.calls() if calls is not None else ()
    if response.turn_summary is not None:
        _note(t, None, "summary", time.monotonic() - sum(c.ms for c in calls if c.step == "summary") / 1000)
    try:
        evidence = deps.evidence.build(t.turn_id, response, calls) or None
    except Exception as e:      # noqa: BLE001
        log.warning("evidence hook failed: %s", type(e).__name__)
        evidence = None
    if not t.store or isinstance(deps.conversations, NoConversations):      # no store: no record is made
        return response

    def plan_of(card_id: str) -> dict:
        base, rerun = t.bases.get(card_id), t.reruns.get(card_id)
        ran = any(r.status in _OK_RUN for r in runs_by_card.get(card_id, []))
        return {"base": followup.base_of(base, ctx) if base else None,
                "rerun": rerun.model_dump(mode="json") if rerun is not None and ran else None}

    try:
        access = await asyncio.to_thread(deps.access.record, ctx, response, runs_by_card, t.planned)
        record = TurnRecord(
            turn_id=t.turn_id, conversation_id=session_id or t.turn_id, question=t.asked, created_at=t.now,
            response=response.model_dump(mode="json"), evidence=evidence,
            plans={c.sub_question_id: plan_of(c.sub_question_id) for c in response.answers}, access=access)
        await asyncio.to_thread(deps.conversations.save, ctx, record)
    except Exception as e:      # noqa: BLE001 - the finished answer stays; the user is told
        await t.span("conversation_store_error", **_exc_fields(e))
        return response if noticed else _with_not_saved_notice(response)
    return response


def _with_not_saved_notice(response: TurnResponse) -> TurnResponse:
    """A follow-up would change an OLDER answer, because this one is not in the session: the user must know it."""
    return response.model_copy(update={"answers": [
        c.model_copy(update={"narrative_notice": f"{c.narrative_notice} {NOTICE_NOT_SAVED}" if c.narrative_notice
                             else NOTICE_NOT_SAVED}) for c in response.answers]})


async def _ask_full_question(t: _Turn, question: str) -> AnswerCard:
    """A follow-up with nothing to change. The state has no options and no question span: the user's reply is planned
    as a new question on its own."""
    sid = await t.db(lambda conn: b5_clarify.write_state(conn, t.ctx, turn_id=t.turn_id, sub_question_id="sq_1",
                                                         paused_ir=None, options=[], now=t.now))
    return _card("sq_1", question, "clarify", "clarify", clarify_state_id=sid, clarify_question=followup.Q_FULL)


async def _plan_and_run(t: _Turn, trace_id: str, question: str, session_id: str | None, steps_ms: dict,
                        started: float, *, session_ir_active: bool = False) -> TurnResponse:
    deps, turn_id = t.deps, t.turn_id
    t.question = question
    b4, refusal = await _plan(t, question, steps_ms, session_ir_active=session_ir_active)
    if refusal is not None:
        return await _finish(deps, t, turn_id, trace_id, session_id, refusal, [], [], None, steps_ms, started)
    if b4.status != "ok":
        cards = [_card("sq_1", question, "data", "error")]
        return await _finish(deps, t, turn_id, trace_id, session_id, cards, [], [], b4, steps_ms, started)
    t0 = time.monotonic()
    planned = list(b4.plan.sub_questions)
    if b4.plan.follow_up is not None:
        changed = followup.sub_question(question, b4.plan.follow_up, t.ctx.session_turns, ctx=t.ctx)
        await t.span("follow_up", edits=len(b4.plan.follow_up.edits), route=changed.route if changed else "clarify")
        if changed is None:
            card = await _ask_full_question(t, question)
            return await _finish(deps, t, turn_id, trace_id, session_id, [card], [], [], b4, steps_ms, started)
        if isinstance(changed, followup.Message):
            card = _card("sq_1", question, changed.route, "ok", narrative=changed.text)
            return await _finish(deps, t, turn_id, trace_id, session_id, [card], [], [], b4, steps_ms, started)
        planned = [changed]
        t.rules_removed = followup.removed_rules(b4.plan.follow_up, t.ctx.session_turns)
    t.spans = tuple(sq.question_span for sq in planned)
    pairs = await graph.run_cards(_card_fn(t), planned)
    steps_ms["cards"] = int((time.monotonic() - t0) * 1000)
    cards = [c for c, _ in pairs]
    runs = [r for _, rs in pairs for r in rs]
    return await _finish(deps, t, turn_id, trace_id, session_id, cards, runs, list(b4.plan.overflow_clauses),
                         b4, steps_ms, started)


async def run_turn(token: str, question: str, session_id: str | None, *,
                   deps: TurnDeps) -> TurnResponse:
    TURN_LOG.set(UsageLog())
    started, steps_ms = time.monotonic(), {}
    turn_id, trace_id = uuid.uuid4().hex, uuid.uuid4().hex          # server-made, before B4
    now = deps.now()
    user = await _verify(deps, token)                               # AuthRefused propagates
    try:
        ctx = await _load(deps, user, session_id)
    except b1_load.LoadRefused as e:
        _accepted(deps, turn_id, session_id, None, now)
        await _span(deps, user.tenant_id, turn_id, "b1_refused", reason=e.reason)
        return await _finish(deps, None, turn_id, trace_id, session_id,
                             [_refused_card(question)], [], [], None, steps_ms, started)
    _accepted(deps, turn_id, session_id, ctx, now)
    t = _start(deps, ctx, turn_id, now)
    await t.span("b1", model_version=ctx.model_version)
    t.asked = question
    stored = await _stored_base(t, session_id)
    await _count_unknown_problems(t)
    # B3 skips its no-match refusal for a follow-up: only with a session, from the turns B1 loaded for it
    active = stored or (session_id is not None
                        and SessionStoreImpl(deps.store_connect, now=lambda: now).has_active_ir(ctx))
    return await _plan_and_run(t, trace_id, question, session_id, steps_ms, started, session_ir_active=active)


def _accepted(deps: TurnDeps, turn_id: str, session_id: str | None, ctx: LoadedContext | None, now: datetime) -> None:
    """PRG: the first event, after the token is verified and the model is loaded (its locale writes the time)."""
    try:
        deps.progress.emit(turn_id, {"type": "accepted", "turn_id": turn_id,
                                     "conversation_id": session_id or turn_id, "ctx": ctx, "now": now})
    except Exception as e:      # noqa: BLE001
        log.warning("progress hook failed: %s", type(e).__name__)


# ================================================================ resume
def _read_paused(conn, ctx: LoadedContext, state_id: str) -> tuple[IRv1 | None, str | None]:
    """The paused IR and the question span of the user's own state (read BEFORE b5.resume consumes it)."""
    with connect.tenant_scope(conn, ctx.tenant_id):
        row = conn.execute("SELECT payload FROM phase_b.clarify_state WHERE tenant_id = %s "
                           "AND clarify_state_id = %s AND user_id = %s",
                           (ctx.tenant_id, state_id, ctx.user.user_id)).fetchone()
    payload = (row[0] if row else None) or {}
    paused = payload.get("paused_ir")
    return (IRv1.model_validate(paused) if paused is not None else None), payload.get("question_span")


def _session_is_usable(conn, ctx: LoadedContext, session_id: str) -> bool:
    """False (and ONE security_audit row) when the session has turns of another user. A session id without rows is
    a new session. The payload holds a hash of the id and a code only."""
    with connect.tenant_scope(conn, ctx.tenant_id):
        other = conn.execute("SELECT 1 FROM phase_b.session_turns WHERE tenant_id = %s AND session_id = %s "
                             "AND user_id IS DISTINCT FROM %s LIMIT 1",
                             (ctx.tenant_id, session_id, ctx.user.user_id)).fetchone()
        if other is None:
            return True
        security_audit.write_event(conn, ctx.tenant_id, ctx.user.user_id, "session_owner_mismatch",
                                   {"reason": "session_of_another_user",
                                    "session_id_sha256": hashlib.sha256(session_id.encode()).hexdigest()})
    return False


async def resume_turn(token: str, clarify_state_id: str, answer: ClarifyAnswer, *, deps: TurnDeps,
                      session_id: str | None = None) -> TurnResponse:
    """Resume a paused card. `session_id` is the caller's session (S9): the clarify state cannot hold it (its
    contract forbids extra keys), so it is passed here and B1 loads it as in run_turn (B1 reads only this user's
    turns of that session)."""
    TURN_LOG.set(UsageLog())
    started, steps_ms = time.monotonic(), {}
    turn_id, trace_id = uuid.uuid4().hex, uuid.uuid4().hex
    now = deps.now()
    user = await _verify(deps, token)
    try:
        ctx = await _load(deps, user, session_id)
    except b1_load.LoadRefused as e:
        _accepted(deps, turn_id, session_id, None, now)
        await _span(deps, user.tenant_id, turn_id, "b1_refused", reason=e.reason)
        return await _finish(deps, None, turn_id, trace_id, session_id, [_refused_card("")], [], [], None,
                             steps_ms, started)
    _accepted(deps, turn_id, session_id, ctx, now)
    t = _start(deps, ctx, turn_id, now)
    if session_id is not None and not await t.db(_session_is_usable, ctx, session_id):
        await t.span("session_owner_mismatch")
        t.store = False
        return await _finish(deps, t, turn_id, trace_id, None, [_refused_card("")], [], [], None, steps_ms,
                             started)
    await _count_unknown_problems(t)
    paused, span = await t.db(_read_paused, ctx, clarify_state_id)
    res = await t.db(lambda conn: b5_clarify.resume(conn, ctx, clarify_state_id, answer, now=now))
    await t.span("b5_resume", outcome=res.outcome, code=res.code)
    sq_id, span = res.sub_question_id or "sq_1", span or res.question_span or ""
    t.asked = answer.free_text or res.option_label or answer.option_label or span       # CNV-2
    stored = await _stored_base(t, session_id)
    ctx = t.ctx

    async def finish(cards, runs=()):
        return await _finish(deps, t, turn_id, trace_id, session_id, cards, list(runs), [], None, steps_ms,
                             started)

    if res.outcome == "refused":
        status = "error" if res.code == "unknown_option" else "policy_denied"
        t.store = status == "error"      # the API turns a refused state into 403: nothing to store
        return await finish([_refused_card(span, status, sq_id)])
    if res.outcome == "error":
        return await finish([_refused_card(span, "error", sq_id)])
    if res.outcome in ("restart", "free_text"):
        question = (f"{span}\n{res.free_text}".strip() if res.outcome == "free_text" else span)
        if not question:
            return await finish([_refused_card(span, "error", sq_id)])
        return await _plan_and_run(t, trace_id, question, session_id, steps_ms, started,
                                   session_ir_active=stored or res.paused_ir is not None)
    # the clarify state holds the part of the paused card only, not the whole question of the earlier turn
    t.question, t.spans = span, (span,)
    # run_option: B6 -> B7 (final IR, clarify_base = the paused IR; B7 ALWAYS runs on resume) -> run
    why = res.route == "why"
    sq = PlannedSubQuestion(sub_question_id=sq_id, question_span=span, route=res.route, query_plans=[res.ir],
                            purposes=["rca_step" if why else "headline_kpi"])
    if why and res.option_label == WHY_TARGET_OPTION:       # no target compare kind in IR v1: never re-ask
        return await finish([_status_card(sq, "not_covered", "deferred_feature:target_baseline")])
    if res.paused_card is not None:       # the picked side is the baseline of the whole paused comparison
        sq = plan_build.with_baseline(res.paused_card, res.option_label, policy.get_model(ctx.manifest))
    t.choice_notes = {sq_id: res.notes}
    t0 = time.monotonic()
    card, runs = await _card_fn(t, detect=False, clarify_base=paused)(sq, 0)
    steps_ms["cards"] = int((time.monotonic() - t0) * 1000)
    return await finish([card], runs)
