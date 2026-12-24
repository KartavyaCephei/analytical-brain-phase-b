"""The local re-ranker (phase_b/flow/b3_rerank.py): it only orders, only when not everything fits, and it never
fails a turn. A fake scorer; one test runs the real model when it is in the local cache. No database."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

from phase_b import config
from phase_b.config import LIMITS
from phase_b.contracts.pack import ContextPack, Normalized, PackMember
from phase_b.flow import b3_rerank, b3_retrieve, b4_plan, followup, turn
from phase_b.index import policy, rerank
from phase_b.trace import spans
from phase_b.trace.vocabulary import ALL_CODES
from tests.fixtures.companies import load_company

REFUNDS, VALUE, UNITS, RATE = ("order_lines.refunded_total", "order_lines.sales_value", "order_lines.units_sold",
                               "order_lines.refund_rate")


def _ctx(user: str = "all") -> SimpleNamespace:
    co = load_company("shop", None)
    info = policy.get_model(co.model)
    return SimpleNamespace(manifest=co.model, user=co.users[user], session_turns=[],
                           allowed_views=policy.allowed_views(info, co.users[user]))


def _member(mid: str, sources: list[str]) -> PackMember:
    return PackMember(member_id=mid, kind="measure", view="sales", sources=sources)


def _pack(whole: bool = False) -> ContextPack:
    return ContextPack(whole_catalog=whole, members=[
        _member(VALUE, ["vector"]), _member(UNITS, ["fts"]), _member(RATE, ["vector", "exact"]),
        _member(REFUNDS, ["vector", "fts"]), _member("refunds.paid_back", ["hop"])])


def _ids(pack: ContextPack) -> list[str]:
    return [m.member_id for m in pack.members]


class Scorer:
    """Higher score for a text with `favourite` in it; keeps what it was given."""

    def __init__(self, favourite: str = "refunded total"):
        self.favourite, self.calls = favourite, []

    def __call__(self, query: str, docs: list[str]) -> list[float]:
        self.calls.append((query, docs))
        return [1.0 if self.favourite in d else 0.0 for d in docs]


@contextmanager
def limits(**values):
    old = {k: getattr(LIMITS, k) for k in values}
    try:
        for k, v in values.items():
            object.__setattr__(LIMITS, k, v)
        yield
    finally:
        for k, v in old.items():
            object.__setattr__(LIMITS, k, v)


def test_only_the_order_changes_and_an_exact_match_stays_first():
    pack, scorer = _pack(), Scorer()
    out, trace = b3_rerank.apply(pack, "money back", _ctx(), scorer)
    assert _ids(out) == [RATE, REFUNDS, VALUE, UNITS, "refunds.paid_back"]
    assert sorted(out.members, key=lambda m: m.member_id) == sorted(pack.members, key=lambda m: m.member_id)
    assert scorer.calls[0][0] == "money back" and len(scorer.calls[0][1]) == 3      # not the exact hit, not the hop
    assert trace["candidates"] == 3 and "code" not in trace


def test_only_the_candidate_limit_is_scored():
    scorer = Scorer()
    with limits(rerank_candidates=2):
        out, trace = b3_rerank.apply(_pack(), "money back", _ctx(), scorer)
    assert len(scorer.calls[0][1]) == 2 and trace["candidates"] == 2
    assert _ids(out) == [RATE, VALUE, UNITS, REFUNDS, "refunds.paid_back"]


def test_not_called_when_everything_fits():
    pack, scorer = _pack(whole=True), Scorer()
    assert b4_plan.everything_fits(pack, _ctx())
    out, trace = b3_rerank.apply(pack, "money back", _ctx(), scorer)
    assert out is pack and trace is None and scorer.calls == []


def test_a_small_catalog_that_does_not_fit_the_prompt_is_reranked():
    with limits(context_max_tokens=200):
        assert not b4_plan.everything_fits(_pack(whole=True), _ctx())
        scorer = Scorer()
        b3_rerank.apply(_pack(whole=True), "money back", _ctx(), scorer)
    assert len(scorer.calls) == 1


def test_the_new_order_decides_which_definition_fits_the_prompt():
    ctx, pack = _ctx(), _pack()
    pack = pack.model_copy(update={"members": [m for m in pack.members if m.member_id != RATE]})
    ranked, _ = b3_rerank.apply(pack, "money back", ctx, Scorer())

    def defined(p: ContextPack, tokens: int) -> set[str]:
        with limits(context_max_tokens=tokens):
            text = b4_plan._user_prompt("money back", p, ctx)
        body = json.loads(text.split("<context_data>")[1].split("</context_data>")[0])
        return set(body.get("definitions", {})) - {"refunds.paid_back"}            # not a search hit

    tokens = next(t for t in range(100, 4000, 5) if len(defined(pack, t)) == 2 and len(defined(ranked, t)) == 2)
    assert defined(pack, tokens) == {VALUE, UNITS} and defined(ranked, tokens) == {REFUNDS, VALUE}


def test_only_members_the_user_may_see_reach_the_scorer():
    ctx = _ctx("channel_clerk")
    info = policy.get_model(ctx.manifest)
    hidden = sorted(m for m in info.member_views if m not in policy.allowed_members(info, ctx.user))
    assert hidden, "this user must have a hidden member"
    pack = _pack().model_copy(update={"members": [*_pack().members, _member(hidden[0], ["vector"])]})
    scorer = Scorer()
    out, _ = b3_rerank.apply(pack, "money back", ctx, scorer)
    assert sorted(_ids(out)) == sorted(_ids(pack))
    name = hidden[0].split(".", 1)[1]
    assert not any(name in d for _, docs in scorer.calls for d in docs)


def _fails(q, docs):
    raise RuntimeError("secret text of the question")


def _missing(q, docs):
    raise rerank.Unavailable()


def _slow(q, docs):
    time.sleep(0.4)
    return [0.0] * len(docs)


def test_every_failure_keeps_the_order_of_the_search():
    cases = ((_fails, "rerank_failed"), (lambda q, d: [1.0], "rerank_failed"),
             (lambda q, d: [float("nan")] * len(d), "rerank_failed"), (_missing, "rerank_unavailable"),
             (_slow, "rerank_timeout"))
    for scorer, code in cases:
        pack = _pack()
        with limits(rerank_timeout_ms=100):
            out, trace = b3_rerank.apply(pack, "money back", _ctx(), scorer)
        assert out is pack and trace["code"] == code, code
        assert spans.clean_fields(trace)[1] == [] and code in ALL_CODES
    time.sleep(0.5)                                                  # the slow scorer has ended


def test_a_hung_scorer_does_not_stack_calls():
    release, ended = threading.Event(), threading.Event()

    def hung(q, docs):                    # until the test lets it go: a busy computer cannot end it too early
        release.wait(30)
        ended.set()
        return [0.0] * len(docs)

    with limits(rerank_timeout_ms=100):
        b3_rerank.apply(_pack(), "a", _ctx(), hung)
        scorer = Scorer()
        _, trace = b3_rerank.apply(_pack(), "b", _ctx(), scorer)     # the first one still runs
    assert trace["code"] == "rerank_timeout" and scorer.calls == []
    release.set()
    assert ended.wait(30)
    time.sleep(0.5)
    _, trace = b3_rerank.apply(_pack(), "c", _ctx(), scorer)
    assert "code" not in trace


def test_a_failed_load_is_not_tried_again_and_warm_never_raises():
    old = rerank._model, rerank._failed, rerank._create
    tries = []

    def broken():
        tries.append(1)
        raise OSError("no such model")

    try:
        rerank._model, rerank._failed, rerank._create = None, False, broken
        rerank.warm()
        for _ in range(2):
            _, trace = b3_rerank.apply(_pack(), "money back", _ctx(), rerank.score)
            assert trace["code"] == "rerank_unavailable"
        assert tries == [1]
    finally:
        rerank._model, rerank._failed, rerank._create = old


def test_the_turn_uses_the_new_order_and_traces_it():
    seen, traced = {}, []

    async def plan(question, pack, ctx, llm, tools):
        seen["pack"] = pack
        return SimpleNamespace(status="ok", notes={}, error_code=None, plan=None)

    class T:
        ctx = SimpleNamespace(**vars(_ctx()), tenant_id="co_shop", model_version=1)
        deps = SimpleNamespace(embed_fn=None, store_connect=None, llm=None, rerank_fn=Scorer())
        live = None

        async def db(self, fn):
            return _pack()

        async def span(self, step, **fields):
            traced.append((step, fields))

    old = b4_plan.plan, turn.make_tools, turn.recorded
    try:
        b4_plan.plan, turn.make_tools, turn.recorded = plan, lambda *a: [], lambda llm, step: llm
        with searched("whole_when_small"):
            asyncio.run(turn._plan(T(), "money back", {}))
    finally:
        b4_plan.plan, turn.make_tools, turn.recorded = old
    assert _ids(seen["pack"])[:2] == [RATE, REFUNDS]
    fields = dict(traced)["rerank"]
    assert set(fields) == {"ms", "candidates"} and spans.clean_fields(fields)[1] == []
    assert turn.TurnDeps.__dataclass_fields__["rerank_fn"].default is None
    assert b3_retrieve.retrieve       # B3 itself is unchanged


def test_the_real_model_scores_the_fitting_text_higher():
    try:
        rerank.load()
    except rerank.Unavailable:
        print("skipped: the re-ranker model is not in the local cache")
        return
    fit, other = rerank.score("how much money was given back to customers",
                              ["refunded total money returned to the customer", "ward name of the hospital"])
    assert fit > other


# ---------------------------------------------------------------- catalog_mode "always_search"
@contextmanager
def searched(mode: str, vec=(), fts=(), exact=(), content=None):
    """B3 with fixed search results (no database)."""
    from phase_b.index import cards, s2, s3
    old = config.CATALOG_MODE, cards.vector_search, cards.fts_search, cards.exact_search, s2.scan, s3.search, \
        cards.content_hit, cards.short_name_search, cards.fuzzy_search
    try:
        config.CATALOG_MODE = mode
        cards.vector_search = lambda *a: list(vec)
        cards.short_name_search = cards.fuzzy_search = lambda *a: []
        cards.fts_search = lambda *a: [(m, 1.0) for m in fts]
        cards.exact_search = lambda *a: list(exact)
        s2.scan = s3.search = lambda *a: []
        cards.content_hit = lambda *a: bool(fts) if content is None else content
        yield
    finally:
        (config.CATALOG_MODE, cards.vector_search, cards.fts_search, cards.exact_search, s2.scan, s3.search,
         cards.content_hit, cards.short_name_search, cards.fuzzy_search) = old


def _retrieve(**kw) -> ContextPack:
    ctx = _ctx()
    return b3_retrieve.retrieve(None, "co_shop", 1, ctx.manifest, ctx.user,
                                Normalized(text="money back", code_tokens=[], script_ok=True), lambda t: [[0.0] for _ in t], **kw)


HITS = dict(vec=[("products.category_code", 0.9), ("orders.sales_channel", 0.8), (REFUNDS, 0.75)])


def test_the_comparison_mode_sends_a_small_catalog_whole():
    ctx = _ctx()
    allowed = policy.allowed_members(ctx.manifest, ctx.user)
    with searched("whole_when_small", **HITS):
        pack = _retrieve(choose=lambda hits, exact: [])             # not used in this mode
    assert pack.whole_catalog and allowed <= set(_ids(pack)) and "fallback" not in pack.signals


def test_always_search_chooses_the_members_and_adds_by_the_rules():
    seen = []

    def choose(hits, exact):
        seen.append(hits)
        return sorted(hits, key=lambda m: m != REFUNDS)             # the re-ranker puts the measure first

    with limits(search_chosen_max_members=2), searched("always_search", **HITS):
        pack = _retrieve(choose=choose)
    hits = [m for m in pack.members if "vector" in m.sources]
    assert [m.member_id for m in hits] == [REFUNDS, "products.category_code"] and len(seen) == 1
    assert not pack.whole_catalog and "orders.sales_channel" in _ids(pack)  # selected-area expansion
    added = {m.member_id for m in pack.members if m.sources in (["hop"], ["dimension"], ["area"])}
    assert "orders.placed_on" in added and VALUE in added           # default time dimension, measures of the view


def test_an_exact_match_is_taken_beyond_the_limit():
    with limits(search_chosen_max_members=1), searched("always_search", **HITS, exact=[REFUNDS]):
        pack = _retrieve()
    assert REFUNDS in _ids(pack)


def test_a_weak_search_on_a_small_catalog_sends_it_whole_and_says_so():
    ctx = _ctx()
    allowed = policy.allowed_members(ctx.manifest, ctx.user)
    with searched("always_search", vec=[(REFUNDS, 0.1)]):
        pack = _retrieve()
        with limits(small_catalog_max_members=2):
            refused = _retrieve()
    assert pack.whole_catalog and not pack.not_covered and allowed <= set(_ids(pack))
    code = pack.signals["fallback"]
    assert code in ALL_CODES and spans.clean_fields({"code": code})[1] == []
    assert refused.not_covered and refused.reason == "no_matching_member"      # a large catalog: as before


def test_a_hit_on_stop_words_only_does_not_cut_a_small_catalog():
    ctx = _ctx()
    allowed = policy.allowed_members(ctx.manifest, ctx.user)
    with searched("always_search", vec=[(REFUNDS, 0.1)], fts=[VALUE], content=False):
        pack = _retrieve()
    assert pack.whole_catalog and allowed <= set(_ids(pack)) and pack.signals["fallback"]
    with searched("always_search", vec=[(REFUNDS, 0.1)], fts=[VALUE], content=True):
        assert not _retrieve().whole_catalog


def test_the_planner_is_told_to_search_for_a_missing_name():
    assert "Use search_catalog when the context pack has no fitting member." in b4_plan.SYSTEM_PROMPT_TEMPLATE


def test_the_turn_reranks_inside_the_search_in_always_search():
    seen, traced = {}, []

    async def plan(question, pack, ctx, llm, tools):
        seen["pack"] = pack
        return SimpleNamespace(status="ok", notes={}, error_code=None, plan=None)

    class T:
        ctx = SimpleNamespace(**vars(_ctx()), tenant_id="co_shop", model_version=1)
        deps = SimpleNamespace(embed_fn=lambda t: [[0.0] for _ in t], store_connect=None, llm=None, rerank_fn=Scorer())
        live = None

        async def db(self, fn):
            return fn(None)

        async def span(self, step, **fields):
            traced.append((step, fields))

    old = b4_plan.plan, turn.make_tools, turn.recorded
    try:
        b4_plan.plan, turn.make_tools, turn.recorded = plan, lambda *a: [], lambda llm, step: llm
        with limits(search_chosen_max_members=2), searched("always_search", **HITS):
            asyncio.run(turn._plan(T(), "money back", {}))
    finally:
        b4_plan.plan, turn.make_tools, turn.recorded = old
    assert _ids(seen["pack"])[0] == REFUNDS
    assert [s for s, _ in traced].count("rerank") == 1 and len(T.deps.rerank_fn.calls) == 1
    assert all(spans.clean_fields(f)[1] == [] for s, f in traced if s in ("b3", "rerank"))


def test_search_is_the_default():
    import os
    if not os.environ.get("PHASE_B_CATALOG_MODE"):
        assert config.CATALOG_MODE == "always_search"


def test_the_prompt_carries_no_search_numbers():
    pack = _pack().model_copy(update={
        "top_cosine": 0.81, "signals": {"top_cosine": 0.81, "members": {VALUE: {"vector": 1}}},
        "values": [{"dimension_id": "orders.sales_channel", "value": "web", "start": 0, "end": 3}]})
    text = b4_plan._user_prompt("web", pack, _ctx())
    body = json.loads(text.split("<context_data>")[1].split("</context_data>")[0])
    assert {k for m in body["members"] for k in m} == {"member_id", "kind", "view"}
    assert not {"signals", "top_cosine", "whole_catalog", "not_covered", "reason"} & set(body)
    assert body["values"] == [{"dimension_id": "orders.sales_channel", "value": "web"}]
    assert pack.signals and pack.members[0].sources                 # the pack keeps them for code and trace


def test_a_follow_up_keeps_the_members_of_the_plan_it_builds_on():
    """ "and by city?" names neither the measure nor the filter of the question before it."""
    ir = {"view": "sales", "measures": [REFUNDS], "dimensions": [], "time": {"kind": "absolute", "time_dim": "orders.dispatched_on"},
          "filters": [{"member": "orders.sales_channel"}], "compare": None}
    ok = {"route": "data", "status": "ok", "irs": [ir]}
    keep = followup.base_members([{"cards": [ok]}, {"cards": [{**ok, "status": "error", "irs": [{**ir, "measures": [UNITS]}]}]}])
    assert keep == {REFUNDS, "orders.sales_channel", "orders.dispatched_on"}
    with limits(search_chosen_max_members=1), searched("always_search", vec=[("products.category_code", 0.9)]):
        pack = _retrieve(keep=keep | {"loans.not_of_this_model"}, session_ir_active=True)
    kept = {m.member_id for m in pack.members if m.sources == ["session"]}
    assert kept == keep                                             # a member the user may not see never comes in
