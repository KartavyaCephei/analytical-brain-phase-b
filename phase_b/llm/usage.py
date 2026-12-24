"""Per-LLM-call record and log.

Tracks every LLM call made by the product: step, model, tokens in/out, cost,
wall-clock time, result status and attempt number. Thread-safe: several turns
run at the same time in threads and add and read records concurrently.
No logging, no printing, no file or database access, no prices.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class LlmCall:
    step: str                 # "plan", "narrate", "summary" or "why"
    model: str
    tokens_in: int | None     # None = the provider did not tell us
    tokens_out: int | None
    cost_usd: float | None
    ms: int
    status: str               # "ok" or an error code
    attempt: int              # 1, 2, ...
    card: str | None = None   # sub_question_id of a card call; None for a call of the turn


class UsageLog:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: list[LlmCall] = []

    def add(self, call: LlmCall) -> None:
        with self._lock:
            self._records.append(call)

    def calls(self) -> tuple[LlmCall, ...]:
        with self._lock:
            return tuple(self._records)

    def totals(self) -> tuple[int, int, float]:
        tokens_in = 0
        tokens_out = 0
        cost = 0.0
        with self._lock:
            for call in self._records:
                if call.tokens_in is not None:
                    tokens_in += call.tokens_in
                if call.tokens_out is not None:
                    tokens_out += call.tokens_out
                if call.cost_usd is not None:
                    cost += call.cost_usd
        return tokens_in, tokens_out, cost

    def unknown(self) -> int:
        count = 0
        with self._lock:
            for call in self._records:
                if (
                    call.tokens_in is None
                    or call.tokens_out is None
                    or call.cost_usd is None
                ):
                    count += 1
        return count
