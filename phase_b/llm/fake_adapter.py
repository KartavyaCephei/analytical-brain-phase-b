"""RecordedLLM: replays a recorded script. No network."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from phase_b.config import LIMITS
from phase_b.llm.base import LLMError, LLMResult, ToolCall
from phase_b.llm.tools import ToolBudget, ToolSpec, quote_tool_output


class RecordedLLM:
    llm_adapter = "recorded_fake"

    def __init__(self, script: dict | Path) -> None:
        if isinstance(script, dict):
            self.script = script
        else:
            self.script = json.loads(Path(script).read_text(encoding="utf-8"))
        self.seen_tool_outputs: list[str] = []

    async def run(self, *, system_prompt: str, user_prompt: str, tools: list[ToolSpec],
                  output_model: type[BaseModel], budget: ToolBudget, model: str,
                  timeout_seconds: int, max_turns: int | None = None) -> LLMResult:
        start = time.monotonic()
        by_name = {t.name: t for t in tools}
        calls: list[ToolCall] = []
        for i, rec in enumerate(self.script.get("tool_calls", [])):
            name, args = rec["name"], rec.get("args", {})
            budget.add_usage(f"step_{i}", rec.get("usage"))     # the model turn that asked for this tool
            try:
                budget.take(name)
            except LLMError as e:
                e.result = self._result(output=None, calls=calls, start=start)
                raise
            spec = by_name.get(name)
            if spec is None:
                raise LLMError("tool_refused", name)
            result: Any = await asyncio.to_thread(spec.handler, args)     # as the SDK adapter
            calls.append(ToolCall(name=name, args=args, ok=True))
            self.seen_tool_outputs.append(quote_tool_output(result))
        result = self._result(output=None, calls=calls, start=start)
        try:
            result.output = output_model.model_validate(self.script["output"])
        except ValidationError as e:
            raise LLMError("invalid_output", str(e).splitlines()[0][:LIMITS.llm_error_detail_max_chars],
                           result) from e
        return result

    def _result(self, *, output, calls: list[ToolCall], start: float) -> LLMResult:
        return LLMResult(output=output, tool_calls=calls, input_tokens=self.script.get("input_tokens"),
                         output_tokens=self.script.get("output_tokens"), wall_seconds=time.monotonic() - start,
                         llm_adapter=self.llm_adapter, llm_model=self.script.get("llm_model", ""),
                         llm_calls=self.script.get("llm_calls"), reported_cost_usd=self.script.get("cost_usd"))
