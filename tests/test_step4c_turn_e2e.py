"""Step 4c: the first thin end-to-end flow (brief docs/briefs/step-4c-graph.md, tests that must fail first).
B0 -> B1 -> B2 -> B3 -> B4 (RecordedLLM, a PlanOutput script) -> per card B5/B6/B7 -> engine (3b/3c) -> gateway
-> fan-in. Real Cube processes on F-alpha and F-beta (module scoped), the throw-away store database, reference SQL
on the fixture warehouse. Synthetic names only.

How a test sees data: a TurnResponse holds cards, not rows. The steps behind the 4c interfaces are spies
(SpyShape sees every (run, rows, columns); SpyNarrate sees every (card, runs)), so rows and derived values are
compared with hand-written SQL on the fixture database.

Conventions the tests assume of turn.py (each is listed in the report):
- B7 is reached as `b7_validate.validate` (module attribute) or as the name `validate` in phase_b.flow.turn, and is
  called with the keyword `clarify_base` (the paused IR, or None when the state has none).
- The engine is reached as `deps.engine.run(...)` (a patched `run` on the instance is seen by the card pipeline).
- One cross-view card makes exactly one shape call (the stitched rows) and its QueryRun carries `derived_metrics`.
- Errors of a card are kept in the TraceSink (the text of the error or its class name is in the span fields).
- gateway_context(ctx, turn_id) takes the server turn_id and ctx.user.policy_hash from B1 (not tested here)."""
from __future__ import annotations

import asyncio
import dataclasses
import re
import secrets
import threading
import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import psycopg
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter, Having, IRv1, TimeRange
from phase_b.contracts.plan import (ClarifyOption, CrossFactCombine, DistinctValuesRequest,
                                    PlannedSubQuestion, PlanOutput)
from phase_b.contracts.response import AnswerCard, TurnResponse
from phase_b.db import connect
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.cube import live_lookup
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import b1_load, b6_resolve, b7_validate, turn
from phase_b.flow.b0_auth import AuthRefused, mint_test_token
from phase_b.flow.b5_clarify import ClarifyAnswer
from phase_b.gateway.gateway import Gateway
from phase_b.flow.steps import (FakeAnswer, FakeCardVisuals, FakeNarrate, FakeNumberCheck, FakeShape, ListTraceSink,
                                MemorySessionStore, Narration)
from phase_b.index import s2
from phase_b.index.s2 import StubLiveLookup
from phase_b.llm.fake_adapter import RecordedLLM
from phase_b.s1.errors import ReadOnlyViolation
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.fake_embed import fake_embed
from tests.fixtures.meta import META
from tests.fixtures.world4b_validate import W
from tests.step3b_common import admin_dsn_of, engine_for, ref
from tests.test_step3c_crossview import (EK_B, EK_C, MD, MG, SHARED, close, combine, full_ref, ir_b,
                                         ir_c)

RUN = asyncio.run
AUD, ISS = "aud_placeholder", "iss_placeholder"
TEST_HMAC_KEY = "test-only-audit-hmac-key-placeholder"
QUESTION = "What is the total of measure_a by dim_x?"
ALL = TimeRange(kind="all_time")
ROLE_BLK_MEASURE = "role_blk4c"         # all_rows, column block on the fact measure only
NOW = datetime(2025, 3, 15, 12, 0, tzinfo=timezone.utc)
NY_NOW = datetime(2025, 3, 1, 3, 0, tzinfo=timezone.utc)      # 2025-02-28 22:00 in America/New_York
HEX32 = re.compile(r"^[0-9a-f]{32}$")
FAKE_TURN_ID = "deadbeef" * 4

# reference SQL parts per fixture: (table, measure column, second measure column, text dimension column, where)
REF = {
    "alpha": SimpleNamespace(table="wh_a.events_a", amt="amount_a", qty="qty_a", dim="region_code", where=""),
    "beta": SimpleNamespace(table="wh_b.flows_b", amt="amount_b", qty="units_b", dim="channel_b",
                            where="WHERE channel_b IS NOT NULL"),
}


# ================================================================ fixtures
@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", TEST_HMAC_KEY)
    monkeypatch.setenv("PHASE_B_JWT_AUDIENCE", AUD)
    monkeypatch.setenv("PHASE_B_JWT_ISSUER", ISS)


