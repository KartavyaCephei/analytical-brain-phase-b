"""The structured-output schema sent through the Claude CLI must pass BOTH checks on its way:
  1. the CLI's own start-up check (strict mode: refuses draft 2020-12 `prefixItems`, "unknown keyword"), and
  2. the API's check of the structured-output tool schema (must be valid JSON Schema draft 2020-12, so the draft-07
     tuple form `items: [...]` / `additionalItems` is refused: 400 "tools.1.custom.input_schema ... draft 2020-12").
Live findings, 19 Dec 2026. Fix: the adapter sends only keywords both accept; a tuple becomes one `items` schema
(anyOf of its members) with minItems = maxItems = its length. The answer is still validated in full by pydantic after
the call (member order and types), so nothing that matters becomes looser. No model call and no cost here: the CLI
check runs the bundled CLI with no credentials and a dead API address; it checks the schema before login."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import pathlib
import subprocess
import tempfile

import jsonschema
import pytest
from pydantic import BaseModel

import claude_agent_sdk
from phase_b.contracts.plan import PlanOutput
from phase_b.flow.b12_narrate import NarrateOutput, SummaryOutput
from phase_b.llm import sdk_test_adapter as sdk
from phase_b.llm.base import LLMError
from phase_b.llm.tools import ToolBudget
from phase_b.rca.loop import WhyAnswer

MODELS = [PlanOutput, WhyAnswer, NarrateOutput, SummaryOutput]     # B4, B11, B12 card, turn summary
CLI = pathlib.Path(claude_agent_sdk.__file__).parent / "_bundled" / ("claude.exe" if os.name == "nt" else "claude")


def _sent_schema(model: type[BaseModel]) -> dict:
    opts = sdk.ClaudeAgentSdkTestAdapter().build_options(
        system_prompt="s", tools=[], budget=ToolBudget(1), model="m", output_model=model, cwd=".")
    return opts.output_format["schema"]


def _keywords(node) -> set:
    """Every schema keyword used (names under properties / $defs are names, not keywords)."""
    out: set = set()
    if isinstance(node, dict):
        for k, v in node.items():
            out.add(k)
            if k in ("properties", "$defs"):
                for sub in v.values():
                    out |= _keywords(sub)
            elif k in ("anyOf", "oneOf", "allOf"):
                for sub in v:
                    out |= _keywords(sub)
            elif k in ("items", "additionalProperties") and isinstance(v, dict):
                out |= _keywords(v)
    return out


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__name__)
def test_only_keywords_both_checks_accept_are_sent(model):
    used = _keywords(_sent_schema(model))
    assert used <= sdk.CLI_SCHEMA_KEYWORDS, used - sdk.CLI_SCHEMA_KEYWORDS
    assert not used & {"prefixItems", "additionalItems"}


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__name__)
def test_the_sent_schema_is_valid_draft_2020_12(model):
    """The API's rule (400 'must match JSON Schema draft 2020-12'): `items` must be one schema, never a list."""
    jsonschema.Draft202012Validator.check_schema(_sent_schema(model))


def _cli_check(schema: dict) -> tuple[int, str]:
    with tempfile.TemporaryDirectory() as home:
        keep = {"PATH", "SYSTEMROOT", "TEMP", "TMP", "COMSPEC", "PATHEXT", "WINDIR"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        env.update(HOME=home, USERPROFILE=home, APPDATA=home, LOCALAPPDATA=home, CLAUDE_CONFIG_DIR=home,
                   ANTHROPIC_BASE_URL="http://127.0.0.1:9", ANTHROPIC_API_KEY="", CLAUDE_CODE_OAUTH_TOKEN="")
        p = subprocess.run([str(CLI), "-p", "x", "--json-schema", json.dumps(schema), "--max-turns", "1"],
                           capture_output=True, text=True, env=env, timeout=120, cwd=home)
        return p.returncode, (p.stdout + p.stderr)


@pytest.mark.skipif(not CLI.exists(), reason="bundled Claude CLI not found")
def test_the_cli_check_refuses_a_bad_schema_without_a_model_call():
    """Control: the CLI's own check is real (a prefixItems schema is refused before login)."""
    _, out = _cli_check({"type": "object", "properties": {"t": {"type": "array",
                                                                "prefixItems": [{"type": "string"}]}}})
    assert "not a valid JSON Schema" in out


@pytest.mark.skipif(not CLI.exists(), reason="bundled Claude CLI not found")
@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__name__)
def test_every_output_schema_passes_the_cli_own_check(model):
    """The CLI accepts the schema and only then stops at login (no credentials, dead API address: no model call)."""
    _, out = _cli_check(_sent_schema(model))
    assert "not a valid JSON Schema" not in out
    assert "Not logged in" in out or "login" in out.lower()


def test_unknown_keywords_are_dropped_and_names_are_never_treated_as_keywords():
    s = {"type": "object", "$comment": "x", "unevaluatedProperties": False, "dependentRequired": {"a": ["b"]},
         "properties": {"prefixItems": {"type": "string", "contentEncoding": "base64"},
                        "pair": {"type": "array", "prefixItems": [{"type": "string"}, {"type": "integer"}],
                                 "additionalItems": False}},
         "required": ["prefixItems"]}
    out = sdk._cli_schema(s)
    assert set(out) == {"type", "properties", "required"}
    assert out["properties"]["prefixItems"] == {"type": "string"}                 # a field NAME is kept
    assert out["properties"]["pair"] == {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
                                         "minItems": 2, "maxItems": 2}


def test_the_pydantic_schema_itself_is_not_changed():
    before = copy.deepcopy(PlanOutput.model_json_schema())
    _sent_schema(PlanOutput)
    assert PlanOutput.model_json_schema() == before


def test_the_sent_schema_keeps_the_tuple_length():
    s = _sent_schema(PlanOutput)
    v = jsonschema.Draft202012Validator({**s["$defs"]["IRv1"]["properties"]["order_by"], "$defs": s["$defs"]})
    assert v.is_valid([["m.a", "asc"]])
    assert not v.is_valid([["m.a"]]) and not v.is_valid([["m.a", "asc", "x"]])


class _Result(sdk.ResultMessage):     # minimal stand-in for the SDK result of a fake stream
    def __init__(self, structured):
        self.subtype, self.is_error, self.structured_output = "success", False, structured
        self.usage, self.total_cost_usd, self.result = {}, None, None
        self.duration_ms = self.duration_api_ms = self.num_turns = 0
        self.session_id = "s"


@pytest.mark.parametrize("pair", [["v.m", "up"], [1, "asc"], ["asc", "v.m"]])
def test_pydantic_still_enforces_the_tuple_members_after_the_call(pair):
    """Member types, the enum and the order are enforced by pydantic on the answer (the sent schema cannot)."""
    bad = {"sub_questions": [{"sub_question_id": "sq_1", "question_span": "q", "route": "data",
                              "query_plans": [{"view": "v", "measures": ["v.m"], "order_by": [pair]}],
                              "purposes": ["headline_kpi"]}]}

    async def fake_query(**_):
        yield _Result(bad)

    adapter = sdk.ClaudeAgentSdkTestAdapter(query_fn=fake_query)
    with pytest.raises(LLMError) as exc:
        asyncio.run(adapter.run(system_prompt="s", user_prompt="u", tools=[], output_model=PlanOutput,
                                budget=ToolBudget(1), model="m", timeout_seconds=30))
    assert exc.value.code == "invalid_output"
