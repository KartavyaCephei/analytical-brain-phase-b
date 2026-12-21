"""v1.0 lane "engine and semantic model" (owner, 21 Dec 2026): review blockers that gave silent wrong numbers.
Unit tests on both synthetic fixtures (F-alpha, F-beta): no warehouse, no Cube process (a fake process; a refusal must
happen before any Cube request). The database tests of the same items are in tests/test_v1_engine_db.py.
Synthetic names only (spec 0.1)."""
from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from phase_b.contracts.ir import Compare, IRv1, TimeRange
from phase_b.contracts.user import UserContext
from phase_b.engine import deferred
from phase_b.engine.cube.engine import CubeEngine
from phase_b.gateway.gateway import GatewayContext
from phase_b.contracts.s1_ext import WarehousePolicy
from tests.fixtures import helpers as h

FIXTURES = Path(__file__).parent / "fixtures"
RUN = asyncio.run

# per fixture: one view, its measures, a dimension and the time dimension (all from the fixture model)
W = {
    "alpha": SimpleNamespace(view="view_a", measure="events_a.measure_a", measure_2="events_a.measure_b",
                             dim="events_a.region_code", time="events_a.date_a", role="role_all"),
    "beta": SimpleNamespace(view="view_b", measure="flows_b.measure_d", measure_2="flows_b.measure_e",
                            dim="flows_b.channel_b", time="flows_b.date_b", role="role_b2"),
}


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def doc(name: str) -> dict:
    return h.clone(h.read_doc(FIXTURES / name / "model.yaml"))


class FakeProcess:
    """Stands in for the Cube process: registering is a no-op; any Cube request fails the test."""
    engine = "postgres"
    base_url = "http://cube.invalid"

    def register_model(self, *a, **k):
        pass

    def token(self, *a, **k):
        raise AssertionError("a refused query must never reach Cube")


def engine_for(name: str):
    eng = CubeEngine(FakeProcess(), lambda: (_ for _ in ()).throw(AssertionError("no gateway call expected")))
    eng.register("tenant_unit", 1, doc(name))
    return eng


def run(name: str, ir: IRv1):
    eng = engine_for(name)
    user = UserContext(tenant_id="tenant_unit", user_id="u1", roles=[W[name].role], attributes={})
    ctx = GatewayContext(tenant_id="tenant_unit", user_id="u1", turn_id="t1", model_version=1, policy_hash="p",
                         data_freshness=None, warehouse_policy=WarehousePolicy())
    res = RUN(eng.run(ir, user, ctx, today=date(2026, 3, 15)))
    assert eng.client.requests == []
    return res


def ir(name: str, **kw) -> IRv1:
    w = W[name]
    base = dict(view=w.view, measures=[w.measure], time=TimeRange(kind="absolute", start=date(2026, 1, 1),
                                                                  end=date(2026, 2, 1)))
    return IRv1(**{**base, **kw})


# ================================================================ B1: a compare inside one view (single plan)
@pytest.mark.parametrize("kind", ["previous_period", "same_period_last_year", "segments", "arbitrary_periods"])
def test_b1_a_single_view_compare_is_refused_loudly_not_dropped(name, kind):
    extra = {}
    if kind == "arbitrary_periods":
        extra = dict(period_a=TimeRange(kind="absolute", start=date(2025, 1, 1), end=date(2025, 2, 1)),
                     period_b=TimeRange(kind="absolute", start=date(2026, 1, 1), end=date(2026, 2, 1)))
    res = run(name, ir(name, compare=Compare(kind=kind, ops=["diff"], **extra)))
    assert (res.status, res.error_code) == ("not_covered", "deferred_feature:single_view_compare")
    assert res.rows == []


def test_b1_the_code_is_a_stable_not_covered_reason_on_the_card():
    from phase_b.flow.turn import _not_covered_fields
    assert _not_covered_fields("deferred_feature:single_view_compare", None) == {
        "not_covered_reason": "deferred_feature", "not_covered_detail": "deferred_feature:single_view_compare"}


def test_b1_cross_view_sides_keep_their_compare(name):
    """A compare split into two plans with a combine is built (cross-view 7A.4); its sides carry the compare and
    must not be refused by the cross-view dispatch."""
    side = ir(name, compare=Compare(kind="segments", ops=["diff"]))
    assert deferred.deferred_code(side, doc(name)) is None


def test_b1_a_plain_single_view_query_is_not_refused(name):
    assert deferred.single_view_code(ir(name), doc(name)) is None