@pytest.fixture(scope="module")
def keys():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption()).decode()
    pub = k.public_key().public_bytes(serialization.Encoding.PEM,
                                      serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return SimpleNamespace(priv=priv, pub=pub)


def _make_world(name: str, dsn: str, pb_db: str):
    fx = SimpleNamespace(name=name, dsn=dsn, model=FIXTURES / name / "model.yaml", meta=META[name])
    doc = w4.doc_of(fx)
    w4.m_role_none(doc, fx)
    h.tenant(doc)["roles"].append({"name": ROLE_BLK_MEASURE, "access_scope": "all_rows",
                                   "column_blocks": [w4.measure_id(fx)]})
    pub = w4.publish_doc(fx, pb_db, doc, index=True)
    proc = CubeProcess(dsn, statement_log=True).start()
    eng, runner = engine_for(proc, dsn, pb_db)
    eng.register(pub.tenant, pub.version, pub.manifest)
    return SimpleNamespace(name=name, fx=fx, dsn=dsn, pub=pub, tenant=pub.tenant, proc=proc, eng=eng,
                           runner=runner, w=W[name], ref=REF[name], role=w4.ALL_ROWS_ROLE[name])


@pytest.fixture(scope="module")
def worlds(pb_db, fixture_alpha, fixture_beta):
    made = {}
    try:
        made["alpha"] = _make_world("alpha", fixture_alpha, pb_db)
        made["beta"] = _make_world("beta", fixture_beta, pb_db)
        yield made
    finally:
        for w in made.values():
            w.runner.close()
            w.proc.stop()


@pytest.fixture(params=["alpha", "beta"])
def world(request, worlds):
    return worlds[request.param]


@pytest.fixture
def beta_world(worlds):
    return worlds["beta"]


# ================================================================ spies and the harness
class SpyShape:
    def __init__(self):
        self.calls: list[tuple] = []
        self.gctxs: list = []
        self._fake = FakeShape()

    async def shape(self, ctx, gctx, run, rows, columns, resolved=None):
        self.calls.append((run, [tuple(r) for r in rows], list(columns)))
        self.gctxs.append(gctx)
        return await self._fake.shape(ctx, gctx, run, rows, columns, resolved)

    def of(self, sq_id: str) -> list[tuple]:
        return [c for c in self.calls if c[0].sub_question_id == sq_id]


class SpyNarrate:
    def __init__(self, usage: Narration | None = None):
        self.calls: list[tuple] = []
        self.usage = usage

    async def narrate(self, ctx, card, runs, shaped, question=""):
        self.calls.append((card.sub_question_id, list(runs)))
        return self.usage or Narration(text=None)

    def runs_of(self, sq_id: str) -> list:
        return [r for sid, runs in self.calls if sid == sq_id for r in runs]


class FakeDistinct:
    def __init__(self, values):
        self.values, self.calls = list(values), []

    def fetch(self, *, user, view, dimension, filters, predicates, limit):
        self.calls.append(SimpleNamespace(user=user, view=view, dimension=dimension, filters=filters,
                                          predicates=predicates, limit=limit))
        return self.values[:limit]


def sq(i, route="data", plans=(), purposes=None, **kw) -> PlannedSubQuestion:
    plans = list(plans)
    if purposes is None:
        purposes = ["headline_kpi"] * len(plans)
    return PlannedSubQuestion(sub_question_id=f"sq_{i}", question_span=kw.pop("span", f"span_{i}"), route=route,
                              query_plans=plans, purposes=purposes, **kw)


def script(*sqs: PlannedSubQuestion, overflow=()) -> dict:
    out = PlanOutput(sub_questions=list(sqs), overflow_clauses=list(overflow))
    return {"llm_model": "recorded-model-4c", "tool_calls": [], "output": out.model_dump(mode="json")}


class Harness:
    def __init__(self, world, monkeypatch, pb_db, keys):
        self.world, self.mp, self.pb_db, self.keys = world, monkeypatch, pb_db, keys
        self.shape, self.narrate = SpyShape(), SpyNarrate()
        self.session, self.trace = MemorySessionStore(), ListTraceSink()
        self.distinct = FakeDistinct([])
        self.llm = None
        self.gw_calls: list[SimpleNamespace] = []
        self.live_for = None                   # None: a StubLiveLookup per turn
        real = Gateway.run

        async def spy(gw, sql, params, c, **kw):
            # class level: the engine makes one Gateway per event loop, so an instance spy would see nothing
            self.gw_calls.append(SimpleNamespace(sql=sql, params=params, ctx=c, gateway=gw))
            return await real(gw, sql, params, c, **kw)

        monkeypatch.setattr(Gateway, "run", spy)

    # ---- ids and references
    @property
    def w(self):
        return self.world.w

    @property
    def r(self):
        return self.world.ref

    def base_filters(self) -> list[Filter]:
        return [Filter(member="flows_b.channel_b", op="is_not_null")] if self.world.name == "beta" else []

    def ir(self, measure=None, dims=(), **kw) -> IRv1:
        return IRv1(**{"view": self.w.view, "measures": [measure or self.w.measure], "dimensions": list(dims),
                       "time": ALL, "filters": self.base_filters(), **kw})

    def total(self, col: str) -> float:
        return float(ref(self.world.dsn, f"SELECT SUM({col}) FROM {self.r.table} {self.r.where}")[0][0])

    def by_dim(self, col: str) -> list[tuple]:
        return ref(self.world.dsn, f"SELECT {self.r.dim}, SUM({col}) FROM {self.r.table} {self.r.where} GROUP BY 1")

    def text_dim(self) -> str:
        return w4.text_dim_id(self.world.fx)

    # ---- running
    def token(self, role=None, uid="user_1", tz=None) -> str:
        return mint_test_token(private_key=self.keys.priv, tenant_id=self.world.tenant, user_id=uid,
                               roles=[role or self.world.role], audience=AUD, issuer=ISS, tz=tz)

    def deps(self, plan_script: dict | None = None, now=NOW, llm_cls=None, engine=None) -> turn.TurnDeps:
        if plan_script is not None:
            self.llm = (llm_cls or RecordedLLM)(plan_script)
        return turn.TurnDeps(
            public_key=self.keys.pub, store_connect=lambda: connect.connect_app(self.pb_db),
            engine=engine or self.world.eng, llm=self.llm, embed_fn=fake_embed,
            live_for=self.live_for or (lambda ctx, gctx: StubLiveLookup()),
            distinct_for=lambda ctx, gctx: self.distinct, shape=self.shape, card_visuals=FakeCardVisuals(),
            narrate=self.narrate, number_check=FakeNumberCheck(),
            answer=FakeAnswer(), session=self.session, trace=self.trace, now=lambda: now)

    def run(self, *sqs: PlannedSubQuestion, role=None, uid="user_1", tz=None, now=NOW, question=QUESTION,
            session_id=None, overflow=(), tool_calls=(), llm_cls=None, engine=None) -> TurnResponse:
        plan = script(*sqs, overflow=overflow)
        plan["tool_calls"] = list(tool_calls)
        d = self.deps(plan, now=now, llm_cls=llm_cls, engine=engine)
        return RUN(turn.run_turn(self.token(role, uid, tz), question, session_id, deps=d))

    def resume(self, state_id: str, answer: ClarifyAnswer, *, uid="user_1", **kw) -> TurnResponse:
        return RUN(turn.resume_turn(self.token(uid=uid), state_id, answer, deps=self.deps(), **kw))


    # ---- reading results
    def rows_of(self, sq_id: str) -> list[tuple]:
        calls = self.shape.of(sq_id)
        assert len(calls) == 1, f"{sq_id}: expected one shape call, got {len(calls)}"
        return calls[0][1]

    def table_of(self, sq_id: str, *members: str) -> list[tuple]:
        """The rows of a single-view card, columns picked and ordered by IR member id."""
        (_, rows, cols), = self.shape.of(sq_id)
        at = [cols.index(m) for m in members]
        return [tuple(r[i] for i in at) for r in rows]


@pytest.fixture
def hx(world, monkeypatch, pb_db, keys):
    return Harness(world, monkeypatch, pb_db, keys)


@pytest.fixture
def bx(beta_world, monkeypatch, pb_db, keys):
    return Harness(beta_world, monkeypatch, pb_db, keys)


def cards(resp: TurnResponse) -> dict:
    return {c.sub_question_id: c for c in resp.answers}


# ================================================================ 1. scalar
def test_scalar_question_returns_one_ok_card_with_the_reference_total(hx):
    """Brief: end to end scalar on F-alpha and F-beta. One data card, status ok, the total = hand-written SUM."""
    resp = hx.run(sq(1, plans=[hx.ir()]))
    assert isinstance(resp, TurnResponse)
    assert [c.sub_question_id for c in resp.answers] == ["sq_1"]
    c = resp.answers[0]
    assert (c.route, c.status) == ("data", "ok")
    close(hx.rows_of("sq_1"), [(hx.total(hx.r.amt),)])
    assert len(hx.narrate.runs_of("sq_1")) == 1 and hx.narrate.runs_of("sq_1")[0].status == "ok"


def test_turn_metrics_count_one_llm_call_and_the_warehouse_statements_of_the_turn(hx):
    """Brief: statement count of the turn. An absolute time range with a random start (unique to each run) keeps the
    cache out and still returns data: 1 LLM call, 1 statement, equal to the statements that reached the gateway
    (counted from the shared counter).
    Test-data fix (owner-approved category "test data wrong"): the old unique filter was on amount_a / amount_b,
    which is a fact column and not a member of the Cube view (translate raises SchemaDrift), so the card was
    schema_drift. The filter is now a time range, which is a view member on both fixtures."""
    start = date(1990, 1, 1) + timedelta(days=secrets.randbelow(3000))
    uniq = TimeRange(kind="absolute", start=start, end=date(2100, 1, 1))
    resp = hx.run(sq(1, plans=[hx.ir(time=uniq)]))
    assert resp.answers[0].status == "ok"
    assert resp.metrics.llm_calls == 1
    assert len(hx.gw_calls) == 1 and resp.metrics.warehouse_statements == 1


# ================================================================ 2. breakdown
def test_breakdown_question_returns_one_row_per_group_equal_to_the_reference(hx):
    """Brief: a breakdown by the text dimension: rows (dimension, measure) = hand-written GROUP BY."""
    resp = hx.run(sq(1, plans=[hx.ir(dims=[hx.text_dim()])], purposes=["breakdown"]))
    assert cards(resp)["sq_1"].status == "ok"
    close(hx.table_of("sq_1", hx.text_dim(), hx.w.measure), hx.by_dim(hx.r.amt))


# ================================================================ 3. cross-view Form C
def test_cross_view_form_c_rows_equal_the_aggregate_first_reference(bx):
    """Brief: a cross-view compare (Form C) on F-beta: view_b measure_d vs view_c measure_g by entity_key, each side
    aggregated on its own, stitched with presence flags. One card ok; the rows = the NULL-flag reference."""
    plan = sq(1, plans=[ir_b(dims=[EK_B]), ir_c(dims=[EK_C])], purposes=["cross_view_side"] * 2,
              combine=CrossFactCombine(side_indices=[0, 1], shared_dimensions=SHARED))
    resp = bx.run(plan)
    assert cards(resp)["sq_1"].status == "ok"
    ref_rows = full_ref(bx.world.dsn, [("SELECT entity_key, SUM(amount_b) FROM wh_b.flows_b "
                                        "WHERE channel_b IS NOT NULL GROUP BY 1", 1),
                                       ("SELECT entity_key, SUM(value_c) FROM wh_b.ledger_b GROUP BY 1", 1)], 1)
    close(bx.rows_of("sq_1"), ref_rows)


def test_cross_view_scalar_derived_values_equal_the_reference(bx):
    """Brief: a cross-view compare, scalar case: diff, pct_diff, ratio on the QueryRun = reference."""
    ta = bx.total("amount_b")
    tb = float(ref(bx.world.dsn, "SELECT SUM(value_c) FROM wh_b.ledger_b")[0][0])
    plan = sq(1, plans=[ir_b(), ir_c()], purposes=["cross_view_side"] * 2,
              combine=CrossFactCombine(side_indices=[0, 1], ops=["diff", "pct_diff", "ratio"]))
    resp = bx.run(plan)
    assert cards(resp)["sq_1"].status == "ok"
    derived = {}
    for run in bx.narrate.runs_of("sq_1"):
        derived.update(run.derived_metrics)
    from phase_b.flow.b10_shape import derived_key       # one key helper (owner, 19 Dec 2026)
    m = ir_b().measures[0]
    assert derived[derived_key("diff", m)] == pytest.approx(ta - tb)
    assert derived[derived_key("pct_diff", m)] == pytest.approx((ta - tb) / tb)
    assert derived[derived_key("ratio", m)] == pytest.approx(ta / tb)


# ================================================================ 4. policy_denied next to ok
def test_policy_denied_card_next_to_an_ok_card(hx):
    """Brief: a refused card (policy_denied) next to an ok card. The role blocks the fact measure: card 1 is
    policy_denied and runs nothing; card 2 (the other measure) is ok with the reference total."""
    denied = sq(1, plans=[hx.ir()])
    fine = sq(2, plans=[hx.ir(hx.w.measure_2)])
    resp = hx.run(denied, fine, role=ROLE_BLK_MEASURE)
    by = cards(resp)
    assert [c.sub_question_id for c in resp.answers] == ["sq_1", "sq_2"]
    assert by["sq_1"].status == "policy_denied" and by["sq_1"].narrative is None
    assert by["sq_2"].status == "ok"
    assert hx.shape.of("sq_1") == []                                  # nothing ran for the denied card
    close(hx.rows_of("sq_2"), [(hx.total(hx.r.qty),)])


def test_zero_grant_user_gets_one_policy_denied_card(hx):
    """Design: B1 LoadRefused (zero grants) -> a TurnResponse with one policy_denied card, narrative None.
    Test-data fix (owner-approved category "test data wrong"): on F-beta the ROLE_NONE user is allowed ungoverned
    data (spec 16 amendment 10), so "ok" is the correct answer there. F-alpha keeps the zero-grant refusal. On
    F-beta this test asserts the amendment-10 behaviour (an ok card, a statement ran)."""
    resp = hx.run(sq(1, plans=[hx.ir()]), role=w4.ROLE_NONE)
    assert len(resp.answers) == 1
    if hx.world.name == "beta":
        assert resp.answers[0].status == "ok" and len(hx.gw_calls) == 1
        return
    assert resp.answers[0].status == "policy_denied"
    assert resp.answers[0].narrative is None and hx.gw_calls == []


def test_a_bad_token_raises_auth_refused_and_returns_no_response(hx):
    """Design: a B0 refusal raises AuthRefused as today (no TurnResponse)."""
    d = hx.deps(script(sq(1, plans=[hx.ir()])))
    with pytest.raises(AuthRefused):
        RUN(turn.run_turn("not-a-token", QUESTION, None, deps=d))
    assert hx.gw_calls == []


# ================================================================ 5. not_covered
def test_having_card_is_not_covered_deferred_feature(hx):
    """Brief: a not_covered card (having): never ignored. reason deferred_feature, detail with the code,
    no statement runs."""
    plan = sq(1, plans=[hx.ir(having=[Having(measure="diff", op="gt", values=[0])])])
    resp = hx.run(plan)
    c = cards(resp)["sq_1"]
    assert c.status == "not_covered"
    assert c.not_covered_reason == "deferred_feature" and c.not_covered_detail == "deferred_feature:having_derived"
    assert hx.gw_calls == []


def test_fiscal_quarters_are_answered_on_the_fiscal_tenant(bx):
    """F-beta's fiscal year starts in April: a trend by quarter is answered (v1.1 FLT-7)."""
    resp = bx.run(sq(1, plans=[bx.ir(time_grain="quarter")], purposes=["trend"]))
    c = cards(resp)["sq_1"]
    assert c.status == "ok" and len(bx.gw_calls) >= 1


def test_a_planned_not_covered_route_passes_through(hx):
    """Design: route not_covered -> card not_covered with the planned reason."""
    resp = hx.run(sq(1, route="not_covered", not_covered_reason="forecast_not_supported"))
    c = cards(resp)["sq_1"]
    assert c.status == "not_covered" and c.not_covered_reason == "forecast_not_supported"


# ================================================================ 6. turn_id is made on the server
def test_turn_id_is_never_taken_from_llm_output(hx):
    """Brief: turn_id never from LLM output. The plan carries a turn_id-like value in its text fields; the response
    turn_id is a fresh server hex, differs across runs, and the gateway context carries the same server turn_id."""
    plan = sq(1, plans=[hx.ir()], span=f"turn_id={FAKE_TURN_ID}")
    r1, r2 = hx.run(plan), hx.run(plan)
    for r in (r1, r2):
        assert HEX32.match(r.turn_id) and r.turn_id != FAKE_TURN_ID
        assert HEX32.match(r.trace_id) and r.trace_id != FAKE_TURN_ID
    assert r1.turn_id != r2.turn_id and r1.trace_id != r2.trace_id
    assert {c.ctx.turn_id for c in hx.gw_calls} <= {r1.turn_id, r2.turn_id}
    assert FAKE_TURN_ID not in {c.ctx.turn_id for c in hx.gw_calls}
    assert all(c.ctx.policy_hash and len(c.ctx.policy_hash) == 64 for c in hx.gw_calls)


# ================================================================ 7. one failing card never fails the turn
def test_a_card_whose_engine_raises_is_an_error_card_and_the_sibling_is_ok(hx):
    """Brief: one failing card never fails the turn. The engine raises for card 2: card 2 status error (kept in the
    TraceSink), card 1 ok with its reference total, the turn still returns a TurnResponse."""
    real = hx.world.eng.run

    async def flaky(ir, user, ctx, **kw):
        if ir.measures == [hx.w.measure_2]:
            raise RuntimeError("boom_engine")
        return await real(ir, user, ctx, **kw)

    hx.mp.setattr(hx.world.eng, "run", flaky)
    resp = hx.run(sq(1, plans=[hx.ir()]), sq(2, plans=[hx.ir(hx.w.measure_2)]))
    by = cards(resp)
    assert isinstance(resp, TurnResponse) and [c.sub_question_id for c in resp.answers] == ["sq_1", "sq_2"]
    assert by["sq_2"].status == "error" and by["sq_1"].status == "ok"
    close(hx.rows_of("sq_1"), [(hx.total(hx.r.amt),)])
    assert any("boom_engine" in repr(f) or "RuntimeError" in repr(f) for *_, f in hx.trace.events)


# ================================================================ 8. keyed fan-in
def test_fan_in_is_keyed_results_land_on_their_own_card_when_the_second_finishes_first(hx):
    """Brief: fan-in is keyed. Card 1 is delayed, so card 2 finishes first; each card still gets its own rows
    (measure_a total on sq_1, the other measure's total on sq_2) and the answers stay in the planned order."""
    real, done = hx.world.eng.run, []

    async def delayed(ir, user, ctx, **kw):
        if ir.measures == [hx.w.measure]:
            await asyncio.sleep(0.8)
        res = await real(ir, user, ctx, **kw)
        done.append(ir.measures[0])
        return res

    hx.mp.setattr(hx.world.eng, "run", delayed)
    resp = hx.run(sq(1, plans=[hx.ir()]), sq(2, plans=[hx.ir(hx.w.measure_2)]))
    assert done == [hx.w.measure_2, hx.w.measure], "the cards must run in parallel (card 2 first)"
    assert [c.sub_question_id for c in resp.answers] == ["sq_1", "sq_2"]
    assert all(c.status == "ok" for c in resp.answers)
    close(hx.rows_of("sq_1"), [(hx.total(hx.r.amt),)])
    close(hx.rows_of("sq_2"), [(hx.total(hx.r.qty),)])
    assert [r.sub_question_id for r in hx.narrate.runs_of("sq_1")] == ["sq_1"]
    assert [r.sub_question_id for r in hx.narrate.runs_of("sq_2")] == ["sq_2"]


# ================================================================ 9. clarify does not block; resume re-runs B7
def _clarify_card(hx, i=1) -> PlannedSubQuestion:
    opts = [ClarifyOption(label="option_one", ir_patch=hx.ir().model_dump(mode="json", exclude_none=True)),
            ClarifyOption(label="option_two",
                          ir_patch=hx.ir(hx.w.measure_2).model_dump(mode="json", exclude_none=True))]
    return sq(i, route="clarify", clarify_question="Which one do you mean?", clarify_options=opts)


def _validated_plans(calls) -> list[IRv1]:
    """The query plans B7 checked, from validate(conn, ctx, sq, ...) spy calls."""
    out = []
    for a, kw in calls:
        sq_ = kw.get("sq", a[2] if len(a) > 2 else None)
        out += list(sq_.query_plans)
    return out


def _state_payload(hx, state_id: str) -> dict:
    conn = connect.connect_app(hx.pb_db)
    try:
        with connect.tenant_scope(conn, hx.world.tenant):
            row = conn.execute("SELECT payload FROM phase_b.clarify_state WHERE tenant_id = %s "
                               "AND clarify_state_id = %s", (hx.world.tenant, state_id)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def test_a_clarify_card_does_not_block_a_data_card_in_the_same_turn(hx):
    """Brief: a clarify card does not block a sibling. The data card is ok in the same turn with the reference
    total; the clarify card has status clarify, a stored state id, the question and the options."""
    resp = hx.run(_clarify_card(hx, 1), sq(2, plans=[hx.ir(hx.w.measure_2)]))
    by = cards(resp)
    assert by["sq_2"].status == "ok"
    close(hx.rows_of("sq_2"), [(hx.total(hx.r.qty),)])
    c = by["sq_1"]
    assert c.status == "clarify" and c.clarify_state_id and c.clarify_question == "Which one do you mean?"
    assert [o.label for o in c.clarify_options] == ["option_one", "option_two"]
    assert hx.shape.of("sq_1") == []
    payload = _state_payload(hx, c.clarify_state_id)
    assert payload is not None and payload["sub_question_id"] == "sq_1"


def test_resume_with_an_option_reruns_b7_with_the_paused_ir_and_returns_the_data(hx):
    """Brief: resume re-runs B7. validate is called on the resumed card with clarify_base == the paused IR of the
    stored state (None for a B4 clarify route: its options carry the full IR); the picked option runs and returns
    its reference total."""
    first = hx.run(_clarify_card(hx, 1))
    state_id = cards(first)["sq_1"].clarify_state_id
    p = _state_payload(hx, state_id)["paused_ir"]
    expected_base = IRv1.model_validate(p) if p is not None else None
    calls, real = [], b7_validate.validate

    def spy(*a, **kw):
        calls.append((a, kw))
        return real(*a, **kw)

    hx.mp.setattr(b7_validate, "validate", spy)
    hx.mp.setattr(turn, "validate", spy, raising=False)
    resp = hx.resume(state_id, ClarifyAnswer(option_index=1))
    assert len(calls) >= 1, "B7 must run on every resumed card"
    assert all("clarify_base" in kw and kw["clarify_base"] == expected_base for _, kw in calls)
    # S10: B7 checked the PATCHED IR (option 1 picks measure_2), not the paused one
    assert [p.measures for p in _validated_plans(calls)] == [[hx.w.measure_2]]
    c = cards(resp)["sq_1"]
    assert c.status == "ok" and c.route == "data"
    close(hx.rows_of("sq_1"), [(hx.total(hx.r.qty),)])


@pytest.mark.parametrize("case", ["used_twice", "other_user"])
def test_a_refused_resume_is_a_policy_denied_card_and_runs_nothing(hx, case):
    """Design: B5 refused (a used state, or another user's) -> card policy_denied, no data, nothing runs."""
    first = hx.run(_clarify_card(hx, 1))
    state_id = cards(first)["sq_1"].clarify_state_id
    if case == "used_twice":
        assert cards(hx.resume(state_id, ClarifyAnswer(option_index=0)))["sq_1"].status == "ok"
        hx.shape.calls.clear()
        resp = hx.resume(state_id, ClarifyAnswer(option_index=0))
    else:
        resp = hx.resume(state_id, ClarifyAnswer(option_index=0), uid="user_2")
        assert hx.shape.calls == []
    assert [c.status for c in resp.answers] == ["policy_denied"]
    assert hx.shape.calls == []


# ================================================================ 10. distinct_values after B7
def test_distinct_values_route_asks_the_source_for_limit_plus_one(hx):
    """Brief: distinct_values runs through the source with limit + 1, after the policy checks; the card is ok."""
    values = [r[0] for r in ref(hx.world.dsn, f"SELECT DISTINCT {hx.r.dim} FROM {hx.r.table} "
                                              f"WHERE {hx.r.dim} IS NOT NULL ORDER BY 1")]
    hx.distinct.values = values
    req = DistinctValuesRequest(view=hx.w.view, dimension=hx.text_dim())
    resp = hx.run(sq(1, route="distinct_values", distinct_values=req))
    c = cards(resp)["sq_1"]
    assert c.status == "ok" and c.route == "distinct_values"
    assert len(hx.distinct.calls) == 1
    call = hx.distinct.calls[0]
    assert call.limit == LIMITS.distinct_values_limit + 1
    assert (call.view, call.dimension) == (hx.w.view, hx.text_dim())


# ================================================================ 11. time zone west of UTC, Date column
def _param_text(hx) -> str:
    assert hx.gw_calls, "no statement reached the gateway"
    return " ".join(str(p) for c in hx.gw_calls for p in (c.params or []))


def test_a_date_column_with_a_user_time_zone_west_of_utc_filters_the_local_day(hx):
    """Brief: a Date column with a time zone west of UTC gives the right local day. At 2025-03-01T03:00Z a user in
    America/New_York is on 2025-02-28: a to_date day range resolves to that day and the SQL date filter uses it
    (not 2025-03-01, the UTC day)."""
    today = TimeRange(kind="relative", unit="day", n=1, anchor="to_date")
    resp = hx.run(sq(1, plans=[hx.ir(time=today)]), tz="America/New_York", now=NY_NOW)
    assert cards(resp)["sq_1"].status in ("ok", "empty")
    text = _param_text(hx)
    assert "2025-02-28" in text and "2025-03-01" not in text


def test_without_a_user_time_zone_the_tenant_day_is_used(hx):
    """Contrast for the test above: the same instant for a user without a time zone resolves to the tenant day,
    2025-03-01 (F-alpha: UTC; F-beta: UTC+3), so the filter carries 2025-03-01 and not 2025-02-28."""
    today = TimeRange(kind="relative", unit="day", n=1, anchor="to_date")
    resp = hx.run(sq(1, plans=[hx.ir(time=today)]), now=NY_NOW)
    assert cards(resp)["sq_1"].status in ("ok", "empty")
    text = _param_text(hx)
    assert "2025-03-01" in text and "2025-02-28" not in text


# ================================================================ 12. detector clarify (4b B5 detectors wired in)
def test_a_detector_clarify_pauses_with_the_resolved_ir_and_resume_runs_b7_with_it_as_the_base(hx):
    """Design: the 4b detectors run on each data card after B6. The open-period detector (month to date, day 3 of the
    month, no year in the question) asks: the card is clarify, the stored state holds the RESOLVED IR as paused_ir
    (not None), and nothing ran. resume_turn then runs B7 with clarify_base equal to that paused IR and the picked
    option runs (status ok or empty, never clarify again)."""
    day3 = datetime(2025, 3, 3, 12, 0, tzinfo=timezone.utc)
    month = TimeRange(kind="relative", unit="month", n=1, anchor="to_date")
    first = hx.run(sq(1, plans=[hx.ir(time=month)]), now=day3)
    c = cards(first)["sq_1"]
    assert c.status == "clarify" and c.clarify_state_id
    assert [o.label for o in c.clarify_options] == ["current_period_to_date", "previous_full_period"]
    assert hx.shape.of("sq_1") == [] and hx.gw_calls == []
    paused = _state_payload(hx, c.clarify_state_id)["paused_ir"]
    assert paused is not None
    expected_base = IRv1.model_validate(paused)
    assert expected_base.view == hx.w.view and expected_base.measures == [hx.w.measure]
    calls, real = [], b7_validate.validate

    def spy(*a, **kw):
        calls.append((a, kw))
        return real(*a, **kw)

    hx.mp.setattr(b7_validate, "validate", spy)
    hx.mp.setattr(turn, "validate", spy, raising=False)
    resp = RUN(turn.resume_turn(hx.token(), c.clarify_state_id, ClarifyAnswer(option_index=0),
                                deps=hx.deps(now=day3)))
    assert len(calls) >= 1, "B7 must run on every resumed card"
    assert all("clarify_base" in kw and kw["clarify_base"] == expected_base for _, kw in calls)
    assert cards(resp)["sq_1"].status in ("ok", "empty")


# ================================================================ 11b. Date column, local day, DATA
def test_a_date_column_in_a_west_of_utc_zone_counts_only_the_local_day_rows(hx):
    """Data check of the Date-column rule: a row dated 2025-03-01 (the UTC day) and a row dated 2025-02-28 (the
    New York day at 2025-03-01T03:00Z). "Today" for a New York user must count only the 2025-02-28 row. A unique
    text value keeps the cache out and keeps other fixture rows out of the sum."""
    uniq = f"uniq_{secrets.token_hex(4)}"
    fid = 9_000_000 + secrets.randbelow(900_000)
    if hx.world.name == "alpha":
        ins = ("INSERT INTO wh_a.events_a (event_id, date_a, region_code, amount_a, qty_a) VALUES (%s, %s, %s, %s, 1)")
    else:
        ins = ("INSERT INTO wh_b.flows_b (flow_id, date_b, channel_b, amount_b, units_b) VALUES (%s, %s, %s, %s, 1)")
    rows = [(fid, "2025-03-01", uniq, 1000), (fid + 1, "2025-02-28", uniq, 10)]
    dsn = admin_dsn_of(hx.world.dsn)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.cursor().executemany(ins, rows)
    try:
        # the row is inserted after the index was built: a live lookup finds it (B6 sends only resolved values)
        hx.mp.setattr(s2, "route", lambda *a, **k: "live")
        hx.live_for = live_lookup.live_for(hx.world.eng)
        today = TimeRange(kind="relative", unit="day", n=1, anchor="to_date")
        f = Filter(member=hx.text_dim(), op="in", values=[uniq])
        resp = hx.run(sq(1, plans=[hx.ir(time=today, filters=[f])]), tz="America/New_York", now=NY_NOW)
        assert cards(resp)["sq_1"].status == "ok"
        close(hx.rows_of("sq_1"), [(10.0,)])
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            idc = "event_id" if hx.world.name == "alpha" else "flow_id"
            conn.execute(f"DELETE FROM {hx.r.table} WHERE {idc} IN (%s, %s)", (fid, fid + 1))


# ================================================================ 13. review fixes (B1, B2, S1, S3, S9)
def _uniq_time() -> TimeRange:
    """An absolute range with a random start: a statement unique to this run (the cache never answers it)."""
    start = date(1990, 1, 1) + timedelta(days=secrets.randbelow(3000))
    return TimeRange(kind="absolute", start=start, end=date(2100, 1, 1))


class ThreadedLLM(RecordedLLM):
    """RecordedLLM that runs each tool handler in a worker thread, as the SDK adapter does
    (phase_b/llm/sdk_test_adapter.py: asyncio.to_thread(spec.handler, args)). Results are kept."""

    def __init__(self, plan_script):
        super().__init__(plan_script)
        self.tool_results: list = []

    async def run(self, *, tools, budget, **kw):
        by_name = {t.name: t for t in tools}
        for rec in self.script.get("tool_calls", []):
            budget.take(rec["name"])
            self.tool_results.append(await asyncio.to_thread(by_name[rec["name"]].handler, rec.get("args", {})))
        return await RecordedLLM({**self.script, "tool_calls": []}).run(tools=tools, budget=budget, **kw)


class SlowRunner:
    """Wraps a runner: each statement waits `delay` seconds, so statements of one turn overlap; records the peak."""
    dialect = "postgres"

    def __init__(self, inner, delay: float = 0.5):
        self.inner, self.delay = inner, delay
        self.now = self.peak = 0
        self._lock = threading.Lock()

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        with self._lock:
            self.now += 1
            self.peak = max(self.peak, self.now)
        try:
            time.sleep(self.delay)
            return self.inner.run(sql, params, timeout_seconds=timeout_seconds)
        finally:
            with self._lock:
                self.now -= 1


def _lookup_call(term: str) -> dict:
    return {"name": "get_dimension_values", "args": {"dimension_id": None, "search_term": term}}


def test_b1_two_turns_on_two_event_loops_share_one_engine_without_loop_errors(hx, monkeypatch):
    """B1: two sequential asyncio.run turns on ONE engine. Each turn has 6 concurrent statements (> the parallel
    limit, so tasks wait on the B9 semaphore) and a live lookup from a B4 tool thread. Every card is ok in both turns
    (a semaphore bound to the first loop raises RuntimeError in the second), no RuntimeError is traced, and at most
    max_parallel_warehouse_statements run at once."""
    monkeypatch.setattr(s2, "route", lambda *a, **k: "live")
    slow = SlowRunner(hx.world.runner)
    eng = CubeEngine(hx.world.proc, Gateway(slow, lambda: connect.connect_app(hx.pb_db)))
    eng.register(hx.world.tenant, hx.world.pub.version, hx.world.pub.manifest)
    hx.live_for = live_lookup.live_for(eng)          # the production factory: bound to each turn

    def card(i):
        return sq(i, plans=[hx.ir(time=_uniq_time()), hx.ir(hx.w.measure_2, time=_uniq_time())],
                  purposes=["headline_kpi", "headline_kpi"])

    turn_ids = []
    for _ in range(2):
        slow.peak = 0
        call = _lookup_call(f"zz{secrets.token_hex(4)}")
        call["args"]["dimension_id"] = hx.text_dim()
        resp = hx.run(card(1), card(2), card(3), tool_calls=[call], llm_cls=ThreadedLLM, engine=eng)
        assert [c.status for c in resp.answers] == ["ok", "ok", "ok"]
        assert hx.llm.tool_results == [{"values": []}]
        assert 1 < slow.peak <= LIMITS.max_parallel_warehouse_statements
        turn_ids.append(resp.turn_id)
    assert not any("RuntimeError" in repr(f) for *_, f in hx.trace.events)
    # one Gateway per event loop: the two turns used two Gateways (each semaphore bound to its own loop)
    by_turn = {t: {id(c.gateway) for c in hx.gw_calls if c.ctx.turn_id == t} for t in turn_ids}
    assert all(len(g) == 1 for g in by_turn.values()) and by_turn[turn_ids[0]] != by_turn[turn_ids[1]]


def test_b2_a_live_lookup_inside_a_turn_carries_the_server_turn_id_and_policy_hash_and_counts(hx, monkeypatch):
    """B2: a live lookup made inside a turn (B4 tool, worker thread) reaches the gateway with the server turn_id and
    B1's policy_hash, and its statement is counted in the turn's shared counter (metrics.warehouse_statements)."""
    monkeypatch.setattr(s2, "route", lambda *a, **k: "live")
    hx.live_for = live_lookup.live_for(hx.world.eng)
    term = f"zz{secrets.token_hex(4)}"
    call = _lookup_call(term)
    call["args"]["dimension_id"] = hx.text_dim()
    resp = hx.run(sq(1, plans=[hx.ir(time=_uniq_time())]), tool_calls=[call], llm_cls=ThreadedLLM)
    assert cards(resp)["sq_1"].status == "ok"
    assert hx.llm.tool_results == [{"values": []}]
    look = [c for c in hx.gw_calls if term in " ".join(str(p) for p in (c.params or []))]
    data = [c for c in hx.gw_calls if c not in look]
    assert len(look) == 1 and len(data) == 1
    assert look[0].ctx.turn_id == resp.turn_id == data[0].ctx.turn_id
    assert look[0].ctx.policy_hash == data[0].ctx.policy_hash and len(look[0].ctx.policy_hash) == 64
    assert resp.metrics.warehouse_statements == 2


def test_s1_b7_validates_the_final_ir_after_b6(hx, monkeypatch):
    """S1: B6 (and the detectors) may change the IR; B7 must check the FINAL IR. Here B6 is made to swap the planned
    (allowed) measure for the column-blocked one: B7 sees the blocked measure and refuses the card (policy_denied);
    nothing runs."""
    real_resolve = b6_resolve.resolve_ir

    def swapped(ir, ctx, **kw):
        r = real_resolve(ir, ctx, **kw)
        return dataclasses.replace(r, ir=r.ir.model_copy(update={"measures": [hx.w.measure]}))

    monkeypatch.setattr(b6_resolve, "resolve_ir", swapped)
    calls, real = [], b7_validate.validate

    def spy(*a, **kw):
        calls.append((a, kw))
        return real(*a, **kw)

    monkeypatch.setattr(b7_validate, "validate", spy)
    resp = hx.run(sq(1, plans=[hx.ir(hx.w.measure_2)]), role=ROLE_BLK_MEASURE)
    assert [p.measures for p in _validated_plans(calls)] == [[hx.w.measure]]
    assert cards(resp)["sq_1"].status == "policy_denied"
    assert hx.gw_calls == []


def test_s3_one_raising_run_of_a_multi_plan_card_is_that_run_error_and_the_card_partial(hx):
    """S3: per-run isolation. A card with two plans; the engine raises for the second: that run is status error
    (class name only), the first run is ok with its reference total, the card is partial."""
    real = hx.world.eng.run

    async def flaky(ir, user, ctx, **kw):
        if ir.measures == [hx.w.measure_2]:
            raise RuntimeError("boom_run_secret_text")
        return await real(ir, user, ctx, **kw)

    hx.mp.setattr(hx.world.eng, "run", flaky)
    resp = hx.run(sq(1, plans=[hx.ir(), hx.ir(hx.w.measure_2)], purposes=["headline_kpi", "headline_kpi"]))
    c = cards(resp)["sq_1"]
    assert c.status == "partial" and c.partial is True
    runs = hx.narrate.runs_of("sq_1")
    assert [r.status for r in runs] == ["ok", "error"]
    assert runs[1].error_code == "RuntimeError"
    close(hx.rows_of("sq_1"), [(hx.total(hx.r.amt),)])
    assert any("RuntimeError" in repr(f) for *_, f in hx.trace.events)
    assert not any("boom_run_secret_text" in repr(f) for *_, f in hx.trace.events)


class KwSession:
    def __init__(self):
        self.saved: list[dict] = []

    def save_turn(self, ctx, **kw):
        self.saved.append(kw)


def test_s9_resume_keeps_the_session(hx, monkeypatch):
    """S9: resume_turn takes the session_id (ClarifyState forbids extra payload keys, so the session is not stored in
    the clarify payload). B1 loads with it and the session store saves the resumed turn under it."""
    session_id = f"sess_{secrets.token_hex(4)}"
    first = hx.run(_clarify_card(hx, 1), session_id=session_id)
    state_id = cards(first)["sq_1"].clarify_state_id
    loads, real_load = [], b1_load.load

    def spy(conn, user, **kw):
        loads.append(kw.get("session_id"))
        return real_load(conn, user, **kw)

    monkeypatch.setattr(b1_load, "load", spy)
    hx.session = KwSession()
    resp = hx.resume(state_id, ClarifyAnswer(option_index=1), session_id=session_id)
    assert cards(resp)["sq_1"].status == "ok"
    assert loads == [session_id]
    assert [s["session_id"] for s in hx.session.saved] == [session_id]


def test_metrics_add_the_llm_usage_of_every_narration_to_b4(hx):
    """Fix list (metrics): llm_calls / tokens / cost of the turn = B4 + every Narration (spec 7.6, 13). Two data
    cards, each narration reports 1 call, 10 tokens in, 5 out and 0.25 USD: the turn adds 2 calls, 20 in, 10 out and
    0.5 USD to the B4-only figures of the same plan."""
    plans = (sq(1, plans=[hx.ir()]), sq(2, plans=[hx.ir(hx.w.measure_2)]))
    base = hx.run(*plans).metrics
    hx.narrate.usage = Narration(text=None, llm_calls=1, tokens_in=10, tokens_out=5, cost_usd=0.25)
    m = hx.run(*plans).metrics
    assert (m.llm_calls, m.tokens_in, m.tokens_out) == (base.llm_calls + 2, base.tokens_in + 20, base.tokens_out + 10)
    assert m.cost_usd == pytest.approx(base.cost_usd + 0.5)


def test_s7_langsmith_tracing_env_sends_nothing_from_the_graph():
    """S7: the graph must never send a trace (data and SQL would leave the process). With LANGSMITH_TRACING and
    LANGCHAIN_TRACING_V2 set to true, running the graph makes no LangChain tracer and posts no run tree. The endpoint
    is a closed local port, so even a failing fix sends nothing out."""
    import os

    from langchain_core.tracers.langchain import LangChainTracer
    from langsmith import run_trees
    from langsmith import utils as ls_utils

    from phase_b.flow import graph

    env = {"LANGSMITH_TRACING": "true", "LANGCHAIN_TRACING_V2": "true",
           "LANGSMITH_API_KEY": "placeholder-not-a-key", "LANGSMITH_ENDPOINT": "http://127.0.0.1:9"}
    saved = {k: os.environ.get(k) for k in env}
    made: list[str] = []
    real_init, real_post, real_patch = LangChainTracer.__init__, run_trees.RunTree.post, run_trees.RunTree.patch

    def spy_init(self, *a, **kw):
        made.append("tracer")
        real_init(self, *a, **kw)

    async def card_fn(sq_, index):
        return AnswerCard(sub_question_id=sq_.sub_question_id, question_span=sq_.question_span, route=sq_.route,
                          status="error", narrative=None, narrative_notice=None, how_made=None,
                          verdict_target_id=sq_.sub_question_id), []

    LangChainTracer.__init__ = spy_init
    run_trees.RunTree.post = lambda self, *a, **k: made.append("post")
    run_trees.RunTree.patch = lambda self, *a, **k: made.append("patch")
    os.environ.update(env)
    ls_utils.get_env_var.cache_clear()
    try:
        out = RUN(graph.run_cards(card_fn, [sq(1, route="not_covered", not_covered_reason="forecast_not_supported")]))
    finally:
        LangChainTracer.__init__, run_trees.RunTree.post, run_trees.RunTree.patch = real_init, real_post, real_patch
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        ls_utils.get_env_var.cache_clear()
    assert [c.sub_question_id for c, _ in out] == ["sq_1"]
    assert made == [], f"tracing was not disabled: {made}"


# ================================================================ 14. B6 value resolution in the card flow, session owner
import contextlib                                   # noqa: E402  (new section: helpers kept next to the tests)

SESSION_MISMATCH_EVENT = "session_owner_mismatch"


@contextlib.contextmanager
def _uniq_row(hx, uniq: str, amount: int = 10):
    """One warehouse row with a unique text value (the fixture index does not know it; a live lookup does)."""
    fid = 9_500_000 + secrets.randbelow(400_000)
    if hx.world.name == "alpha":
        ins = "INSERT INTO wh_a.events_a (event_id, date_a, region_code, amount_a, qty_a) VALUES (%s, %s, %s, %s, 1)"
        idc = "event_id"
    else:
        ins = "INSERT INTO wh_b.flows_b (flow_id, date_b, channel_b, amount_b, units_b) VALUES (%s, %s, %s, %s, 1)"
        idc = "flow_id"
    dsn = admin_dsn_of(hx.world.dsn)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(ins, (fid, "2025-03-01", uniq, amount))
    try:
        yield
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(f"DELETE FROM {hx.r.table} WHERE {idc} = %s", (fid,))


def _audit_count(hx, event: str) -> int:
    conn = connect.connect_app(hx.pb_db)
    try:
        with connect.tenant_scope(conn, hx.world.tenant):
            return conn.execute("SELECT count(*) FROM phase_b.security_audit WHERE tenant_id = %s AND event = %s",
                                (hx.world.tenant, event)).fetchone()[0]
    finally:
        conn.close()


def _audit_rows(hx, event: str) -> list[tuple]:
    conn = connect.connect_app(hx.pb_db)
    try:
        with connect.tenant_scope(conn, hx.world.tenant):
            return conn.execute("SELECT user_id, payload FROM phase_b.security_audit WHERE tenant_id = %s "
                                "AND event = %s ORDER BY id", (hx.world.tenant, event)).fetchall()
    finally:
        conn.close()


def _eq(hx, *values, op="eq") -> Filter:
    return Filter(member=hx.text_dim(), op=op, values=list(values))


def _ref_by_value(hx, col: str, value: str) -> float:
    return float(ref(hx.world.dsn, f"SELECT SUM({col}) FROM {hx.r.table} WHERE {hx.r.dim} = %s", (value,))[0][0])


def test_b6_a_filter_value_written_in_another_case_is_resolved_and_the_rows_equal_the_reference(hx):
    """Owner decision 4a: the LLM writes the value in upper case. B6 (S2 lookup) gives the canonical value; the SQL
    carries the canonical value (not the LLM text) and the total equals the hand-written SUM for that value."""
    value = w4.distinct_values(hx.world.fx)[0]
    assert value.upper() != value
    resp = hx.run(sq(1, plans=[hx.ir(filters=[*hx.base_filters(), _eq(hx, value.upper())])]))
    assert cards(resp)["sq_1"].status == "ok"
    close(hx.rows_of("sq_1"), [(_ref_by_value(hx, hx.r.amt, value),)])
    text = _param_text(hx)
    assert value in text and value.upper() not in text


def test_b6_an_ambiguous_value_gives_a_clarify_card_next_to_an_ok_sibling(hx):
    """Owner decision 4b: a stem that fits two or more real values is ambiguous. The card is clarify (options = the
    real values, state with the paused IR), nothing ran for it, the sibling is ok. Picking an option runs the card
    with that real value and returns its reference total."""
    values = w4.distinct_values(hx.world.fx)
    stem = values[0][:-1]
    fits = [v for v in values if stem.lower() in v.lower()]
    assert len(fits) >= 2
    resp = hx.run(sq(1, plans=[hx.ir(filters=[*hx.base_filters(), _eq(hx, stem)])]),
                  sq(2, plans=[hx.ir(hx.w.measure_2)]))
    by = cards(resp)
    assert by["sq_2"].status == "ok"
    c = by["sq_1"]
    assert c.status == "clarify" and c.clarify_state_id and c.clarify_question
    assert {o.label for o in c.clarify_options} == set(fits)
    assert hx.shape.of("sq_1") == [] and len(hx.gw_calls) == 1          # only the sibling reached the warehouse
    paused = _state_payload(hx, c.clarify_state_id)["paused_ir"]
    assert paused is not None and IRv1.model_validate(paused).view == hx.w.view
    hx.shape.calls.clear()
    pick = next(i for i, o in enumerate(c.clarify_options) if o.label == fits[0])
    again = hx.resume(c.clarify_state_id, ClarifyAnswer(option_index=pick))
    assert cards(again)["sq_1"].status == "ok"
    close(hx.rows_of("sq_1"), [(_ref_by_value(hx, hx.r.amt, fits[0]),)])


def test_b6_a_value_the_user_may_not_see_is_never_sent_to_sql_and_the_card_is_empty(bx):
    """Owner decision 4c: role_b has a deny rule on ledger_b.zone_b = zone_3 (view_c). The value is looked up with
    the deny rule applied (live lookup): no match. NO data statement runs (no aggregate reaches the gateway), the card
    is the defined no-match outcome (status empty, no run). The same user asking for an allowed value gets its rows."""
    zone = "ledger_b.zone_b"
    f_denied = Filter(member=zone, op="eq", values=["zone_3"])
    bx.live_for = live_lookup.live_for(bx.world.eng)
    resp = bx.run(sq(1, plans=[ir_c(filters=[f_denied])]), role="role_b")
    c = cards(resp)["sq_1"]
    assert c.status == "empty" and c.narrative is None
    assert bx.shape.of("sq_1") == [] and bx.narrate.runs_of("sq_1") == []
    assert all("SUM(" not in str(g.sql).upper().replace(" ", "") for g in bx.gw_calls), "a data statement ran"
    assert not any("zone_3" in repr(p) and "SUM(" in str(g.sql).upper().replace(" ", "")
                   for g in bx.gw_calls for p in (g.params or []))
    # contrast: an allowed value of the same member runs and equals the reference
    resp2 = bx.run(sq(2, plans=[ir_c(filters=[Filter(member=zone, op="eq", values=["zone_1"])])]), role="role_b")
    assert cards(resp2)["sq_2"].status == "ok"
    close(bx.rows_of("sq_2"), ref(bx.world.dsn, "SELECT SUM(value_c) FROM wh_b.ledger_b WHERE zone_b = 'zone_1'"))


def test_b6_a_live_lookup_resolution_statement_counts_in_the_turn_counter(hx, monkeypatch):
    """Owner decision 4d: with the live route the resolution is a warehouse statement. It carries the turn's
    GatewayContext and counts: the shared counter of the turn (metrics.warehouse_statements) = the statements that
    reached the gateway = 1 lookup + 1 data run."""
    monkeypatch.setattr(s2, "route", lambda *a, **k: "live")
    hx.live_for = live_lookup.live_for(hx.world.eng)
    uniq = f"uniq_{secrets.token_hex(4)}"
    with _uniq_row(hx, uniq, 10):
        resp = hx.run(sq(1, plans=[hx.ir(filters=[*hx.base_filters(), _eq(hx, uniq)])]))
    assert cards(resp)["sq_1"].status == "ok"
    close(hx.rows_of("sq_1"), [(10.0,)])
    look = [g for g in hx.gw_calls if "SUM(" not in str(g.sql).upper().replace(" ", "")]     # the lookup is no aggregate
    assert uniq.replace("_", "\\_") in " ".join(str(p) for p in look[0].params)     # LIKE-escaped term
    assert len(look) == 1 and look[0].ctx.turn_id == resp.turn_id
    assert len(hx.gw_calls) == 2 and resp.metrics.warehouse_statements == 2


@pytest.mark.parametrize("tool", [False, True], ids=["filter", "tool"])
def test_b6_a_failed_lookup_is_an_error_card_never_no_value(hx, monkeypatch, tool):
    """Task 2, fault 1: the lookup of a filter value times out: the card is the error card of a failed query, with the
    code in the trace; no data statement runs. In a B4 tool the planner gets the code, not an empty list."""
    monkeypatch.setattr(s2, "route", lambda *a, **k: "live")
    hx.live_for = live_lookup.live_for(hx.world.eng)
    real = hx.world.runner.run

    def failing(sql, params=None, **kw):
        if "SUM(" in sql.upper():
            return real(sql, params, **kw)
        raise ReadOnlyViolation("statement_timeout")
    monkeypatch.setattr(hx.world.runner, "run", failing)
    if tool:
        call = _lookup_call("zz")
        call["args"]["dimension_id"] = hx.text_dim()
        hx.run(sq(1, plans=[hx.ir(time=_uniq_time())]), tool_calls=[call], llm_cls=ThreadedLLM)
        assert hx.llm.tool_results == [{"error": "statement_timeout"}]
        return
    c = cards(hx.run(sq(1, plans=[hx.ir(filters=[*hx.base_filters(), _eq(hx, "some_value")])])))["sq_1"]
    assert c.status == "error" and c.narrative_notice is None
    assert not any("SUM(" in str(g.sql).upper() for g in hx.gw_calls)
    assert any("statement_timeout" in repr(e) for e in hx.trace.events)


def _insert_session_row(hx, session_id: str, uid: str) -> None:
    conn = connect.connect_app(hx.pb_db)
    try:
        with connect.tenant_scope(conn, hx.world.tenant):
            conn.execute("INSERT INTO phase_b.session_turns (tenant_id, turn_id, session_id, user_id, payload) "
                         "VALUES (%s, %s, %s, %s, '{}'::jsonb)",
                         (hx.world.tenant, secrets.token_hex(8), session_id, uid))
    finally:
        conn.close()


def test_resume_with_a_session_id_of_another_user_is_refused_and_audited_once(hx):
    """Owner decision 5: user_2 resumes with a session_id that user_1 owns (phase_b.session_turns.user_id). One
    policy_denied card, nothing runs, exactly one security_audit row (stable event name, no session id or other client
    data in the payload), and user_2's own clarify state is NOT consumed (it still resumes without that session)."""
    session_id = f"sess_{secrets.token_hex(4)}"
    _insert_session_row(hx, session_id, "user_1")
    first = hx.run(_clarify_card(hx, 1), uid="user_2")
    state_id = cards(first)["sq_1"].clarify_state_id
    before, calls = _audit_count(hx, SESSION_MISMATCH_EVENT), len(hx.gw_calls)
    resp = hx.resume(state_id, ClarifyAnswer(option_index=0), uid="user_2", session_id=session_id)
    assert [c.status for c in resp.answers] == ["policy_denied"]
    assert hx.shape.calls == [] and len(hx.gw_calls) == calls
    rows = _audit_rows(hx, SESSION_MISMATCH_EVENT)
    assert _audit_count(hx, SESSION_MISMATCH_EVENT) == before + 1
    user_id, payload = rows[-1]
    assert user_id == "user_2" and session_id not in repr(payload) and "user_1" not in repr(payload)
    ok = hx.resume(state_id, ClarifyAnswer(option_index=0), uid="user_2")           # the state was not consumed
    assert cards(ok)["sq_1"].status == "ok"


def test_resume_with_a_new_or_own_session_id_is_allowed_and_not_audited(hx):
    """Owner decision 5, other side: a session id without rows is a new session; the user's own session is fine."""
    before = _audit_count(hx, SESSION_MISMATCH_EVENT)
    new_id, own_id = f"sess_{secrets.token_hex(4)}", f"sess_{secrets.token_hex(4)}"
    _insert_session_row(hx, own_id, "user_1")
    for sid in (new_id, own_id):
        first = hx.run(_clarify_card(hx, 1))
        state_id = cards(first)["sq_1"].clarify_state_id
        resp = hx.resume(state_id, ClarifyAnswer(option_index=0), session_id=sid)
        assert cards(resp)["sq_1"].status == "ok"
    assert _audit_count(hx, SESSION_MISMATCH_EVENT) == before


# ================================================================ 4d: the real shape and visuals (DB)
def _run_real_steps(hx, *sqs):
    """The real 4d shape and visuals; narrate is the spy (no text), so number check stays the fake."""
    from phase_b.flow.step_shape import B10ShapeStep
    from phase_b.flow.step_visuals import DefaultCardVisualsStep
    plan = script(*sqs)
    plan["tool_calls"] = []
    d = hx.deps(plan)
    d.shape = B10ShapeStep(d.engine, d.store_connect)
    d.card_visuals = DefaultCardVisualsStep()
    return RUN(turn.run_turn(hx.token(), QUESTION, None, deps=d))


def test_real_steps_breakdown_and_empty_cards_end_to_end(hx):
    from phase_b.flow.b10_shape import NO_DATA_IN_TIME_RANGE
    void = TimeRange(kind="absolute", start=date(1801, 1, 1), end=date(1802, 1, 1))
    resp = _run_real_steps(hx, sq(1, plans=[hx.ir(dims=[hx.text_dim()])], purposes=["breakdown"]),
                           sq(2, plans=[hx.ir(dims=[hx.text_dim()], time=void)], purposes=["breakdown"]))
    c = cards(resp)
    assert c["sq_1"].status == "ok" and (c["sq_1"].charts or c["sq_1"].tables)
    assert c["sq_2"].status == "empty" and c["sq_2"].narrative_notice == NO_DATA_IN_TIME_RANGE



def test_real_cross_view_turn_shows_the_derived_kpi_cards(bx):
    """A real cross-view turn (DB) through the real shape and visuals: one KPI card per derived op, with the
    reference value in its data (one derived key from engine to visuals, owner 19 Dec 2026)."""
    from phase_b.flow.b10_shape import derived_key
    ta = bx.total("amount_b")
    tb = float(ref(bx.world.dsn, "SELECT SUM(value_c) FROM wh_b.ledger_b")[0][0])
    plan = sq(1, plans=[ir_b(), ir_c()], purposes=["cross_view_side"] * 2,
              combine=CrossFactCombine(side_indices=[0, 1], ops=["diff", "pct_diff", "ratio"]))
    card = cards(_run_real_steps(bx, plan))["sq_1"]
    assert card.status == "ok"
    m = ir_b().measures[0]
    by_series = {tuple(k.series): k for k in card.kpi_cards}
    for op, ref_value in (("diff", ta - tb), ("pct_diff", (ta - tb) / tb), ("ratio", ta / tb)):
        kpi = by_series[(derived_key(op, m),)]
        assert kpi.data.rows[0][0] == pytest.approx(ref_value)


def test_large_catalog_follow_up_after_data_reaches_b4(hx, monkeypatch):
    from copy import deepcopy
    from phase_b.flow.s4_session import SessionStoreImpl
    from phase_b.index import cards

    real_load = turn._load

    async def large_load(*args, **kwargs):
        ctx = await real_load(*args, **kwargs)
        ctx.manifest = deepcopy(ctx.manifest)
        ds_name, name = hx.w.measure.split(".", 1)
        dataset = h.dataset(ctx.manifest, ds_name)
        metric = h.metric(ctx.manifest, ds_name, name)
        view = next(v for v in h.views(ctx.manifest) if v["name"] == hx.w.view)
        for i in range(121):
            item = deepcopy(metric)
            item["name"] = f"extra_{i}"
            dataset["metrics"].append(item)
            view["measures"].append(f"{ds_name}.extra_{i}")
        from phase_b.index import policy
        allowed = policy.allowed_members(ctx.manifest, ctx.user)
        assert sum(not m.startswith("view:") for m in allowed) > 120
        return ctx

    monkeypatch.setattr(turn, "_load", large_load)
    cosine = [0.9]
    monkeypatch.setattr(cards, "vector_search", lambda *a: [(hx.w.measure, cosine[0])])
    monkeypatch.setattr(cards, "fts_search", lambda *a: [])
    monkeypatch.setattr(cards, "exact_search", lambda *a: [])
    hx.session = SessionStoreImpl(lambda: connect.connect_app(hx.pb_db), now=lambda: NOW)
    sid = f"session_{secrets.token_hex(4)}"
    first = hx.run(sq(1, plans=[hx.ir()]), session_id=sid)
    assert first.answers[0].status == "ok"
    cosine[0] = 0.1
    follow = hx.run(sq(1, plans=[hx.ir(dims=[hx.text_dim()])]), session_id=sid,
                    question="Now group that by the dimension.")
    assert follow.metrics.llm_calls > 0
    assert follow.answers[0].status == "ok"

    fresh = hx.run(sq(1, plans=[hx.ir()]), session_id=f"new_{secrets.token_hex(4)}",
                   question="Now group that by the dimension.")
    assert fresh.metrics.llm_calls == 0
    assert fresh.answers[0].status == "not_covered"
    expired = hx.run(sq(1, plans=[hx.ir()]), session_id=sid,
                     now=NOW + timedelta(minutes=LIMITS.session_ttl_minutes + 1),
                     question="Now group that by the dimension.")
    assert expired.metrics.llm_calls == 0
    assert expired.answers[0].status == "not_covered"
