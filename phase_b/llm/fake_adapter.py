"""RecordedLLM: replays a recorded script. No network."""
from __future__ import annotations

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
                  timeout_seconds: int) -> LLMResult:
        start = time.monotonic()
        by_name = {t.name: t for t in tools}
        calls: list[ToolCall] = []
        for rec in self.script.get("tool_calls", []):
            name, args = rec["name"], rec.get("args", {})
            budget.take(name)
            spec = by_name.get(name)
            if spec is None:
                raise LLMError("tool_refused", name)
            result: Any = spec.handler(args)
            calls.append(ToolCall(name=name, args=args, ok=True))
            self.seen_tool_outputs.append(quote_tool_output(result))
        try:
            output = output_model.model_validate(self.script["output"])
        except ValidationError as e:
            raise LLMError("invalid_output",
                           str(e).splitlines()[0][:LIMITS.llm_error_detail_max_chars]) from e
        return LLMResult(output=output, tool_calls=calls, input_tokens=None,
                         output_tokens=None, wall_seconds=time.monotonic() - start,
                         llm_adapter=self.llm_adapter,
                         llm_model=self.script.get("llm_model", ""))
