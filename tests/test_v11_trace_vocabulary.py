"""Trace values stay useful while private text remains absent."""
import ast
import json
import re
from pathlib import Path
from typing import get_args

from phase_b.contracts.plan import NotCoveredReason
from phase_b.trace import spans
from phase_b.trace.vocabulary import ALL_CODES, ALL_STATUSES


def test_product_reasons_and_statuses_are_retained():
    assert set(get_args(NotCoveredReason)) <= ALL_CODES
    assert "deferred_feature:having" in ALL_CODES
    assert any(code.endswith("_v1_1") for code in ALL_CODES)
    assert {"pass", "fail", "skipped", "no_text"} <= ALL_STATUSES
    for code in ALL_CODES:
        kept, dropped = spans.clean_fields({"error_code": code})
        assert kept == {"error_code": code}
        assert dropped == []
    for status in ("pass", "fail", "skipped", "no_text"):
        assert spans.clean_fields({"status": status}) == ({"status": status}, [])


def test_drops_report_names_without_values():
    private = {
        "question_text": "How many private rows?",
        "sql": "SELECT secret FROM data",
        "error_code": "contact@example.invalid",
        "reason": "There were 123 private rows.",
        "invalid.name": "private",
    }
    kept, dropped = spans.clean_fields(private)
    assert kept == {}
    assert {"question_text", "sql", "error_code", "reason"} <= set(dropped)
    assert "invalid.name" not in dropped
    assert "dropped_fields" in spans.ALLOWED_FIELDS
    assert all(value not in json.dumps({"kept": kept, "dropped": dropped}) for value in private.values())


def test_an_empty_field_is_not_a_drop():
    assert spans.clean_fields({"status": "ok", "error_code": None}) == ({"status": "ok"}, [])


def test_valid_turn_fields_do_not_report_drops():
    kept, dropped = spans.clean_fields({"status": "ok", "route": "data", "error_code": "deferred_feature:having",
                                         "ms": 12, "cards": 1, "statements": 1, "saved": True})
    assert dropped == []
    assert kept["error_code"] == "deferred_feature:having"


def _calls():
    root = Path(__file__).resolve().parents[1] / "phase_b"
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = (node.func.id if isinstance(node.func, ast.Name)
                        else node.func.attr if isinstance(node.func, ast.Attribute) else "")
                yield path, node, name


def test_product_code_sites_are_in_vocabulary():
    raises = re.compile(r"Refus|Violation|^_error$|^_refuse$|^_fail$|^_not_covered$")   # a new refusal class counts too
    not_codes = {"time_zone", "side_status", "always_ask"}                # details that stand next to a code
    missing = []
    for path, node, name in _calls():
        candidates = []
        if raises.search(name):
            candidates.extend(node.args[:4])
        candidates.extend(k.value for k in node.keywords if k.arg in
                          {"error_code", "code", "reason", "outcome"})
        for candidate in candidates:
            if not isinstance(candidate, ast.Constant) or not isinstance(candidate.value, str):
                continue
            code = candidate.value
            if not re.fullmatch(r"[a-z][a-z0-9:]*_[a-z0-9_:]+", code) or code in not_codes:
                continue  # explanatory text, not a fixed code
            if code not in ALL_CODES:
                missing.append(f"{path.name}:{node.lineno} {code}")
    assert not missing, missing


def test_span_keywords_are_allowlisted():
    from phase_b.trace.spans import ALLOWED_FIELDS
    envelope = {"tenant_id", "turn_id", "step", "sub_question_id", "run_id"}
    missing = []
    for path, node, name in _calls():
        if name != "span":
            continue
        for keyword in node.keywords:
            if keyword.arg and keyword.arg not in ALLOWED_FIELDS | envelope:
                missing.append(f"{path.name}:{node.lineno} {keyword.arg}")
    assert not missing, missing


