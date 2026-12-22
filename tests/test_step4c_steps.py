"""Step 4c, the small interfaces for the parts built later (4d shape, 4e narrate and number check, 4f answer,
session store, trace sink) and run_turn calling them in order. One simple turn on F-alpha (a Cube process on the
fixture, a recorded plan, no network). Synthetic names only.

Assumptions about the fakes (listed in the report): each fake takes no constructor arguments; MemorySessionStore
and ListTraceSink keep their records in one list attribute (found by type, whatever its name)."""
from __future__ import annotations

import asyncio
import importlib
import inspect
import uuid
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import PlannedSubQuestion, PlanOutput
from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.db import connect
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow.b0_auth import mint_test_token
from phase_b.index.s2 import StubLiveLookup
from phase_b.llm.fake_adapter import RecordedLLM
from tests.conftest import FIXTURES
from tests.fixtures import world4a as w4
from tests.fixtures.fake_embed import fake_embed
from tests.fixtures.meta import META
from tests.step3b_common import engine_for

AUD, ISS, HMAC = "aud_placeholder", "iss_placeholder", "test-only-audit-hmac-key-placeholder"
MEASURE = "events_a.measure_b"


def _steps():
    return importlib.import_module("phase_b.flow.steps")


def _turn():
    return importlib.import_module("phase_b.flow.turn")


def _only_list(obj) -> list:
    lists = [v for v in vars(obj).values() if isinstance(v, list)]
    assert len(lists) == 1, "a fake keeps its records in exactly one list attribute"
    return lists[0]


# ---------- the fakes are small and satisfy the interfaces ----------
def _run_of(shape=None, ir=None) -> QueryRun:
    return QueryRun(run_id="r1", sub_question_id="sq_1", purpose="headline_kpi", ir=ir, sql=None, params=None,
                    statements=1, rows_meta=None, shape=shape, status="ok")


def _card() -> AnswerCard:
    return AnswerCard(sub_question_id="sq_1", question_span="span", route="data", status="ok", narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id="r1")


def _metrics() -> TurnMetrics:
    return TurnMetrics(llm_calls=0, tool_calls=0, tokens_in=0, tokens_out=0, cost_usd=0.0,
                       warehouse_statements=0, cache_hits=0, latency_ms=0, per_step_ms={})


def test_protocol_names_and_methods_exist():
    s = _steps()
    for proto, method in [("ShapeStep", "shape"), ("NarrateStep", "narrate"), ("NumberCheckStep", "check"),
                          ("AnswerStep", "build"), ("SessionStore", "save_turn"), ("TraceSink", "span")]:
        assert hasattr(getattr(s, proto), method), proto
    for fake, method in [("FakeShape", "shape"), ("FakeNarrate", "narrate"), ("FakeNumberCheck", "check"),
                         ("FakeAnswer", "build"), ("MemorySessionStore", "save_turn"),
                         ("ListTraceSink", "span")]:
        assert callable(getattr(getattr(s, fake)(), method)), fake
    assert hasattr(s, "Narration")
    for fake, method in [("FakeShape", "shape"), ("FakeNarrate", "narrate"), ("FakeAnswer", "build")]:
        assert inspect.iscoroutinefunction(getattr(getattr(s, fake)(), method)), fake     # these three are async
    assert not inspect.iscoroutinefunction(s.FakeNumberCheck().check)
    assert list(inspect.signature(s.FakeShape().shape).parameters) == ["ctx", "gctx", "run", "rows", "columns", "resolved"]
    assert list(inspect.signature(s.FakeNarrate().narrate).parameters) == ["ctx", "card", "runs", "shaped", "question"]
    span = inspect.signature(s.ListTraceSink().span).parameters
    for name in ("tenant_id", "turn_id", "step", "sub_question_id", "run_id"):
        assert name in span, name
    for name in ("tenant_id", "sub_question_id", "run_id"):
        assert span[name].kind is inspect.Parameter.KEYWORD_ONLY, name
    save = inspect.signature(s.MemorySessionStore().save_turn).parameters
    assert "plan" in save and "runs_by_card" in save


def test_narration_defaults_and_frozen():
    s = _steps()
    n = s.Narration(text=None)
    assert (n.llm_calls, n.tokens_in, n.tokens_out, n.cost_usd) == (0, 0, 0, 0.0)
    with pytest.raises(Exception):
        n.text = "x"


def test_fake_shape_scalar_for_one_row_without_dimension_else_breakdown():
    s = _steps()
    scalar = asyncio.run(s.FakeShape().shape(
        None, None, _run_of(ir=IRv1(view="view_a", measures=[MEASURE], time=TimeRange(kind="all_time"))), [(5,)], ["c"])).run
    assert scalar.shape == "scalar" and scalar.rows_meta.row_count == 1
    assert scalar.rows_meta.truncated is False and scalar.rows_meta.grand_total is None
    ir = IRv1(view="view_a", measures=[MEASURE], dimensions=["events_a.region_code"], time=TimeRange(kind="all_time"))
    many = asyncio.run(s.FakeShape().shape(None, None, _run_of(ir=ir), [("a", 1), ("b", 2)], ["d", "c"])).run
    assert many.shape == "category_breakdown" and many.rows_meta.row_count == 2


