"""Typed Protocols for the parts built after 4c (4d shape, 4e narrate and number check, 4f answer,
session, trace) and minimal fakes used by tests and by 4c. The fakes hold no business logic.
These signatures are the contract for 4d, 4e and 4f. Synthetic names only.

Result rows live only in memory for one turn: ShapeStep returns them inside a ShapedRun, and turn.py passes the
card's `shaped` map (run_id -> ShapedRun) to CardVisualsStep, NarrateStep and NumberCheckStep. They are never
given to the SessionStore or the TraceSink."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Mapping, Protocol, runtime_checkable

from phase_b.contracts.plan import PlanOutput
from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b6_resolve import ResolvedIR
from phase_b.flow.naming import ColumnInfo, row_unit_columns

if TYPE_CHECKING:
    from phase_b.contracts.plan import PlannedSubQuestion
    from phase_b.contracts.ui import TurnRecord
    from phase_b.gateway.gateway import GatewayContext
    from phase_b.llm.usage import LlmCall


@dataclass(frozen=True)
class Narration:
    """B12 output with its LLM usage (spec 7.6, 13). The turn adds it to the turn metrics."""
    text: str | None
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    notice: str | None = None       # shown on the card when there is no text
    reason: str | None = None       # why there is no text or a repaired one (trace only, e.g. too_long)
    headline: str | None = None     # of a narrate call: checked by the writer, checked again by the turn
    follow_ups: tuple[str, ...] = ()


@dataclass(frozen=True)
class ShapedRun:
    """One run after B10 (4d): the run, its rows as dicts (column -> value) and the facts the visuals and B12
    need. Held in memory for one turn only; never stored in S4 or written to traces."""
    run: QueryRun
    rows: list[dict] = field(repr=False)        # never printed by an accidental log or traceback
    subtitle: str
    measure_label: str
    unit: str | None
    dimension_label: str | None
    display_formats: dict[str, str] = field(default_factory=dict)
    asked_for: bool = False
    suggestions: list[str] = field(default_factory=list)
    message: str | None = None
    narrate: bool = True
    notices: list[str] = field(default_factory=list)
    aux_runs: list[QueryRun] = field(default_factory=list)
    # Q13: time buckets after data_as_of (or today): kept with value None, "no data yet"; never 0, never gap-filled
    no_data_buckets: tuple[str, ...] = ()
    columns: list[ColumnInfo] = field(default_factory=list)      # NAM-3: one per row column and derived value
    measure_labels: dict[str, str] = field(default_factory=dict)    # measure id -> its name without a side or a period

    def __post_init__(self):
        # CUR-6: `unit` wins over the model's unit, also after a later dataclasses.replace (turn._single)
        if self.columns and self.run.ir is not None:
            object.__setattr__(self, "columns",
                               row_unit_columns(self.columns, self.run.ir.measures[0], self.unit))


@runtime_checkable
class ShapeStep(Protocol):
    """Implemented by 4d (B10). Async and non-blocking: await only. It may run warehouse
    statements (grand total, SEC-9 denominator, the empty-result diagnostic) only through `gctx`, so every
    statement carries the turn id and counts in the per-turn cap. `resolved` is the B6 ResolvedIR of the run
    (tz, today, time range, compare); turn.py always passes it (owner decision, 19 Dec 2026)."""
    async def shape(self, ctx: LoadedContext, gctx: GatewayContext, run: QueryRun,
                    rows: list[tuple], columns: list[str],
                    resolved: ResolvedIR | None = None) -> ShapedRun: ...


@runtime_checkable
class CardVisualsStep(Protocol):
    """Implemented by 4d (visuals). Sync, code only: no LLM, no warehouse, no blocking I/O. Called once per
    ok / partial / empty card, before narrate. Returns the card with kpi_cards, charts, tables and
    overflow_tables filled from the card's shaped runs."""
    def build(self, ctx: LoadedContext, card: AnswerCard, shaped: Mapping[str, ShapedRun]) -> AnswerCard: ...


