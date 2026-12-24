"""One record for every LLM call (v1.1 LOG-1, LOG-5), also for a retry and a failed call. The result is not changed."""
from __future__ import annotations

import asyncio
import itertools
import time
from contextvars import ContextVar
from typing import Any

from phase_b.llm.base import LLMError, LLMResult
from phase_b.llm.cost import UnknownModelPrice, cost_usd
from phase_b.llm.usage import LlmCall, UsageLog

TURN_LOG: ContextVar[UsageLog | None] = ContextVar("phase_b_turn_llm_log", default=None)      # turn.py sets it


def recorded(llm: Any, step: str, card: str | None = None) -> Any:
    """The LLM that writes its calls to the log of this turn; the LLM itself outside a turn."""
    log = TURN_LOG.get()
    return llm if log is None else RecordingLLM(llm, step, log, card)


def _cost(model: str, res: LLMResult) -> float | None:
    """The provider's cost, else the price table. None: not known (a missing price never fails the answer)."""
    if res.reported_cost_usd is not None:
        return res.reported_cost_usd
    if res.input_tokens is None or res.output_tokens is None:
        return None
    try:
        return cost_usd(model, res.input_tokens, res.output_tokens)
    except UnknownModelPrice:
        return None


class RecordingLLM:
    def __init__(self, llm: Any, step: str, log: UsageLog, card: str | None = None) -> None:
        self._llm, self._step, self._log, self._card = llm, step, log, card
        self._attempts = itertools.count(1)         # taken before the await: parallel calls get different numbers

    @property
    def llm_adapter(self) -> str:
        return getattr(self._llm, "llm_adapter", "")

    async def run(self, **kw) -> LLMResult:
        attempt, started = next(self._attempts), time.monotonic()
        res, status = None, "ok"
        try:
            res = await self._llm.run(**kw)
            return res
        except LLMError as e:
            res, status = getattr(e, "result", None), e.code
            raise
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception:
            status = "adapter_error"
            raise
        finally:
            model = kw.get("model") or getattr(res, "llm_model", "") or ""
            self._log.add(LlmCall(
                step=self._step, model=model, tokens_in=getattr(res, "input_tokens", None),
                tokens_out=getattr(res, "output_tokens", None), cost_usd=None if res is None else _cost(model, res),
                ms=int((time.monotonic() - started) * 1000), status=status, attempt=attempt, card=self._card))
