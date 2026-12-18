"""Spec 16 amendment 9: the S1 loader has its own per-statement limit
(`loader_statement_timeout_seconds`), separate from the question-time `per_query_timeout_seconds`.

No network and no warehouse: a fake runner records the timeout of each call. Synthetic fixture."""
from __future__ import annotations

import pytest

from phase_b.config import LIMITS
from phase_b.s1.loader import load
from tests.fixtures import helpers as h
from tests.test_step1b_loader_tsql import FakeRunner, _doc


class TimeoutRecorder(FakeRunner):
    def __init__(self, dialect: str):
        super().__init__(dialect)
        self.timeouts: list[int | None] = []

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        self.timeouts.append(timeout_seconds)
        return super().run(sql, params, budget=budget, timeout_seconds=timeout_seconds)

    def type_categories(self, probes, *, budget=None, timeout_seconds=None):
        self.timeouts.append(timeout_seconds)
        return super().type_categories(probes, budget=budget, timeout_seconds=timeout_seconds)


def test_limits_loader_statement_timeout_is_300_and_question_time_stays_10():
    assert LIMITS.loader_statement_timeout_seconds == 300
    assert LIMITS.per_query_timeout_seconds == 10


def _load_with_policy_timeout(dialect: str, seconds: int) -> list[int | None]:
    doc = _doc()
    h.tenant(doc)["warehouse_policy"]["statement_timeout_seconds"] = seconds
    runner = TimeoutRecorder(dialect)
    load(doc, runner)
    assert runner.timeouts, "the loader sent no statement"
    return runner.timeouts


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_loader_may_use_more_than_the_question_time_limit(dialect):
    assert set(_load_with_policy_timeout(dialect, 300)) == {300}


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_loader_timeout_is_capped_by_the_loader_limit(dialect):
    assert set(_load_with_policy_timeout(dialect, 900)) == {LIMITS.loader_statement_timeout_seconds}


@pytest.mark.parametrize("dialect", ["postgres", "tsql"])
def test_a_smaller_model_timeout_still_wins(dialect):
    assert set(_load_with_policy_timeout(dialect, 3)) == {3}