def test_other_fakes_do_nothing_but_record():
    s = _steps()
    nar = asyncio.run(s.FakeNarrate().narrate(None, _card(), [], {}, "q"))
    assert isinstance(nar, s.Narration) and nar.text is None and nar.llm_calls == 0
    assert s.FakeNumberCheck().check(None, "text", [], {}) is True
    resp = asyncio.run(s.FakeAnswer().build(ctx=None, turn_id="t", trace_id="x", cards=[_card()], runs_by_card={},
                                            overflow_clauses=["c"], metrics=_metrics()))
    assert isinstance(resp, TurnResponse) and resp.turn_id == "t" and resp.trace_id == "x"
    assert resp.turn_summary is None and len(resp.answers) == 1 and resp.overflow_clauses == ["c"]
    store, sink = s.MemorySessionStore(), s.ListTraceSink()
    store.save_turn(None, session_id="s1", turn_id="t", plan=None, runs_by_card={}, response=resp)
    sink.span(tenant_id="ten", turn_id="t", step="b4", sub_question_id="sq_1", run_id="r1", ms=3)
    sink.span(tenant_id="ten", turn_id="t", step="b5")
    assert len(_only_list(store)) == 1 and len(_only_list(sink)) == 2
    ev = _only_list(sink)[0]
    assert "ten" in ev and "t" in ev and "b4" in ev and "sq_1" in ev and "r1" in ev
    assert ev[-1] == {"ms": 3} or ev[-1].get("ms") == 3


# ---------- run_turn calls each step, in order ----------
@pytest.fixture(scope="module")
def proc(fixture_alpha):
    p = CubeProcess(fixture_alpha, statement_log=True).start()
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture
def world(proc, pb_db, fixture_alpha, monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", HMAC)
    monkeypatch.setenv("PHASE_B_JWT_AUDIENCE", AUD)
    monkeypatch.setenv("PHASE_B_JWT_ISSUER", ISS)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()
    pub = key.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    fx = SimpleNamespace(name="alpha", dsn=fixture_alpha, model=FIXTURES / "alpha" / "model.yaml", meta=META["alpha"])
    published = w4.publish_doc(fx, pb_db, w4.doc_of(fx), index=True)
    engine, runner = engine_for(proc, fixture_alpha, pb_db)
    engine.register(published.tenant, published.version, published.manifest)
    token = mint_test_token(private_key=priv, tenant_id=published.tenant, user_id="user_1",
                            roles=[w4.ALL_ROWS_ROLE["alpha"]], audience=AUD, issuer=ISS)
    plan = PlanOutput(sub_questions=[PlannedSubQuestion(
        sub_question_id="sq_1", question_span="span_placeholder", route="data",
        query_plans=[IRv1(view="view_a", measures=[MEASURE], time=TimeRange(kind="all_time"))],
        purposes=["headline_kpi"])])
    llm = RecordedLLM({"llm_model": "recorded-model-1", "tool_calls": [],
                       "output": plan.model_dump(mode="json")})
    try:
        yield SimpleNamespace(token=token, public_key=pub, engine=engine, llm=llm, pb_db=pb_db)
    finally:
        runner.close()


class _Distinct:
    def fetch(self, **kw):
        raise AssertionError("not used in this turn")


def test_run_turn_calls_shape_narrate_number_check_answer_save_trace_in_order(world):
    s, turn = _steps(), _turn()
    events: list[str] = []
    session, trace = s.MemorySessionStore(), s.ListTraceSink()

    class Shape(s.FakeShape):
        async def shape(self, ctx, gctx, run, rows, columns, resolved=None):
            events.append("shape")
            return await super().shape(ctx, gctx, run, rows, columns, resolved)

    class Narrate(s.FakeNarrate):
        async def narrate(self, ctx, card, runs, shaped, question=""):
            # a text, so B13 has something to check (with no text the number check is skipped since the
            # 19 Dec 2026 narration fix, and the card gets a notice)
            events.append("narrate")
            return s.Narration(text="A summary.", llm_calls=1)

    class Check(s.FakeNumberCheck):
        def check(self, ctx, narrative, runs, shaped, question=""):
            events.append("number_check")
            return super().check(ctx, narrative, runs, shaped)

    class Answer(s.FakeAnswer):
        async def build(self, **kw):
            events.append("answer")
            self.kw = kw
            return await super().build(**kw)

    class Session(s.MemorySessionStore):
        def save_turn(self, ctx, **kw):
            events.append("save_turn")
            return super().save_turn(ctx, **kw)

    answer, saver = Answer(), Session()
    deps = turn.TurnDeps(
        public_key=world.public_key, store_connect=lambda: connect.connect_app(world.pb_db), engine=world.engine,
        llm=world.llm, embed_fn=fake_embed, live_for=lambda ctx, gctx: StubLiveLookup(),
        distinct_for=lambda ctx, gctx: _Distinct(),
        shape=Shape(), card_visuals=s.FakeCardVisuals(), narrate=Narrate(), number_check=Check(),
        answer=answer, session=saver, trace=trace)
    session_id = f"sess_{uuid.uuid4().hex[:8]}"
    response = asyncio.run(turn.run_turn(world.token, "What is measure_b in total?", session_id, deps=deps))

    assert events == ["shape", "narrate", "number_check", "answer", "save_turn"]
    assert isinstance(response, TurnResponse) and [c.status for c in response.answers] == ["ok"]
    assert answer.kw["turn_id"] == response.turn_id and len(response.turn_id) == 32
    saved = _only_list(saver)
    assert saved[0][0] == response.turn_id
    spans = _only_list(trace)
    assert spans and all(sp[1] == response.turn_id for sp in spans)   # (tenant_id, turn_id, step, ...)
