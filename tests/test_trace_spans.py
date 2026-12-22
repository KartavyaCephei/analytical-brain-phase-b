"""Items 4 and 8: trace span field validation.

Item 4 (turn.py proposal — manager's file, not edited here): failures are never mapped
to status "ok"; status "error" is used for failures, and pass/fail/skipped/no_text go
in the "outcome" field (an allowed code field). Statuses stay in the status enum
(ok, partial, empty, error, ...).

Item 8: b12/b13 spans lose fields in the store: "llm_error:<code>" and exception
class names do not match the error_code format. After the fix: error_code is a lower-case
code (e.g. "llm_error"), the specific code goes in a separate allowed field (reason),
and exception class names go in the `error` field. Do not loosen the allowlist rules.
"""
from phase_b.trace.spans import DbTraceSink, ALLOWED_FIELDS
from phase_b.trace.spans import clean_fields as _clean_fields


def clean_fields(fields: dict) -> dict:
    return _clean_fields(fields)[0]                 # what is kept; the names of dropped fields: test_v11_trace_vocabulary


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


def test_step_results_are_kept_and_an_unknown_status_is_dropped():
    """LOG-3 (v1.1): a step result that the product emits is never lost from the log."""
    for st in ("no_text", "skipped", "pass", "fail"):
        assert clean_fields({"status": st}) == {"status": st}
    assert clean_fields({"status": "Mumbai"}) == {}


def test_valid_statuses_are_kept():
    for st in ("ok", "partial", "empty", "error", "policy_denied"):
        assert clean_fields({"status": st}) == {"status": st}


# ---------- item 4: turn.py span proposal ----------
def test_outcome_holds_pass_fail_skipped_no_text():
    """Item 4: pass/fail/skipped/no_text go in the 'outcome' field (an allowed code field),
    never in status."""
    for outcome in ("pass", "fail", "skipped", "no_text"):
        assert clean_fields({"outcome": outcome}) == {"outcome": outcome}


def test_b12_failure_uses_status_error_not_ok():
    """Item 4: a b12 narration failure is status 'error' (never 'ok'); the reason goes
    in 'outcome' and error_code/reason carry the detail."""
    assert clean_fields({"status": "error", "outcome": "fail", "error_code": "llm_error",
                         "reason": "check_failed_narrative"}) == {
        "status": "error", "outcome": "fail", "error_code": "llm_error",
        "reason": "check_failed_narrative"}


def test_b12_ok_uses_status_ok_with_llm_calls():
    """Item 4: a successful b12 narration is status 'ok' with llm_calls counted."""
    assert clean_fields({"status": "ok", "llm_calls": 2}) == {"status": "ok", "llm_calls": 2}


def test_b13_check_outcome_pass_fail_skipped_no_text():
    """Item 4: b13 check results are status 'ok' (the check ran) with the outcome in
    'outcome'; only an exception is status 'error'."""
    assert clean_fields({"status": "ok", "outcome": "pass"}) == {"status": "ok", "outcome": "pass"}
    assert clean_fields({"status": "ok", "outcome": "fail"}) == {"status": "ok", "outcome": "fail"}
    assert clean_fields({"status": "ok", "outcome": "skipped"}) == {"status": "ok", "outcome": "skipped"}
    assert clean_fields({"status": "ok", "outcome": "no_text"}) == {"status": "ok", "outcome": "no_text"}


def test_b13_exception_is_status_error():
    """Item 4: a b13 exception is status 'error'; error_code is a lower-case code and
    the class name goes in 'error' (item 8)."""
    assert clean_fields({"status": "error", "error_code": "number_check",
                         "error": "RuntimeError"}) == {
        "status": "error", "error_code": "number_check", "error": "RuntimeError"}
