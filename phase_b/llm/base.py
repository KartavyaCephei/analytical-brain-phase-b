"""LLM port: result types, error type and the adapter protocol."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel


class LLMError(Exception):
    """code: timeout | invalid_output | tool_budget_exceeded | tool_refused | adapter_error."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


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


class LLM(Protocol):
    llm_adapter: str

    async def run(self, *, system_prompt: str, user_prompt: str, tools: list[Any],
                  output_model: type[BaseModel], budget: Any, model: str,
                  timeout_seconds: int) -> LLMResult: ...
