"""Tests for phase_b.trace.step_report.

Run only this:
uv run --no-sync pytest --noconftest tests/test_v11_step_report.py -q --tb=short -p no:cacheprovider
"""
from __future__ import annotations

from decimal import Decimal
from types import MappingProxyType

from phase_b.trace.step_report import StepTotals, compare_markdown, totals_by_step


def test_two_steps_three_questions() -> None:
    records = [
        {"trace_id": "t1", "name": "llm_plan", "ms": 100.0, "tokens_in": 10, "tokens_out": 5, "cost_usd": 0.001, "statements": 2},
        {"trace_id": "t1", "name": "llm_narrate", "ms": 200.0, "tokens_in": 20, "tokens_out": 10, "cost_usd": 0.002, "statements": 1},
        {"trace_id": "t2", "name": "llm_plan", "ms": 300.0, "tokens_in": 30, "tokens_out": 15, "cost_usd": 0.003, "statements": 3},
        {"trace_id": "t2", "name": "llm_narrate", "ms": 400.0, "tokens_in": 40, "tokens_out": 20, "cost_usd": 0.004, "statements": 2},
        {"trace_id": "t3", "name": "llm_plan", "ms": 500.0, "tokens_in": 50, "tokens_out": 25, "cost_usd": 0.005, "statements": 4},
        {"trace_id": "t3", "name": "llm_narrate", "ms": 600.0, "tokens_in": 60, "tokens_out": 30, "cost_usd": 0.006, "statements": 3},
    ]
    result = totals_by_step(records)
    assert len(result) == 2

    assert result[0].name == "llm_plan"
    assert result[0].records == 3
    assert result[0].questions == 3
    assert result[0].failed == 0
    assert result[0].ms == Decimal("900.0")
    assert result[0].tokens_in == 90
    assert result[0].tokens_out == 45
    assert result[0].cost_usd == Decimal("0.009")
    assert result[0].statements == 9
    assert result[0].unknown == {"ms": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0, "statements": 0}

    assert result[1].name == "llm_narrate"
    assert result[1].records == 3
    assert result[1].questions == 3
    assert result[1].failed == 0
    assert result[1].ms == Decimal("1200.0")
    assert result[1].tokens_in == 120
    assert result[1].tokens_out == 60
    assert result[1].cost_usd == Decimal("0.012")
    assert result[1].statements == 6
    assert result[1].unknown == {"ms": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0, "statements": 0}


def test_all_none_gives_none() -> None:
    records = [
        {"trace_id": "t1", "name": "llm_plan"},
        {"trace_id": "t2", "name": "llm_plan"},
    ]
    result = totals_by_step(records)
    assert len(result) == 1
    assert result[0].records == 2
    assert result[0].questions == 2
    assert result[0].failed == 0
    assert result[0].ms is None
    assert result[0].tokens_in is None
    assert result[0].tokens_out is None
    assert result[0].cost_usd is None
    assert result[0].statements is None
    assert result[0].unknown == {"ms": 2, "tokens_in": 2, "tokens_out": 2, "cost_usd": 2, "statements": 2}


def test_one_none_one_number() -> None:
    records = [
        {"trace_id": "t1", "name": "llm_plan", "ms": 100.0},
        {"trace_id": "t2", "name": "llm_plan"},
    ]
    result = totals_by_step(records)
    assert len(result) == 1
    assert result[0].ms == Decimal("100.0")
    assert result[0].tokens_in is None
    assert result[0].tokens_out is None
    assert result[0].cost_usd is None
    assert result[0].statements is None
    assert result[0].unknown == {"ms": 1, "tokens_in": 2, "tokens_out": 2, "cost_usd": 2, "statements": 2}


def test_zero_stays_zero() -> None:
    records = [
        {"trace_id": "t1", "name": "llm_plan", "ms": 0.0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "statements": 0},
    ]
    result = totals_by_step(records)
    assert result[0].ms == Decimal("0.0")
    assert result[0].tokens_in == 0
    assert result[0].tokens_out == 0
    assert result[0].cost_usd == Decimal("0.0")
    assert result[0].statements == 0
    assert result[0].unknown == {"ms": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0, "statements": 0}


def test_cost_decimal_precision() -> None:
    records = [
        {"trace_id": "t1", "name": "llm_plan", "cost_usd": 0.1},
        {"trace_id": "t2", "name": "llm_plan", "cost_usd": 0.2},
    ]
    result = totals_by_step(records)
    assert result[0].cost_usd == Decimal("0.3")


def test_failed_record() -> None:
    records = [
        {"trace_id": "t1", "name": "llm_plan", "status": "ok", "ms": 100.0},
        {"trace_id": "t2", "name": "llm_plan", "status": "error", "ms": 200.0},
        {"trace_id": "t3", "name": "llm_plan", "status": None, "ms": 300.0},
    ]
    result = totals_by_step(records)
    assert result[0].failed == 1


