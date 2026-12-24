"""Shared harness of the UI tests: the served app with a fake LLM, a fake engine and the invented model of fixture
alpha. No Cube process and no live AI. Synthetic names only.

    world = make_world(fixture_alpha, pb_db)          # the published model (B1, B3, B4, B7 run for real)
    deps = make_deps(world, pb_db, keys.pub, plan_script(sq(1, plans=[world.ir()])), progress=Recorder())
    client = served(pb_db, keys.pub, deps)            # POST /ask, /clarify, /verdict of the real app
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from types import SimpleNamespace

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from phase_b.api.app import create_app
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import PlannedSubQuestion, PlanOutput
from phase_b.contracts.run import VisualData, VisualSpec
from phase_b.db import connect
from phase_b.engine.base import EngineResult
from phase_b.flow import turn
from phase_b.flow.b0_auth import mint_test_token
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.steps import FakeNumberCheck, FakeShape, ListTraceSink, MemorySessionStore, Narration
from phase_b.index.s2 import StubLiveLookup
from phase_b.llm.fake_adapter import RecordedLLM
from tests.conftest import FIXTURES
from tests.fixtures import world4a as w4
from tests.fixtures.fake_embed import fake_embed
from tests.fixtures.meta import META
from tests.fixtures.world4b_validate import W

AUD, ISS = "aud_placeholder", "iss_placeholder"
NOW = datetime(2025, 3, 15, 12, 0, tzinfo=timezone.utc)
QUESTION = "What is the total of measure_a by dim_x?"


def auth_env(monkeypatch) -> None:
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", "test-only-audit-hmac-key-placeholder")
    monkeypatch.setenv("PHASE_B_JWT_AUDIENCE", AUD)
    monkeypatch.setenv("PHASE_B_JWT_ISSUER", ISS)


def make_keys() -> SimpleNamespace:
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return SimpleNamespace(
        priv=k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode(),
        pub=k.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode())


@dataclass
class World:
    tenant: str
    version: int
    manifest: dict
    role: str
    view: str
    measure: str
    text_dim: str
    dsn: str

    def ir(self, **kw) -> IRv1:
        return IRv1(**{"view": self.view, "measures": [self.measure], "time": TimeRange(kind="all_time"), **kw})


def make_world(dsn: str, pb_db: str, mutate=None, role: str | None = None) -> World:
    fx = SimpleNamespace(name="alpha", dsn=dsn, model=FIXTURES / "alpha" / "model.yaml", meta=META["alpha"])
    doc = w4.doc_of(fx)
    if mutate:
        mutate(doc)
    pub = w4.publish_doc(fx, pb_db, doc, index=True)
    return World(pub.tenant, pub.version, pub.manifest, role or W["alpha"].all_rows_role, W["alpha"].view,
                 W["alpha"].measure, w4.text_dim_id(fx), dsn)


def token(world: World, keys, role: str | None = None, uid: str = "user_1") -> str:
    return mint_test_token(private_key=keys.priv, tenant_id=world.tenant, user_id=uid,
                           roles=[role or world.role], audience=AUD, issuer=ISS)


def sq(i: int, plans=(), route: str = "data", **kw) -> PlannedSubQuestion:
    plans = list(plans)
    return PlannedSubQuestion(sub_question_id=f"sq_{i}", question_span=f"span_{i}", route=route, query_plans=plans,
                              purposes=["headline_kpi"] * len(plans), **kw)


def plan_script(*sqs: PlannedSubQuestion) -> dict:
    return {"llm_model": "recorded-model", "tool_calls": [],
            "output": PlanOutput(sub_questions=list(sqs), overflow_clauses=[]).model_dump(mode="json")}


class FakeEngine:
    dialect = "postgres"

    async def run(self, ir, user, gctx, today=None):
        columns = [*ir.dimensions, *ir.measures]
        row = tuple(["north"] * len(ir.dimensions) + [10.0] * len(ir.measures))
        return EngineResult([row], columns, "ok", None, "SELECT fake WHERE x = %s", ["p"])


class ChartVisuals:
    """One chart with the values of the card."""
    def build(self, ctx, card, shaped):
        charts = [VisualSpec(kind="bar_h", run_ids=[k], title="t", subtitle="s", measure="m", priority=1,
                             data=VisualData(columns=["v"], rows=[[1]])) for k in shaped]
        return card.model_copy(update={"charts": charts})


class TextNarrate:
    def __init__(self, text: str | None = "The total is shown."):
        self.text = text

    async def narrate(self, ctx, card, runs, shaped, question=""):
        return Narration(text=self.text)


def make_deps(world: World, pb_db: str, public_key: str, script: dict, *, engine=None, **hooks) -> turn.TurnDeps:
    store_connect = lambda: connect.connect_app(pb_db)      # noqa: E731
    return turn.TurnDeps(
        public_key=public_key, store_connect=store_connect, engine=engine or FakeEngine(), llm=RecordedLLM(script),
        embed_fn=fake_embed, live_for=lambda ctx, gctx: StubLiveLookup(), distinct_for=lambda ctx, gctx: None,
        shape=FakeShape(), card_visuals=ChartVisuals(), narrate=TextNarrate(), number_check=FakeNumberCheck(),
        answer=AnswerBuilder(now=lambda: NOW), session=MemorySessionStore(), trace=ListTraceSink(),
        now=lambda: NOW, **hooks)


def ask(deps, tok: str, question: str = QUESTION, session_id: str | None = None):
    return asyncio.run(turn.run_turn(tok, question, session_id, deps=deps))


def resume(deps, tok: str, state_id: str, answer, session_id: str | None = None):
    return asyncio.run(turn.resume_turn(tok, state_id, answer, deps=deps, session_id=session_id))


def with_llm(deps, script: dict):
    return replace(deps, llm=RecordedLLM(script))


def served(pb_db: str, public_key: str, deps) -> TestClient:
    return TestClient(create_app(dbname=pb_db, public_key=public_key, turn_deps=deps, span_exporter=lambda s: None))
