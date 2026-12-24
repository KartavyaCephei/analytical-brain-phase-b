"""Task 2, the engine check (spec 4b.5, ECK-1 to ECK-4) on F-beta: fixed cases whose expected rows come from
hand-written SQL, run by the real engine. No published version and no confirmed number. Synthetic names only."""
from __future__ import annotations

from datetime import timedelta

import pytest

from phase_b.flow import b6_resolve
from tests.fixtures import engine_cases
from tests.test_items2_runner import cube_world, engine_runner, load

NAMES = list(engine_cases.specs())


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", "test-only-audit-hmac-key-placeholder")


@pytest.fixture(scope="module")
def world(pb_db, fixture_beta):
    with cube_world(fixture_beta, pb_db) as w:
        yield w


@pytest.fixture(scope="module")
def pub(world):
    return load(world)


def run_all(world, pub, cases=None, runner=None):
    from phase_b.offline.engine_check import run_cases
    cases = cases or engine_cases.cases(world.dsn)
    return run_cases(cases, runner or engine_runner(world), tenant_id=pub.tenant, model_version=pub.version)


def failed(results) -> set[str]:
    return {r.name for r in results if r.status != "ok"}


class Answers:
    """A runner that gives each case its expected rows, changed by `change`."""

    def __init__(self, cases, change):
        self.rows = {c.plan["sub_question_id"] + str(c.plan["query_plans"]): c.expected_rows for c in cases}
        self.change = change

    def run(self, *, tenant_id, model_version, payload, as_of_date):
        stored = payload["plan"]
        rows = self.rows[stored["sub_question_id"] + str(stored["query_plans"])]
        return {"columns": [], "rows": self.change([list(r) for r in rows])}


def _add(amount):
    def change(rows):
        rows[0][-1] += amount
        return rows
    return change


@pytest.mark.parametrize("change, status", [
    (lambda rows: rows, "ok"), (_add(1e-10), "ok"), (_add(0.01), "wrong"), (lambda rows: [], "wrong")],
    ids=["same", "noise", "one_cent_more", "no_rows"])
def test_eck1_rows_are_compared_with_tolerance_0(world, pub, change, status):
    """ECK-1, CNF-5: only the noise of decimal numbers is allowed; each result has name, status, expected, found."""
    from phase_b.offline.engine_check import run_cases  # noqa: F401 - fails here while the module is missing
    cases = engine_cases.cases(world.dsn)
    results = run_all(world, pub, cases, Answers(cases, change))
    assert [r.name for r in results] == NAMES and {r.status for r in results} == {status}
    first = results[0]
    assert first.expected == cases[0].expected_rows
    assert first.found == Answers(cases, change).run(tenant_id="", model_version=1, payload={"plan": cases[0].plan},
                                                     as_of_date=None)["rows"]


def test_eck1_a_refused_case_is_reported_and_the_others_run(world, pub):
    """ECK-1: one case that the runner refuses does not stop the check."""
    from phase_b.offline.engine_check import run_cases  # noqa: F401
    from phase_b.offline.engine_runner import PlanRunRefused
    cases = engine_cases.cases(world.dsn)
    good = Answers(cases, lambda rows: rows)

    class OneRefused:
        def run(self, **kw):
            if kw["payload"]["plan"] == cases[0].plan:
                raise PlanRunRefused("load_window")
            return good.run(**kw)
    results = run_all(world, pub, cases, OneRefused())
    assert [r.status for r in results] == ["not_run"] + ["ok"] * (len(cases) - 1)


def test_eck2_eck3_the_engine_passes_every_fixed_case(world, pub):
    """ECK-2, ECK-3: totals, filter, breakdown, ratio, stock, comparison and two areas on the real engine. This test
    is the engine check of the normal test suite."""
    results = run_all(world, pub)
    assert [r.name for r in results] == NAMES
    assert failed(results) == set(), [(r.name, r.expected, r.found) for r in results if r.status != "ok"]


def test_eck4_a_period_one_day_too_long_is_found(world, pub, monkeypatch):
    """ECK-4: B6 makes every given period one day longer; the report names the cases."""
    assert failed(run_all(world, pub)) == set()
    real = b6_resolve.apply_defaults

    def too_long(ir, ctx):
        eff, applied = real(ir, ctx)
        if eff.time is not None and eff.time.kind == "absolute":
            longer = eff.time.model_copy(update={"end": eff.time.end + timedelta(days=1)})
            eff = eff.model_copy(update={"time": longer})
        return eff, applied
    monkeypatch.setattr(b6_resolve, "apply_defaults", too_long)
    assert {"total_of_a_closed_period", "total_with_a_filter", "breakdown", "ratio"} <= failed(run_all(world, pub))


def test_eck4_a_lost_filter_is_found(world, pub, monkeypatch):
    """ECK-4: the engine loses the filters of the plan before it compiles; the report names the case."""
    assert failed(run_all(world, pub)) == set()
    real = world.eng.compile

    def lost(ir, *args, **kw):
        return real(ir.model_copy(update={"filters": []}), *args, **kw)
    monkeypatch.setattr(world.eng, "compile", lost)
    assert failed(run_all(world, pub)) == {"total_with_a_filter"}
