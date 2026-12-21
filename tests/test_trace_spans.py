"""Item 8: trace span field validation.

b12/b13 spans lose fields in the store: llm_calls is not in the allowlist,
"llm_error:<code>" and exception class names do not match the error_code format.
After the fix: error_code is a lower-case code (e.g. "llm_error"), the specific
code goes in a separate allowed field (reason), and exception class names go in
the `error` field. Do not loosen the allowlist rules.

turn.py (manager's file) still sends invalid values and needs the change
documented below.
"""
from phase_b.trace.spans import DbTraceSink, ALLOWED_FIELDS, clean_fields


class ListSink(DbTraceSink):
    def __init__(self):
        self.events = []

    def span(self, *, tenant_id, turn_id, step, sub_question_id=None, run_id=None, **fields):
        self.events.append((tenant_id, turn_id, step, sub_question_id, run_id, fields))


def test_llm_calls_is_in_the_allowlist():
    """llm_calls must be a valid span field (numeric)."""
    assert "llm_calls" in ALLOWED_FIELDS


def test_llm_calls_is_kept_in_the_store():
    sink = ListSink()
    sink.span(tenant_id="t", turn_id="t1", step="b12", sub_question_id="sq_1",
              status="ok", llm_calls=3)
    fields = sink.events[0][5]
    assert fields["llm_calls"] == 3


def test_error_code_accepts_lower_case_codes_only():
    """error_code must be a stable lower-case code. 'llm_error' passes; 'llm_error:timeout'
    and exception class names do not match the code format."""
    assert clean_fields({"error_code": "llm_error"}) == {"error_code": "llm_error"}
    assert clean_fields({"error_code": "llm_error:timeout"}) == {}
    assert clean_fields({"error_code": "RuntimeError"}) == {}


def test_error_accepts_exception_class_names():
    """The `error` field keeps the exception class name (e.g. 'RuntimeError'); error_code
    keeps the stable code (e.g. 'llm_error'). Class names are valid in `error` but not in
    `error_code`."""
    assert clean_fields({"error": "RuntimeError"}) == {"error": "RuntimeError"}
    assert clean_fields({"error_code": "RuntimeError"}) == {}
    assert clean_fields({"error": "llm_error"}) == {"error": "llm_error"}


def test_reason_holds_the_specific_code():
    """reason is an allowed code field: it can hold the specific error sub-code."""
    assert clean_fields({"reason": "timeout"}) == {"reason": "timeout"}
    assert clean_fields({"reason": "too_long"}) == {"reason": "too_long"}


def test_non_enum_status_is_dropped():
    """turn.py currently sends status='no_text'/'skipped'/'pass'/'fail'; these are not in the
    status enum and are dropped. turn.py must use enum statuses (manager's file)."""
    assert clean_fields({"status": "no_text"}) == {}
    assert clean_fields({"status": "skipped"}) == {}
    assert clean_fields({"status": "pass"}) == {}
    assert clean_fields({"status": "fail"}) == {}


def test_valid_statuses_are_kept():
    for st in ("ok", "partial", "empty", "error", "policy_denied"):
        assert clean_fields({"status": st}) == {"status": st}
