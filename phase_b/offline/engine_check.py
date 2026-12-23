"""The engine check (spec 4b.5): fixed made-up cases through a plan runner, compared with the expected rows with
tolerance 0. It needs no published version and no confirmed number."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from phase_b.offline.confirmed import as_decimal, run_plan, within
from phase_b.offline.replay import PlanRunner


@dataclass(frozen=True)
class EngineCase:
    name: str
    plan: dict                  # a stored PlannedSubQuestion
    as_of: date
    expected_rows: list[list]


@dataclass(frozen=True)
class CaseResult:
    name: str
    status: str                 # ok | wrong | not_run
    code: str | None
    expected: list[list]
    found: list[list] | None


def run_cases(cases: list[EngineCase], runner: PlanRunner, *, tenant_id: str, model_version: int) -> list[CaseResult]:
    results = []
    for case in cases:
        rows, code = run_plan(runner, tenant_id=tenant_id, model_version=model_version,
                              payload={"plan": case.plan}, as_of_date=case.as_of)
        status = "not_run" if code is not None else "ok" if _same_rows(case.expected_rows, rows) else "wrong"
        results.append(CaseResult(case.name, status, code, case.expected_rows, rows))
    return results


def _same_rows(expected: list[list], found: list[list]) -> bool:
    """Rows in the order of the runner. Numbers as in CNF-5; text, dates and empty values exactly."""
    return len(expected) == len(found) and all(
        len(e) == len(f) and all(map(_same_cell, e, f)) for e, f in zip(expected, found))


def _same_cell(expected, found) -> bool:
    number = as_decimal(expected)
    if number is not None:
        return within(number, as_decimal(found), 0)
    if isinstance(expected, date):
        expected = expected.isoformat()             # the runner gives a date as ISO text
    return type(expected) is type(found) and expected == found
