"""Trace vocabulary derived from product declarations and coded refusal sites."""
from __future__ import annotations

import ast
from pathlib import Path
from typing import get_args

from phase_b.contracts.plan import NotCoveredReason, Route
from phase_b.flow.b7_validate import Status as ValidationStatus
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun
from phase_b.engine import deferred


def _literal_values(annotation) -> set[str]:
    return {value for value in get_args(annotation) if isinstance(value, str)}


def _declared_codes() -> set[str]:
    root = Path(__file__).resolve().parents[1]
    files = [root / "s1" / "loader.py", root / "s1" / "runner.py",
             root / "s1" / "fabric_runner.py", root / "gateway" / "guard.py",
             root / "gateway" / "gateway.py", root / "gateway" / "turn_counter.py",
             root / "flow" / "b7_validate.py", root / "engine" / "cube" / "engine.py",
             root / "engine" / "deferred.py"]
    codes = set()
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id.isupper() and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    codes.add(node.value.value)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {
                "_refuse", "_guard", "LoaderRefusal", "ReadOnlyViolation", "GatewayRefusal"
            }:
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    codes.add(node.args[0].value)
    return codes


ALL_CODES: frozenset[str] = frozenset(
    _literal_values(NotCoveredReason) | _declared_codes() |
    {value for value in vars(deferred).values() if isinstance(value, str) and value.startswith("deferred_feature:")} |
    {"llm_error", "timeout", "too_long", "number_check", "check_failed_narrative",
     "no_matching_member", "pass", "fail", "skipped", "no_text"}
)
ALL_STATUSES: frozenset[str] = frozenset(
    _literal_values(AnswerCard.model_fields["status"].annotation) |
    _literal_values(QueryRun.model_fields["status"].annotation) |
    _literal_values(ValidationStatus) | {"pass", "fail", "skipped", "no_text"}
)
ALL_ROUTES: frozenset[str] = frozenset(_literal_values(Route))