@runtime_checkable
class NarrateStep(Protocol):
    """Implemented by 4e (B12). Async, non-blocking. It may call the LLM; every call must be
    reported in the returned Narration (calls, tokens, cost). No warehouse access. `question`: what the user asked
    (all of it; card.question_span is the part of this card)."""
    async def narrate(self, ctx: LoadedContext, card: AnswerCard, runs: list[QueryRun],
                      shaped: Mapping[str, ShapedRun], question: str) -> Narration: ...


@runtime_checkable
class NumberCheckStep(Protocol):
    """Implemented by 4e (B13). Sync, code only: no LLM, no warehouse, no blocking I/O. It can take seconds:
    the caller runs it in a thread. `ctx` is the turn's LoadedContext: numbers are parsed with the tenant locale (owner Q1,
    19 Dec 2026). `question`: the text may repeat its numbers."""
    def check(self, ctx: LoadedContext, narrative: str | None, runs: list[QueryRun],
              shaped: Mapping[str, ShapedRun], question: str = "") -> bool: ...


@runtime_checkable
class AnswerStep(Protocol):
    """Implemented by 4f (B14). Async, non-blocking. It may make the 0-or-1 summary LLM call
    and must add that usage to the metrics it returns. No warehouse access. `shaped` (run_id -> ShapedRun, all cards
    of the turn) is in memory for this call only: used to check the summary; never stored or traced."""
    async def build(self, *, ctx: LoadedContext, turn_id: str, trace_id: str, cards: list[AnswerCard],
                    runs_by_card: dict[str, list[QueryRun]], overflow_clauses: list[str],
                    metrics: TurnMetrics, shaped: Mapping[str, ShapedRun] | None = None) -> TurnResponse: ...


@runtime_checkable
class SessionStore(Protocol):
    """Implemented by 4f (S4). Blocking I/O is allowed: turn.py calls it through
    asyncio.to_thread. No LLM, no warehouse."""
    def save_turn(self, ctx: LoadedContext, *, session_id: str | None, turn_id: str,
                  plan: PlanOutput | None, runs_by_card: dict[str, list[QueryRun]],
                  response: TurnResponse, bases: dict[str, ResolvedIR] | None = None) -> None: ...


@runtime_checkable
class TraceSink(Protocol):
    """Implemented by 4f (B15). Blocking I/O is allowed: called through asyncio.to_thread.
    No LLM, no warehouse. It must never raise into the turn."""
    def span(self, *, tenant_id: str, turn_id: str, step: str, sub_question_id: str | None = None,
             run_id: str | None = None, **fields) -> None: ...


# ================================================================ hooks of the new UI (spec block EF, section 4)
# A hook never fails a turn: turn.py catches what it raises.
@runtime_checkable
class Progress(Protocol):
    """Step 13 (flow/progress.py). Called on the turn's event loop: it must not block."""
    def emit(self, turn_id: str, event: dict) -> None: ...


@runtime_checkable
class EvidenceRecorder(Protocol):
    """Step 12 (flow/evidence.py)."""
    def step(self, turn_id: str, card: str | None, kind: str, ms: int, facts: dict) -> None: ...

    def build(self, turn_id: str, response: TurnResponse, calls: tuple[LlmCall, ...]) -> dict: ...


@runtime_checkable
class ConversationStore(Protocol):
    """Step 14 (db/conversations.py). Blocking I/O is allowed: called through asyncio.to_thread."""
    def save(self, ctx: LoadedContext, record: TurnRecord) -> None: ...

    def read_turn(self, ctx: LoadedContext, turn_id: str) -> TurnRecord | None: ...

    def base_turns(self, ctx: LoadedContext, conversation_id: str) -> list[dict]: ...


