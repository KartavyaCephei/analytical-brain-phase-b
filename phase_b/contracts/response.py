"""B14 response (spec 8.6)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal


from phase_b.contracts.base import Contract
from phase_b.contracts.plan import ClarifyOption, NotCoveredReason, Route
from phase_b.contracts.run import TableSpec, VisualSpec
from phase_b.contracts.s1_ext import LocaleConfig


class HowMade(Contract):
    definitions: dict[str, str]
    filters_applied: list[str]
    date_ranges: list[str]
    compare_mode: str | None
    null_handling: list[str]
    share_scope: str | None
    rank_mode: str | None
    grain_rollup: str | None
    missing_key_policy: str | None
    gap_fill: list[str] = []
    rls_applied: bool
    data_as_of: dict[str, datetime | None]
    freshness_gap: str | None
    stale: bool
    model_version: int
    engine: str
    sql: list[str] = []


class CardProblem(Contract):
    """A known problem of the data behind a card (HON-20)."""
    severity: Literal["critical", "warning", "info"]
    text: str


class AnswerCard(Contract):
    sub_question_id: str
    question_span: str
    route: Route
    status: Literal["ok", "partial", "empty", "clarify", "policy_denied", "schema_drift",
                    "not_covered", "error"]
    narrative: str | None
    narrative_notice: str | None
    kpi_cards: list[VisualSpec] = []
    charts: list[VisualSpec] = []
    tables: list[TableSpec] = []
    overflow_tables: list[TableSpec] = []
    how_made: HowMade | None
    side_status: dict[int, str] = {}
    clarify_state_id: str | None = None
    clarify_question: str | None = None
    clarify_options: list[ClarifyOption] = []
    not_covered_reason: NotCoveredReason | None = None
    not_covered_detail: str | None = None
    offered_alternative: str | None = None
    follow_ups: list[str] = []
    verdict_target_id: str
    partial: bool = False
    data_problems: list[CardProblem] = []          # separate from narrative_notice


class TurnMetrics(Contract):
    llm_calls: int
    tool_calls: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    warehouse_statements: int
    cache_hits: int
    latency_ms: int
    per_step_ms: dict[str, int]


class TurnResponse(Contract):
    turn_id: str
    trace_id: str
    turn_summary: str | None
    answers: list[AnswerCard]
    overflow_clauses: list[str] = []
    metrics: TurnMetrics
    locale: LocaleConfig | None = None      # tenant display config (no row values); the UI formats `data` with it
