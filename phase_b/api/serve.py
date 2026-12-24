"""The served API: the real TurnDeps and the app (v1.0 item 1).

    app = build_app(engine=engine, llm=llm)        # engine: a CubeEngine with the published models registered

What comes from configuration (names only; no .env file is read here, no value is printed):
- the store database: `dbname` (default config.DEV_DB), opened with the app role (connect.connect_app);
- the token key: `public_key` or PHASE_B_JWT_PUBLIC_KEY (config.JWT_PUBLIC_KEY). Audience, issuer and the audit
  HMAC key are read by B0 at each request (PHASE_B_JWT_AUDIENCE, PHASE_B_JWT_ISSUER, PHASE_B_AUDIT_HMAC_KEY).
What the caller gives: the engine (its warehouse runner and gateway are built by the caller, on the gateway path)
and the LLM adapter. Everything else is the real step: 4d/4e (real_steps), B14 AnswerBuilder, S4 session store,
the DB trace sink, the Cube live lookup.

distinct_values: `distinct_for` if given; else phase_b.index.distinct (v1.0 item 4) on the turn's model, through
`distinct_gateway` or else the engine's loop-aware gateway (step 15 checks filter values with it); else a source that
refuses every fetch (the distinct_values card fails, other cards run)."""
from __future__ import annotations

import threading
from typing import Callable

from fastapi import FastAPI

from phase_b import config
from phase_b.api.app import create_app
from phase_b.db import connect
from phase_b.db.conversations import DbConversationStore
from phase_b.flow.access import ModelAccess
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.evidence import TurnEvidence
from phase_b.flow.progress import StreamProgress
from phase_b.flow.real_steps import real_steps
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.flow.step_narrate import TurnSummarizer
from phase_b.flow.turn import TurnDeps
from phase_b.index import rerank
from phase_b.trace.spans import DbTraceSink

PUBLIC_KEY_ENV = "PHASE_B_JWT_PUBLIC_KEY"


class DistinctSourceNotWired(RuntimeError):
    """No distinct-values source is wired (no gateway given, or phase_b.index.distinct is missing)."""


class _UnwiredDistinct:
    def fetch(self, **kw):
        raise DistinctSourceNotWired("distinct_values source not wired")


def default_distinct_for(gateway, dialect: str) -> Callable:
    """HOOK (v1.0 item 4): the real distinct-values source, through the gateway. Built per turn with the turn's
    published model (ctx.manifest). `gateway` must be loop-aware like the engine's (an object with
    `async run(sql, params, ctx)` that is safe on every turn's event loop, e.g. engine.LoopGateways).
    No gateway, or no phase_b.index.distinct: a source that refuses every fetch."""
    if gateway is None:
        return lambda ctx, gctx: _UnwiredDistinct()
    try:
        from phase_b.index import distinct
    except ImportError:
        return lambda ctx, gctx: _UnwiredDistinct()

    def make(ctx, gctx):
        return distinct.distinct_for(gateway, ctx.manifest, dialect=dialect)(ctx, gctx)
    return make


def build_turn_deps(*, dbname: str, public_key: str, engine, llm, embed_fn: Callable | None = None,
                    distinct_for: Callable | None = None, distinct_gateway=None,
                    trace_exporter: Callable[[dict], None] | None = None) -> TurnDeps:
    """The real TurnDeps of the served app. `store_connect` opens the app role on `dbname` only."""
    from phase_b.engine.cube.live_lookup import live_for     # Cube client import: only when building

    if embed_fn is None:
        from phase_b.index import embed                       # the model loads on first use
        embed_fn = embed.embed
    store_connect = lambda: connect.connect_app(dbname)       # noqa: E731
    trace = DbTraceSink(store_connect, exporter=trace_exporter)
    steps = real_steps(engine=engine, llm=llm, store_connect=store_connect)
    access = ModelAccess()
    return TurnDeps(
        public_key=public_key, store_connect=store_connect, engine=engine, llm=llm, embed_fn=embed_fn,
        live_for=live_for(engine), distinct_for=distinct_for or default_distinct_for(
            distinct_gateway or getattr(engine, "_gateway", None), engine.dialect),
        **steps,
        answer=AnswerBuilder(summarize=TurnSummarizer(llm), number_check=steps["number_check"]),
        session=SessionStoreImpl(store_connect, trace=trace), trace=trace,
        rerank_fn=rerank.score if config.RERANK_ENABLED else None,
        progress=StreamProgress(), evidence=TurnEvidence(),
        conversations=DbConversationStore(store_connect, access), access=access)


def build_app(*, engine, llm, embed_fn: Callable | None = None, dbname: str | None = None,
              public_key: str | None = None, distinct_for: Callable | None = None, distinct_gateway=None,
              span_exporter: Callable[[dict], None] | None = None) -> FastAPI:
    """The served app (real run_turn / resume_turn). Fails loudly, naming the variable only, when the key is missing."""
    key = public_key or config.JWT_PUBLIC_KEY
    if not key:
        raise RuntimeError(f"{PUBLIC_KEY_ENV} is not set")
    db = dbname or config.DEV_DB
    deps = build_turn_deps(dbname=db, public_key=key, engine=engine, llm=llm, embed_fn=embed_fn,
                           distinct_for=distinct_for, distinct_gateway=distinct_gateway)
    if embed_fn is None and config.RERANK_ENABLED:            # real service only: load before the first question
        threading.Thread(target=rerank.warm, daemon=True, name="rerank-warm").start()
    return create_app(dbname=db, public_key=key, turn_deps=deps, span_exporter=span_exporter)
