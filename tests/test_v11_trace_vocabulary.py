"""Trace values stay useful while private text remains absent."""
import json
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


def test_valid_turn_fields_do_not_report_drops():
    kept, dropped = spans.clean_fields({"status": "ok", "route": "data", "error_code": "deferred_feature:having",
                                         "ms": 12, "cards": 1, "statements": 1, "saved": True})
    assert dropped == []
    assert kept["error_code"] == "deferred_feature:having"


