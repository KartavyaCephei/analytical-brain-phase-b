"""Requests and replies of the new UI (spec block EF, sections 5 and 6) and the stored form of a turn. The types of the
frontend are made from these classes (scripts/export_ui_schema.py)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import model_validator

from phase_b.contracts.base import Contract
from phase_b.contracts.response import TurnResponse
from phase_b.contracts.run import TableSpec, VisualSpec

Tone = Literal["better", "worse", "neutral"]


class Cell(Contract):
    text: str
    value: float | None = None
    tone: Tone | None = None


class TurnRecord(Contract):
    """One stored turn (CNV-1). `response` is the reply as the user got it; a stored one is never validated against a
    newer contract (UI-14). `plans`: card id -> {"base": followup.base_of or None, "rerun": PlannedSubQuestion or None}."""
    turn_id: str
    conversation_id: str
    question: str
    created_at: datetime
    response: dict
    evidence: dict | None = None
    plans: dict = {}
    access: dict = {}


# ---------- step 11: GET /me ----------
class AreaRef(Contract):
    name: str
    label: str


class Example(Contract):
    question: str


class MeReply(Contract):
    user_id: str
    client_name: str | None = None
    area_label: str | None = None
    onboarding_url: str | None = None
    data_as_of_text: str | None = None
    locale: str
    timezone: str
    today_text: str
    can_view_sql: bool
    default_area: str
    areas: list[AreaRef]
    examples: list[Example] = []


# ---------- step 12: GET /turns/{turn_id}/evidence ----------
class EvidenceFact(Contract):
    label: str
    text: str
    code: bool = False


class EvidenceStep(Contract):
    kind: Literal["interpret", "search", "scope", "calculate", "chart", "write", "check", "summary"]
    title: str
    selection: str | None = None
    time_text: str
    cost_text: str | None = None
    model: str | None = None
    ai: bool
    why: str
    facts: list[EvidenceFact] = []


class EvidenceGroup(Contract):
    sub_question_id: str | None = None
    title: str
    steps: list[EvidenceStep] = []


class EvidenceReply(Contract):
    turn_id: str
    question: str
    state: Literal["shown", "hidden"]
    total_time_text: str | None = None
    total_cost_text: str | None = None
    parallel: bool = False
    groups: list[EvidenceGroup] = []


# ---------- step 13: one JSON line each on /ask/stream and /clarify/stream ----------
class AcceptedLine(Contract):
    type: Literal["accepted"] = "accepted"
    turn_id: str
    conversation_id: str
    asked_at_text: str | None = None       # as in a stored chat; null when no model could be loaded


class InterpretedLine(Contract):
    type: Literal["interpreted"] = "interpreted"
    card: str
    chips: list[str]


class RecordRow(Contract):
    label: str
    value_text: str


class RecordsLine(Contract):
    type: Literal["records"] = "records"
    card: str
    rows: list[RecordRow]


class ChartLine(Contract):
    type: Literal["chart"] = "chart"
    card: str
    visual: VisualSpec


class CheckingLine(Contract):
    type: Literal["checking"] = "checking"
    card: str


class CheckedLine(Contract):
    type: Literal["checked"] = "checked"
    card: str
    passed: bool
    text: str


class DoneLine(Contract):
    type: Literal["done"] = "done"
    response: TurnResponse


class ErrorLine(Contract):
    type: Literal["error"] = "error"
    code: str


# ---------- step 14: conversations ----------
class ConversationItem(Contract):
    conversation_id: str
    title: str
    date_text: str
    question_count: int
    kind_label: str
    saved: bool
    scope_line: str | None = None
    value_text: str | None = None
    spark: list[float] | None = None            # for drawing only


class ConversationList(Contract):
    items: list[ConversationItem] = []
    next_cursor: str | None = None


class ConversationTurn(Contract):
    seq: int
    turn_id: str
    question: str
    asked_at_text: str
    state: Literal["shown", "hidden"]
    response: dict | None = None                # a stored TurnResponse, returned as stored (UI-14)
    verdicts: dict[str, str] = {}               # verdict target id -> verdict


class ConversationTurns(Contract):
    conversation_id: str
    saved: bool
    turns: list[ConversationTurn] = []
    older_before_seq: int | None = None


class Saved(Contract):
    """Body and reply of PUT /conversations/{id}/saved."""
    saved: bool


# ---------- step 15 (used by steps 16 and 17 too) ----------
class ViewCreate(Contract):
    """Either one visual of an own answer (turn_id, card_id, list, index) or a standard view (standard, area)."""
    turn_id: str | None = None
    card_id: str | None = None
    list: Literal["kpi_cards", "charts", "tables"] | None = None
    index: int | None = None
    chart_kind: str | None = None
    standard: str | None = None
    area: str | None = None

    @model_validator(mode="after")
    def _one_form(self):
        visual = (self.turn_id, self.card_id, self.list, self.index)
        standard = (self.standard, self.area)
        if all(v is not None for v in visual) and all(v is None for v in standard):
            return self
        if all(v is not None for v in standard) and all(v is None for v in (*visual, self.chart_kind)):
            return self
        raise ValueError("give turn_id, card_id, list and index, or standard and area")


class ViewCreated(Contract):
    view_id: str
    title: str
    fixed_period: bool


class FilterChoice(Contract):
    dimension: str
    value: str


class SortChoice(Contract):
    column: str
    direction: Literal["asc", "desc"]


class ViewRun(Contract):
    period_days: Literal[7, 30, 90] | None = None
    filters: list[FilterChoice] = []
    sort: SortChoice | None = None


class BlockOther(Contract):
    label: str
    value: Cell
    change: Cell | None = None


class FocusItem(Contract):
    kind: Literal["fall", "rise"]
    title: str
    text: str
    tone: Tone
    question: str


class BlockResult(Contract):
    view_id: str
    title: str
    subtitle: str
    status: Literal["ok", "empty", "unavailable", "no_access", "error"]
    message: str | None = None
    kpi: VisualSpec | None = None
    previous: Cell | None = None
    change: Cell | None = None
    trend: VisualSpec | None = None
    share: Cell | None = None
    others: list[BlockOther] = []
    chart: VisualSpec | None = None
    table: TableSpec | None = None
    items: list[FocusItem] = []
    period_text: str | None = None
    data_as_of_text: str | None = None
    stale_text: str | None = None
    row_count: int | None = None
    truncated: bool = False
    fixed_period: bool = False
    filters_not_used: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []


class ExtraBlock(Contract):
    view_id: str
    title: str
    load: Literal["now", "on_open"]


class ExtrasReply(Contract):
    """GET /turns/{turn_id}/cards/{card_id}/extras (SAV-12)."""
    blocks: list[ExtraBlock] = []


class ValueChoice(Contract):
    value: str
    label: str


class ValuesReply(Contract):
    """GET /values?area=&dimension= (only the ranking and the filter dimension of the page)."""
    label: str
    values: list[ValueChoice] = []
    truncated: bool = False