def test_generator_input() -> None:
    def gen():
        yield {"trace_id": "t1", "name": "llm_plan", "ms": 100.0}
        yield {"trace_id": "t2", "name": "llm_plan", "ms": 200.0}

    result = totals_by_step(gen())
    assert len(result) == 1
    assert result[0].records == 2
    assert result[0].ms == Decimal("300.0")


def test_compare_markdown_full() -> None:
    old_records = [
        {"trace_id": "t1", "name": "llm_plan", "ms": 100.0, "tokens_in": 10, "tokens_out": 5, "cost_usd": 0.001, "statements": 2},
        {"trace_id": "t2", "name": "llm_narrate", "ms": 200.0, "tokens_in": 20, "tokens_out": 10, "cost_usd": 0.002, "statements": 1},
    ]
    new_records = [
        {"trace_id": "t3", "name": "llm_plan", "ms": 150.0, "tokens_in": 15, "tokens_out": 7, "cost_usd": 0.0015, "statements": 3},
        {"trace_id": "t4", "name": "llm_narrate", "ms": 250.0, "tokens_in": 25, "tokens_out": 12, "cost_usd": 0.0025, "statements": 2},
        {"trace_id": "t5", "name": "llm_summarize", "ms": 300.0, "tokens_in": 30, "tokens_out": 15, "cost_usd": 0.003, "statements": 4},
    ]

    old = totals_by_step(old_records)
    new = totals_by_step(new_records)
    result = compare_markdown(old, new)

    expected = """| step | value | old per question | new per question | change |
|---|---|---|---|---|
| llm_plan | ms | 100.0 | 150.0 | +50.0% |
| llm_plan | tokens_in | 10.0 | 15.0 | +50.0% |
| llm_plan | tokens_out | 5.0 | 7.0 | +40.0% |
| llm_plan | cost_usd | 0.0010 | 0.0015 | +50.0% |
| llm_plan | statements | 2.0 | 3.0 | +50.0% |
| llm_narrate | ms | 200.0 | 250.0 | +25.0% |
| llm_narrate | tokens_in | 20.0 | 25.0 | +25.0% |
| llm_narrate | tokens_out | 10.0 | 12.0 | +20.0% |
| llm_narrate | cost_usd | 0.0020 | 0.0025 | +25.0% |
| llm_narrate | statements | 1.0 | 2.0 | +100.0% |
| llm_summarize | ms | unknown | 300.0 | - |
| llm_summarize | tokens_in | unknown | 30.0 | - |
| llm_summarize | tokens_out | unknown | 15.0 | - |
| llm_summarize | cost_usd | unknown | 0.0030 | - |
| llm_summarize | statements | unknown | 4.0 | - |
"""
    assert result == expected


def test_compare_markdown_old_zero() -> None:
    old_records = [
        {"trace_id": "t1", "name": "llm_plan", "ms": 0.0},
    ]
    new_records = [
        {"trace_id": "t2", "name": "llm_plan", "ms": 100.0},
    ]
    old = totals_by_step(old_records)
    new = totals_by_step(new_records)
    result = compare_markdown(old, new)
    expected = """| step | value | old per question | new per question | change |
|---|---|---|---|---|
| llm_plan | ms | 0.0 | 100.0 | - |
"""
    assert result == expected


def test_compare_markdown_step_on_one_side_only() -> None:
    old_records = [
        {"trace_id": "t1", "name": "llm_plan", "ms": 100.0},
    ]
    new_records = [
        {"trace_id": "t2", "name": "llm_narrate", "ms": 200.0},
    ]
    old = totals_by_step(old_records)
    new = totals_by_step(new_records)
    result = compare_markdown(old, new)
    expected = """| step | value | old per question | new per question | change |
|---|---|---|---|---|
| llm_plan | ms | 100.0 | unknown | - |
| llm_narrate | ms | unknown | 200.0 | - |
"""
    assert result == expected


def test_compare_markdown_pipe_in_name() -> None:
    old_records = [
        {"trace_id": "t1", "name": "step|name", "ms": 100.0},
    ]
    new_records = [
        {"trace_id": "t2", "name": "step|name", "ms": 200.0},
    ]
    old = totals_by_step(old_records)
    new = totals_by_step(new_records)
    result = compare_markdown(old, new)
    expected = """| step | value | old per question | new per question | change |
|---|---|---|---|---|
| step\\|name | ms | 100.0 | 200.0 | +100.0% |
"""
    assert result == expected


def test_empty_input() -> None:
    result = totals_by_step([])
    assert result == []

    old = totals_by_step([])
    new = totals_by_step([])
    result_str = compare_markdown(old, new)
    expected = """| step | value | old per question | new per question | change |
|---|---|---|---|---|
"""
    assert result_str == expected


def test_a_retry_is_a_second_record_of_the_same_question():
    rows = [{"trace_id": t, "name": "llm_plan", "tokens_in": 100} for t in ("q1", "q1", "q2")]
    step, = totals_by_step(rows)
    assert (step.records, step.questions, step.tokens_in) == (3, 2, 300)
    assert "| llm_plan | tokens_in | 150.0 | 150.0 | +0.0% |" in compare_markdown([step], [step])
