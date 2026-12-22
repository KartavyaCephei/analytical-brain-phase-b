"""Build-and-test LLM adapter on the Claude Agent SDK (spec L6, SEC-13).

Security hotspot. The Claude Code CLI that the SDK starts must only see our three read-only
MCP tools. Independent locks (plan Step 4a, section 1; owner decisions D1/D2, 18 Dec):
  1. ``tools=[]``            -> ``--tools=``: every built-in tool is off.
  2. ``disallowed_tools``    -> every built-in tool name is denied again.
  3. ``can_use_tool``        -> the only permission path. It allows exactly the MCP tools of
                                this call plus ``StructuredOutput`` (the CLI's own step that
                                returns the ``output_format`` JSON) and denies everything else.
     ``allowed_tools`` is deliberately empty: an allow rule auto-approves a tool before the
     callback is consulted, so it would shadow lock 3 (D1).
Plus: ``setting_sources=[]`` (no user/project settings, hooks, MCP servers or CLAUDE.md),
``strict_mcp_config=True`` (only our in-process server), ``plugins=[]``, no agents, no
skills, ``--no-session-persistence`` (the CLI writes no session transcript to disk, B1),
``cwd`` = a new empty temporary folder, and an environment scrub: the SDK merges
``options.env`` over the full parent ``os.environ`` and cannot remove keys, so every key
that is not on ``ENV_ALLOWLIST`` is overridden with an empty value.

Tool output reaches the model only as quoted data (``quote_tool_output``). Prompt text and
tool data are never logged at INFO.

Timeout: ``run()`` cancels the call after ``timeout_seconds`` and raises
``LLMError("timeout")``. Cancelling closes the SDK query, and the SDK's transport close
stops the CLI child: it closes stdin, waits up to its exit grace (5 s in SDK 0.2.199), then
terminates and, if needed, kills the process (another 5 s + 5 s at most). So with the real
CLI, ``run()`` can return up to about 10-15 s after ``timeout_seconds``; the child is
stopped before it returns. Callers that keep a wall-clock budget (B11) must allow for this.
A tool handler does not extend this bound: each handler (sync, may block on the database or
the embedder) runs in a worker thread (``asyncio.to_thread``), so the event loop stays free
and the timeout fires on time also while a handler blocks.

Late handlers: a Python thread cannot be stopped. A handler thread that is still running at
the timeout runs to its end in the background: its database statements are bounded by the
tool's own ``statement_timeout`` (B4 tools: ``LIMITS.per_query_timeout_seconds`` per
statement, on a connection of its own that it closes). Its result is dropped: when ``run()``
ends it marks the call state closed, and a handler that returns after that records nothing
(no tool call, no failure) and gives the CLI only an error text. ``run()`` returns a copy
of the tool-call list, so nothing can change a returned result. Tool calls of one run may
run in parallel threads; ``ToolSpec.handler`` must therefore be thread-safe (the B4 tools
open one connection per call). Note: ``asyncio.run`` waits for running worker threads at
loop shutdown; a long-lived server loop does not.

SDK errors: any ``ClaudeSDKError`` (ProcessError, CLINotFoundError, CLIConnectionError, ...)
raised during ``run()`` becomes ``LLMError("adapter_error", <class name>)``. The SDK message
and stderr are dropped (they can hold paths or environment details).

Refusal wins: if the permission callback refused a tool during the call and the call then
ends in an SDK error or a timeout, ``run()`` raises ``tool_refused``. A refused tool
interrupts the CLI, so a following SDK error or timeout is a consequence, not the cause;
the security signal is kept (also when the refusal came after another failure). The tool
budget and a tool-handler error do not interrupt the CLI: a later timeout or SDK error is a
separate event, and ``run()`` raises ``timeout`` / ``adapter_error`` (the caller's B11
wall-clock budget must see it). If the call ends normally, a refusal is raised first, then
the first other recorded failure.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import os
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any

from claude_agent_sdk import (
    AssistantMessage, ClaudeAgentOptions, ClaudeSDKError, PermissionResultAllow, PermissionResultDeny, ResultMessage,
    create_sdk_mcp_server, tool)
from pydantic import BaseModel, ValidationError

from phase_b.config import LIMITS
from phase_b.llm.base import LLMError, LLMResult, ToolCall
from phase_b.llm.tools import ToolBudget, ToolSpec, quote_tool_output

log = logging.getLogger(__name__)

LLM_ADAPTER = "claude_agent_sdk_test"
MCP_SERVER_NAME = "phase_b"
_MCP_PREFIX = f"mcp__{MCP_SERVER_NAME}__"
# The one non-MCP tool the permission callback allows (owner D2): the CLI uses it to return
# the ``output_format`` JSON. Exact name; it has no side effects.
STRUCTURED_OUTPUT_TOOL = "StructuredOutput"

# Built-in Claude Code tool names (current and earlier names). Checked against the bundled
# CLI 2.1.352 string table (.venv/Lib/site-packages/claude_agent_sdk/_bundled/claude.exe)
# and the SDK 0.2.199 sources. Denying a name that the CLI does not know is harmless, so
# the list is deliberately a superset. "StructuredOutput" is NOT here: the CLI uses it to
# return the ``output_format`` JSON; it has no side effects (STRUCTURED_OUTPUT_TOOL).
BUILTIN_TOOLS: tuple[str, ...] = (
    # shell
    "Bash", "BashOutput", "KillShell", "KillBash", "PowerShell", "Monitor", "REPL",
    # files
    "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "LS", "NotebookEdit",
    "NotebookRead", "LSP", "SendUserFile",
    # web
    "WebFetch", "WebSearch",
    # agents, tasks, planning
    "Task", "Agent", "TaskCreate", "TaskGet", "TaskList", "TaskUpdate", "TaskOutput",
    "TaskStop", "TodoWrite", "TodoRead", "ExitPlanMode", "EnterPlanMode", "EnterWorktree",
    "ExitWorktree", "SendMessage", "TeamCreate", "TeamDelete", "Workflow", "Brief",
    "SubagentHandback", "AskUserQuestion",
    # skills, commands, tool discovery, plugins
    "Skill", "SlashCommand", "ToolSearch", "ListSkills", "SearchSkills", "ListPlugins",
    "SearchPlugins",
    # MCP resources (other servers), scheduling, misc
    "ListMcpResourcesTool", "ReadMcpResourceTool", "CronCreate", "CronDelete", "CronList",
    "RemoteTrigger", "ScheduleWakeup", "PushNotification", "Sleep", "Config",
)

# Environment keys the CLI child may inherit. Everything else is blanked.
ENV_ALLOWLIST: frozenset[str] = frozenset({
    # OS basics the CLI needs to start (Windows and POSIX)
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP",
    "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    # Claude / Anthropic auth (names checked in the SDK session_resume.py and the CLI)
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR",
    # Keys the SDK sets or removes itself after the merge; blanking them would override
    # the SDK's own values (subprocess_cli.py connect()).
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_AGENT_SDK_VERSION",
    "CLAUDE_CODE_SDK_READS_SESSION_STATE", "CLAUDE_AGENT_SDK_CLIENT_APP",
    "CLAUDE_AGENT_SDK_DERIVED_CLIENT_APP", "PWD",
})

# Turns: one per allowed lookup call, plus LIMITS.llm_answer_turns (the final answer and
# the StructuredOutput step).
MAX_TURNS = LIMITS.lookup_max + LIMITS.llm_answer_turns

QueryFn = Callable[..., AsyncIterator[Any]]

# What the CLI gets from a tool call that ends after run() ended. Nothing is recorded.
_CALL_ENDED = {"content": [{"type": "text", "text": "Refused: the call has ended."}],
               "is_error": True}


class _CallState:
    """Per-call record of tool calls and of the reasons the call must fail afterwards."""

    def __init__(self) -> None:
        self.tool_calls: list[ToolCall] = []
        self.failure: LLMError | None = None
        # First refused tool, kept apart from ``failure``: a refusal recorded after another
        # failure (e.g. the tool budget) must still win over a later timeout / SDK error.
        self.refused: LLMError | None = None
        # Set when run() ends. A handler thread that returns later must not touch this state.
        self.closed = False

    def fail(self, err: LLMError) -> None:
        if err.code == "tool_refused" and self.refused is None:
            self.refused = err
        if self.failure is None:
            self.failure = err


# Keywords the output schema may carry on its way to the model (live findings, 19 Dec 2026): it must pass BOTH the
# CLI's strict start-up check (refuses keywords it does not know, e.g. `prefixItems`) AND the API's check of the
# structured-output tool schema (JSON Schema draft 2020-12: `items` is one schema, never a list). Everything else is
# dropped; the answer is still validated in full by pydantic after the call.
CLI_SCHEMA_KEYWORDS = frozenset({
    "type", "properties", "required", "additionalProperties", "items", "enum", "const",
    "anyOf", "oneOf", "allOf", "$ref", "$defs", "title", "description", "default", "format",
    "minItems", "maxItems", "uniqueItems", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
    "minLength", "maxLength", "pattern", "minProperties", "maxProperties"})
_NAME_MAPS = ("properties", "$defs")          # their keys are names, not keywords
_SUB_LISTS = ("anyOf", "oneOf", "allOf")


def _cli_schema(node: Any) -> Any:
    """The output schema in the form both checks accept (see CLI_SCHEMA_KEYWORDS). A tuple (`prefixItems`) becomes
    one `items` schema (anyOf of its members) with minItems = maxItems = its length; member order and types are left
    to pydantic, which validates the answer after the call. A new copy; the model's own schema is not changed."""
    if not isinstance(node, dict):
        return node
    out: dict = {}
    for k, v in node.items():
        if k not in CLI_SCHEMA_KEYWORDS:
            continue
        if k in _NAME_MAPS and isinstance(v, dict):
            out[k] = {name: _cli_schema(sub) for name, sub in v.items()}
        elif k in _SUB_LISTS and isinstance(v, list):
            out[k] = [_cli_schema(sub) for sub in v]
        elif k in ("items", "additionalProperties") and isinstance(v, dict):
            out[k] = _cli_schema(v)
        elif k == "items":
            continue                                   # a draft-07 list form is not draft 2020-12
        else:
            out[k] = copy.deepcopy(v)                  # enum / const / default / required ...: values, not schemas
    members = node.get("prefixItems")
    if isinstance(members, list) and members:
        out["items"] = {"anyOf": [_cli_schema(m) for m in members]}
        out.setdefault("minItems", len(members))
        out.setdefault("maxItems", len(members))
    return out


