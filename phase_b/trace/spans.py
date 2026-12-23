"""B15 trace sink (spec 3.1, SEC-7). Spans are nested turn -> card -> run and written ONCE, when a step ends
(insert-only: phase_b_app has SELECT and INSERT on the trace tables; an UPDATE raises InsufficientPrivilege).

What is stored is the SEC-7 allowlist only: step name, latency, tokens, cost, route, member ids, error code,
status and small counters. A text value must look like an id or a code. Question text, SQL, filter values and rows
never reach the store or the export. `span()` never raises into the turn."""
from __future__ import annotations

import re
import uuid
from typing import Callable

from psycopg.types.json import Jsonb

from phase_b import config
from phase_b.db import connect
from phase_b.trace import export
from phase_b.trace.vocabulary import ALL_CODES, ALL_STATUSES, ALL_ROUTES

ALLOWED_FIELDS = frozenset({
    "latency_ms", "ms", "status", "route", "member_ids", "tokens_in", "tokens_out", "cost_usd", "error_code",
    "error", "model_version", "cards", "statements", "saved", "index", "outcome", "code", "reason",
    "not_covered", "run_count", "llm_calls", "dropped_fields", "dropped_count",
    "candidates", "top_cosine", "mode", "notes", "partial_reason", "edits", "steps", "plans", "notice", "model", "attempt", "usage_unknown", "ignored"})
_TEXT = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")             # an id (turn, sub-question, run, step)
_FIELD_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_MEMBER = re.compile(r"^[a-z][a-z0-9_]{0,62}\.[a-z][a-z0-9_]{0,62}$")      # "<dataset>.<name>"
_MAX_LIST = 50
_NUMERIC = frozenset({"latency_ms", "ms", "tokens_in", "tokens_out", "cost_usd", "cards", "statements", "index",
                      "run_count", "model_version", "llm_calls", "edits", "steps", "plans", "dropped_count", "attempt",
                      "candidates", "top_cosine", "ignored"})
_FLAGS = frozenset({"saved", "not_covered", "usage_unknown"})
_ENUMS = {"status": ALL_STATUSES, "route": ALL_ROUTES}
_CODES = frozenset({"error_code", "error", "reason", "code", "outcome"})        # lower-case codes / class names
_CLASS = re.compile(r"^[A-Z][A-Za-z]{0,63}$")                                  # an exception class name


def _clean_one(k: str, v):
    """One validator per key: a value passes only if it has the shape of that key's vocabulary."""
    if k in _NUMERIC:
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    if k == "model":            # a model that the product knows: with a price, or named in the settings
        return v if isinstance(v, str) and v in config.MODEL_PRICES_USD_PER_MTOK else None
    if k in _FLAGS:
        return v if isinstance(v, bool) else None
    if k in _ENUMS:
        return v if isinstance(v, str) and v in _ENUMS[k] else None
    if k in _CODES:
        return v if isinstance(v, str) and (v in ALL_CODES or (k == "error" and _CLASS.fullmatch(v))) else None
    if k in {"mode", "partial_reason", "notice"}:
        return v if isinstance(v, str) and v in ALL_CODES else None
    if k == "notes":
        return v if isinstance(v, (int, bool)) else None
    if k == "member_ids":
        ok = isinstance(v, (list, tuple)) and len(v) <= _MAX_LIST and all(
            isinstance(x, str) and _MEMBER.match(x) for x in v)
        return list(v) if ok else None
    return None


def clean_fields(fields: dict) -> tuple[dict, list[str]]:
    out: dict = {}
    dropped: list[str] = []
    for k, v in fields.items():
        if v is None:                   # nothing to log, so nothing is lost
            continue
        if k in ALLOWED_FIELDS:
            c = _clean_one(k, v)
            if c is not None:
                out[k] = c
                continue
        dropped.append(k if isinstance(k, str) and _FIELD_NAME.fullmatch(k) else "<invalid_field_name>")
    return out, dropped


def safe_id(v: str | None) -> str | None:
    return v if isinstance(v, str) and _TEXT.match(v) else None


def span_ids(turn_id: str, step: str, sub_question_id: str | None, run_id: str | None) -> tuple[str, str]:
    """(span_id, parent_span_id). The turn is the root (trace_turn.trace_id = turn_id), a card span is
    `<turn>:<sq>`, a run span hangs under its card. All ids must already be validated (`safe_id`)."""
    card = f"{turn_id}:{sub_question_id}" if sub_question_id else None
    if step == "card" and card:
        return card, turn_id
    return uuid.uuid4().hex, (card or turn_id)


class DbTraceSink:
    """Implements flow.steps.TraceSink. `exporter` (optional) receives the masked Langfuse event."""

    def __init__(self, store_connect: Callable, *, exporter: Callable[[dict], None] | None = None):
        self._connect = store_connect
        self._exporter = exporter

    def span(self, *, tenant_id: str, turn_id: str, step: str, sub_question_id: str | None = None,
             run_id: str | None = None, **fields) -> None:
        try:
            turn_id = safe_id(turn_id) or "invalid"
            sub_question_id, run_id = safe_id(sub_question_id), safe_id(run_id)
            kept, dropped = clean_fields(fields)
            payload = {"step": safe_id(step) or "unknown", **kept}
            if dropped:
                payload["dropped_fields"] = dropped
                payload["dropped_count"] = len(dropped)
            span_id, parent = span_ids(turn_id, payload["step"], sub_question_id, run_id)
            payload.update({k: v for k, v in (("sub_question_id", sub_question_id), ("run_id", run_id)) if v})
            conn = self._connect()
            try:
                with connect.tenant_scope(conn, tenant_id):
                    conn.execute("INSERT INTO phase_b.trace_turn (tenant_id, trace_id, payload) VALUES (%s,%s,%s) "
                                 "ON CONFLICT DO NOTHING", (tenant_id, turn_id, Jsonb({})))
                    conn.execute("INSERT INTO phase_b.trace_span (tenant_id, span_id, trace_id, parent_span_id, "
                                 "payload) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                 (tenant_id, span_id, turn_id, parent, Jsonb(payload)))
            finally:
                conn.close()
            if self._exporter is not None:
                self._exporter(export.to_event(tenant_id, turn_id, payload["step"], sub_question_id, run_id,
                                               fields, span_id=span_id, parent_id=parent))
        except Exception:       # noqa: BLE001 - the trace must never fail a turn
            return
