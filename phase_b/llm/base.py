"""LLM port: result types, error type and the adapter protocol."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel


class LLMError(Exception):
    """code: timeout | invalid_output | tool_budget_exceeded | tool_refused | adapter_error."""

    def __init__(self, code: str, detail: str = "", result: LLMResult | None = None) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.result = result        # what a failed call used, when the adapter knows it (output is None)


@dataclass
class ToolCall:
    name: str
    args: dict
    ok: bool
    refused_reason: str | None = None


@dataclass
class LLMResult:
    output: BaseModel
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None
    wall_seconds: float = 0.0
    llm_adapter: str = ""
    llm_model: str = ""
    llm_calls: int | None = None        # LLM calls the adapter made for this run (None: not reported)
    reported_cost_usd: float | None = None   # cost the provider reported (SDK total_cost_usd)
    cache_read_input_tokens: int | None = None   # the cache-read part of input_tokens (B11 token limit excludes it)

    @property
    def cost_usd(self) -> float:
        """The provider-reported cost when set (includes cache tokens); else computed from the
        fallback price table (config.MODEL_PRICES_USD_PER_MTOK); 0.0 only when no tokens."""
        if self.reported_cost_usd is not None:
            return self.reported_cost_usd
        from phase_b.llm.cost import cost_usd
        return cost_usd(self.llm_model, self.input_tokens or 0, self.output_tokens or 0)


class LLM(Protocol):
    llm_adapter: str

    async def run(self, *, system_prompt: str, user_prompt: str, tools: list[Any],
                  output_model: type[BaseModel], budget: Any, model: str,
                  timeout_seconds: int, max_turns: int | None = None) -> LLMResult: ...