def _all_input_tokens(usage: dict) -> int | None:
    """All input tokens: plain + cache read + cache write (owner decision, 19 Dec 2026). None without usage."""
    base = usage.get("input_tokens")
    if base is None and not usage:
        return None
    return ((base or 0) + (usage.get("cache_read_input_tokens") or 0)
            + (usage.get("cache_creation_input_tokens") or 0))


class ClaudeAgentSdkTestAdapter:
    llm_adapter = LLM_ADAPTER

    def __init__(self, *, cli_path: str | None = None,
                 query_fn: QueryFn | None = None) -> None:
        self.cli_path = cli_path
        self._query_fn = query_fn

    # ---- lock 3: permission callback (the only one; built per call in build_options) ----
    @staticmethod
    def _permitted_names(tool_names: frozenset[str]) -> frozenset[str]:
        """Exact tool names the callback allows: this call's MCP tools + StructuredOutput."""
        return frozenset(_MCP_PREFIX + n for n in tool_names) | {STRUCTURED_OUTPUT_TOOL}

    # ---- environment scrub ----
    @staticmethod
    def child_env(parent: Mapping[str, str] | None = None) -> dict[str, str]:
        """Overrides for the CLI process: every parent key not on the allowlist -> ""."""
        src = os.environ if parent is None else parent
        return {k: "" for k in src if k.upper() not in ENV_ALLOWLIST}

    # ---- options ----
    def build_options(self, *, system_prompt: str, tools: list[ToolSpec], budget: ToolBudget,
                      model: str, output_model: type[BaseModel], cwd: str,
                      state: _CallState | None = None,
                      max_turns: int | None = None) -> ClaudeAgentOptions:
        """max_turns: the caller's turn cap (B11: LIMITS.max_llm_calls); None -> MAX_TURNS (B4). A cap that is not a
        whole number >= 1 is refused: the SDK drops a falsy --max-turns, so 0 would remove the cap."""
        if max_turns is not None and (type(max_turns) is not int or max_turns < 1):
            raise LLMError("adapter_error", "max_turns must be a whole number >= 1")
        state = state if state is not None else _CallState()
        names = [t.name for t in tools]
        if len(set(names)) != len(names) or not all(n and n.isidentifier() for n in names):
            raise LLMError("adapter_error", "tool names must be unique identifiers")
        permitted = self._permitted_names(frozenset(names))
        server = create_sdk_mcp_server(
            name=MCP_SERVER_NAME, tools=[self._mcp_tool(t, budget, state) for t in tools])

        async def permission(tool_name: str, tool_input: dict, context: Any):
            if isinstance(tool_name, str) and tool_name in permitted:
                return PermissionResultAllow()
            log.warning("llm tool refused: adapter=%s", LLM_ADAPTER)
            short_name = str(tool_name)[:LIMITS.llm_log_name_max_chars]
            state.tool_calls.append(ToolCall(name=short_name, args={}, ok=False,
                                             refused_reason="not_allowed"))
            state.fail(LLMError("tool_refused", short_name))
            return PermissionResultDeny(message="tool not available", interrupt=True)

        return ClaudeAgentOptions(
            tools=[],                                               # lock 1
            disallowed_tools=list(BUILTIN_TOOLS),                   # lock 2
            allowed_tools=[],                                       # D1: never shadow lock 3
            can_use_tool=permission,                                # lock 3
            mcp_servers={MCP_SERVER_NAME: server},
            strict_mcp_config=True,
            setting_sources=[],
            plugins=[],
            agents=None,
            skills=None,
            hooks=None,
            system_prompt=system_prompt,
            model=model,
            max_turns=MAX_TURNS if max_turns is None else max_turns,
            output_format={"type": "json_schema", "schema": _cli_schema(output_model.model_json_schema())},
            cwd=cwd,
            cli_path=self.cli_path,
            env=self.child_env(),
            extra_args={"no-session-persistence": None},            # B1: no transcript
        )

    @staticmethod
    def _mcp_tool(spec: ToolSpec, budget: ToolBudget, state: _CallState):
        async def handler(args: dict) -> dict:
            if state.closed:
                return _CALL_ENDED
            try:
                budget.take(spec.name)
            except LLMError as e:
                state.tool_calls.append(ToolCall(name=spec.name, args=args, ok=False,
                                                 refused_reason=e.code))
                state.fail(e)
                return {"content": [{"type": "text",
                                     "text": "Refused: the tool call limit is reached."}],
                        "is_error": True}
            try:
                # Off the event loop: a blocking handler must not stop the run() timeout.
                result = await asyncio.to_thread(spec.handler, args)
            except Exception as e:  # noqa: BLE001 - recorded and re-raised as LLMError after the call
                if state.closed:
                    return _CALL_ENDED
                log.debug("llm tool %s failed: %s", spec.name, type(e).__name__)
                state.tool_calls.append(ToolCall(name=spec.name, args=args, ok=False,
                                                 refused_reason="tool_error"))
                state.fail(LLMError("adapter_error",
                                    f"tool {spec.name} failed: {type(e).__name__}"))
                return {"content": [{"type": "text", "text": "Tool error."}], "is_error": True}
            if state.closed:            # the run ended while the thread ran: drop the result
                log.debug("llm tool %s returned after the call ended", spec.name)
                return _CALL_ENDED
            state.tool_calls.append(ToolCall(name=spec.name, args=args, ok=True))
            return {"content": [{"type": "text", "text": quote_tool_output(result)}]}

        return tool(spec.name, spec.description, spec.input_schema)(handler)

    # ---- one call ----
    async def run(self, *, system_prompt: str, user_prompt: str, tools: list[ToolSpec],
                  output_model: type[BaseModel], budget: ToolBudget, model: str,
                  timeout_seconds: float, max_turns: int | None = None) -> LLMResult:
        start = time.monotonic()
        state = _CallState()
        with tempfile.TemporaryDirectory(prefix="phase_b_cli_") as cwd:
            options = self.build_options(system_prompt=system_prompt, tools=tools,
                                         budget=budget, model=model,
                                         output_model=output_model, cwd=cwd, state=state,
                                         max_turns=max_turns)
            query_fn = self._query_fn or _sdk_query
            try:
                result = await asyncio.wait_for(
                    self._consume(query_fn, user_prompt, options, budget), timeout=timeout_seconds)
            except (TimeoutError, asyncio.TimeoutError) as e:
                log.warning("llm call timeout: adapter=%s model=%s after %.1fs",
                            LLM_ADAPTER, model, time.monotonic() - start)
                # A refused tool interrupts the CLI: it is the root cause and a security
                # signal, so it wins. Other recorded failures (tool budget, tool error) do
                # not interrupt the CLI; the timeout is a separate event and is reported.
                if state.refused is not None:
                    raise state.refused from None
                raise LLMError("timeout", f"after {timeout_seconds}s") from e
            except ClaudeSDKError as e:
                # Class name only: the SDK message and stderr can hold paths or env info.
                # "from None" keeps that text out of tracebacks too.
                name = type(e).__name__
                log.warning("llm call sdk error: adapter=%s model=%s error=%s",
                            LLM_ADAPTER, model, name)
                # The CLI can fail after the callback refused a tool (interrupt=True): the
                # refusal wins, so the tool_refused signal is never lost. Other recorded
                # failures do not interrupt the CLI; the SDK error is reported.
                if state.refused is not None:
                    raise state.refused from None
                raise LLMError("adapter_error", name) from None
            finally:
                state.closed = True     # late handler threads record nothing from here on
        wall = time.monotonic() - start
        tool_calls = list(state.tool_calls)

        answer = None
        if result is not None:                  # what the call used, also for a call that fails below
            usage = result.usage or {}
            answer = LLMResult(output=None, tool_calls=tool_calls,
                               input_tokens=_all_input_tokens(usage),
                               output_tokens=usage.get("output_tokens"), wall_seconds=wall,
                               llm_adapter=LLM_ADAPTER, llm_model=model,
                               reported_cost_usd=result.total_cost_usd,
                               cache_read_input_tokens=usage.get("cache_read_input_tokens"))
        failed = state.refused or state.failure
        if failed is not None:
            failed.result = answer
            raise failed
        if result is None:
            raise LLMError("adapter_error", "no result message")
        if result.is_error:
            raise LLMError("adapter_error", f"result {result.subtype}", answer)

        if result.structured_output is None:
            raise LLMError("invalid_output", "no structured output", answer)
        try:
            answer.output = output_model.model_validate(result.structured_output)
        except ValidationError as e:
            raise LLMError("invalid_output", str(e).splitlines()[0][:LIMITS.llm_error_detail_max_chars],
                           answer) from e

        log.info("llm call: adapter=%s model=%s tool_calls=%d wall=%.2fs",
                 LLM_ADAPTER, model, len(state.tool_calls), wall)
        return answer

    @staticmethod
    async def _consume(query_fn: QueryFn, user_prompt: str,
                       options: ClaudeAgentOptions, budget: ToolBudget) -> ResultMessage | None:
        """Read the stream to the end. On cancellation (timeout) the generator is closed,
        which in the SDK terminates the CLI child process (Query.close, shielded).
        The usage of each model turn goes to the budget as it arrives (B11 checks its token limit
        after each tool step). The SDK gives one AssistantMessage per content block; the blocks of
        one API response share message_id and usage, so the usage is keyed by message_id."""
        agen = query_fn(prompt=user_prompt, options=options)
        result: ResultMessage | None = None
        n = 0
        try:
            async for msg in agen:
                if isinstance(msg, AssistantMessage):
                    n += 1
                    budget.add_usage(msg.message_id or f"turn_{n}", msg.usage)
                elif isinstance(msg, ResultMessage):
                    result = msg
        finally:
            aclose = getattr(agen, "aclose", None)
            if aclose is not None:
                await aclose()
        return result



def _sdk_query(*, prompt: str, options: ClaudeAgentOptions) -> AsyncIterator[Any]:
    from claude_agent_sdk import query
    return query(prompt=prompt, options=options)