@runtime_checkable
class Access(Protocol):
    """Step 14 (flow/access.py)."""
    def record(self, ctx: LoadedContext, response: TurnResponse, runs_by_card: dict[str, list[QueryRun]],
               planned: dict[str, PlannedSubQuestion] | None = None) -> dict: ...

    def allowed(self, ctx: LoadedContext, record: dict) -> bool: ...


class NoProgress:
    def emit(self, turn_id: str, event: dict) -> None:
        return None


class NoEvidence:
    def step(self, turn_id: str, card: str | None, kind: str, ms: int, facts: dict) -> None:
        return None

    def build(self, turn_id: str, response: TurnResponse, calls: tuple[LlmCall, ...]) -> dict:
        return {}


class NoConversations:
    def save(self, ctx: LoadedContext, record: TurnRecord) -> None:
        return None

    def read_turn(self, ctx: LoadedContext, turn_id: str) -> TurnRecord | None:
        return None

    def base_turns(self, ctx: LoadedContext, conversation_id: str) -> list[dict]:
        return []


class NoAccess:
    def record(self, ctx: LoadedContext, response: TurnResponse, runs_by_card: dict[str, list[QueryRun]],
               planned: dict[str, PlannedSubQuestion] | None = None) -> dict:
        return {}

    def allowed(self, ctx: LoadedContext, record: dict) -> bool:
        return False


class FakeShape:
    async def shape(self, ctx: LoadedContext, gctx: GatewayContext, run: QueryRun,
                    rows: list[tuple], columns: list[str],
                    resolved: ResolvedIR | None = None) -> ShapedRun:
        scalar = len(rows) == 1 and not (run.ir is not None and run.ir.dimensions)
        shaped = run.model_copy(update={
            "shape": "scalar" if scalar else "category_breakdown",
            "rows_meta": RowsMeta(row_count=len(rows), truncated=False, grand_total=None)})
        measure = run.ir.measures[0].split(".", 1)[-1] if run.ir is not None and run.ir.measures else ""
        return ShapedRun(run=shaped, rows=[dict(zip(columns, r)) for r in rows], subtitle="",
                         measure_label=measure, unit=None, dimension_label=None)


class FakeCardVisuals:
    def build(self, ctx: LoadedContext, card: AnswerCard, shaped: Mapping[str, ShapedRun]) -> AnswerCard:
        return card


class FakeNarrate:
    async def narrate(self, ctx: LoadedContext, card: AnswerCard, runs: list[QueryRun],
                      shaped: Mapping[str, ShapedRun], question: str) -> Narration:
        return Narration(text=None)


class FakeNumberCheck:
    def check(self, ctx: LoadedContext, narrative: str | None, runs: list[QueryRun],
              shaped: Mapping[str, ShapedRun], question: str = "") -> bool:
        return True


class FakeAnswer:
    async def build(self, *, ctx: LoadedContext, turn_id: str, trace_id: str, cards: list[AnswerCard],
                    runs_by_card: dict[str, list[QueryRun]], overflow_clauses: list[str],
                    metrics: TurnMetrics, shaped: Mapping[str, ShapedRun] | None = None) -> TurnResponse:
        return TurnResponse(turn_id=turn_id, trace_id=trace_id, turn_summary=None, answers=cards,
                            overflow_clauses=overflow_clauses, metrics=metrics)


@dataclass
class MemorySessionStore:
    saved: list[tuple[str, TurnResponse]] = field(default_factory=list)

    def save_turn(self, ctx: LoadedContext, *, session_id: str | None, turn_id: str,
                  plan: PlanOutput | None, runs_by_card: dict[str, list[QueryRun]],
                  response: TurnResponse, bases: dict[str, ResolvedIR] | None = None) -> None:
        self.saved.append((turn_id, response))


@dataclass
class ListTraceSink:
    events: list[tuple] = field(default_factory=list)

    def span(self, *, tenant_id: str, turn_id: str, step: str, sub_question_id: str | None = None,
             run_id: str | None = None, **fields) -> None:
        self.events.append((tenant_id, turn_id, step, sub_question_id, run_id, fields))
