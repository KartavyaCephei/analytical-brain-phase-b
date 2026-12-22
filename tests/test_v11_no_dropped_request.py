"""v1.1 Task 3 (REQ-1, REQ-2): on both joined paths each of share, rank, having, limit and order_by is applied (the
result equals hand-written SQL) or refused with its own code before any statement. Synthetic fixture F-beta only."""
from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace

import pytest

from phase_b.contracts.ir import Having, IRv1, Rank, Share, TimeRange
from phase_b.contracts.plan import CrossFactCombine, PlannedSubQuestion
from phase_b.engine.crossview import run_crossview
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import disclosures, turn
from tests.step3b_common import ctx, doc, engine_for, new_tenant, ref, user

RUN = asyncio.run
MD, MG = "flows_b.measure_d", "ledger_b.measure_g"
EK_B, EK_C, CHANNEL, ZONE = "flows_b.entity_key", "ledger_b.entity_key", "flows_b.channel_b", "ledger_b.zone_b"
ALL = TimeRange(kind="all_time")
COMBINE = CrossFactCombine(side_indices=[0, 1])


def sides(path: str, **extra) -> list[IRv1]:
    """rows: both sides by the shared key; totals: by two fields that do not align; scalar: no groups."""
    b, c = {"rows": ([EK_B], [EK_C]), "totals": ([CHANNEL], [ZONE]), "scalar": ([], [])}[path]
    return [IRv1(view="view_b", measures=[MD], dimensions=b, time=ALL, **extra),
            IRv1(view="view_c", measures=[MG], dimensions=c, time=ALL)]


PARTS = {
    "share": dict(share=Share(measure=MD, by=EK_B)),
    "having": dict(having=[Having(measure=MD, op="gt", values=[1.0])]),
    "rank": dict(rank=Rank(by=MD, n=3)),
    "limit": dict(limit=3),
    "order_by": dict(order_by=[(MD, "desc")]),
}
DF = "deferred_feature:"
REFUSED = [("rows", "share", DF + "cross_view_share"), ("rows", "having", DF + "having"),
           ("totals", "share", DF + "cross_view_share"), ("totals", "having", DF + "having"),
           ("totals", "rank", DF + "cross_view_totals_rank"), ("totals", "limit", DF + "cross_view_totals_limit"),
           ("totals", "order_by", DF + "cross_view_totals_order_by")]


class NoStatement:
    """An engine that only knows its model: any compile or run is an AttributeError."""
    dialect = "postgres"

    def _manifest(self, c, u):
        return doc("beta")


@pytest.mark.parametrize("path,part,code", REFUSED)
def test_a_part_that_would_be_dropped_refuses_the_card_in_plain_words(path, part, code):
    async def span(*a, **kw):
        pass

    t = SimpleNamespace(deps=SimpleNamespace(engine=NoStatement()), gctx=ctx("t1"), side_labels={}, span=span,
                        ctx=SimpleNamespace(user=user("t1", "role_b2"), manifest=doc("beta")))
    irs = sides(path, **PARTS[part])
    sq = PlannedSubQuestion(sub_question_id="sq_1", question_span="q", route="data", query_plans=irs,
                            purposes=["cross_view_side"] * 2, combine=COMBINE)
    card, runs = RUN(turn._run_plans(t, sq, irs, [SimpleNamespace(today=date(2025, 3, 15))] * 2))
    assert (card.status, card.not_covered_reason, card.not_covered_detail) == ("not_covered", "deferred_feature", code)
    assert card.narrative_notice == disclosures.NOT_SUPPORTED[code]
    assert [(r.status, r.error_code, r.statements) for r in runs] == [("not_covered", code, 0)]


def test_a_part_on_the_second_side_is_refused_too():
    irs = sides("rows")
    irs[1] = irs[1].model_copy(update={"share": Share(measure=MG, by=EK_C)})
    res = RUN(run_crossview(NoStatement(), irs, COMBINE, user("t1", "role_b2"), ctx("t1")))
    assert (res.status, res.error_code) == ("not_covered", DF + "cross_view_share")


def test_a_calculation_over_three_sides_is_refused_not_done_on_two():
    irs = [*sides("rows"), sides("rows")[0]]
    res = RUN(run_crossview(NoStatement(), irs, CrossFactCombine(side_indices=[0, 1, 2], ops=["ratio"]),
                            user("t1", "role_b2"), ctx("t1")))
    assert (res.status, res.error_code) == ("not_covered", DF + "cross_view_ops_many_sides")
    assert disclosures.NOT_SUPPORTED[res.error_code]


# ================================================================ applied: equal to the hand-written SQL
@pytest.fixture(scope="module")
def beta(fixture_beta, pb_db):
    proc = CubeProcess(fixture_beta).start()
    try:
        eng, runner = engine_for(proc, fixture_beta, pb_db)
        tenant = new_tenant()
        eng.register(tenant, 1, doc("beta"))
        try:
            yield eng, tenant
        finally:
            runner.close()
    finally:
        proc.stop()


def _run(beta, irs):
    eng, tenant = beta
    return RUN(run_crossview(eng, irs, COMBINE, user(tenant, "role_b2"), ctx(tenant), card=True))


SIDE_B = "SELECT entity_key, SUM(amount_b) AS v FROM wh_b.flows_b WHERE channel_b IS NOT NULL GROUP BY 1"
KEYS = f"SELECT entity_key FROM ({SIDE_B}) b ORDER BY v DESC"


@pytest.mark.parametrize("part,sql", [("rank", f"{KEYS} LIMIT 3"), ("order_by", KEYS)])
def test_joined_rows_are_ranked_and_ordered(beta, fixture_beta, part, sql):
    res = _run(beta, sides("rows", **PARTS[part]))
    assert res.status == "ok"
    assert [r[0] for r in res.rows if r[1] is not None] == [k for k, in ref(fixture_beta, sql)]


def test_a_limit_on_joined_rows_is_refused_when_it_cuts_and_changes_nothing_when_it_does_not(beta, fixture_beta):
    cut = _run(beta, sides("rows", **PARTS["limit"]))
    assert (cut.status, cut.error_code, cut.rows) == ("not_covered", "cross_fact_truncated_v1_1", [])
    assert disclosures.NOT_SUPPORTED[cut.error_code]
    n = len(ref(fixture_beta, SIDE_B))
    full = _run(beta, sides("rows", limit=n))
    assert full.status == "ok" and sum(r[3] for r in full.rows) == n


def test_a_limit_and_an_order_change_nothing_on_a_side_without_groups(beta, fixture_beta):
    res = _run(beta, sides("scalar", limit=3, order_by=[(MD, "desc")]))
    want = ref(fixture_beta, "SELECT SUM(amount_b) FROM wh_b.flows_b WHERE channel_b IS NOT NULL")[0][0]
    assert res.status == "ok" and res.side_totals[0] == {MD: want}
