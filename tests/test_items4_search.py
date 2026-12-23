"""Task 4 requirement tests. Synthetic data, fake embeddings/planner, disposable store only."""
from __future__ import annotations

import asyncio
import hashlib
import json
from copy import deepcopy
from unittest.mock import Mock

import pytest

from phase_b import config
from phase_b.config import LIMITS
from phase_b.contracts.pack import ContextPack, PackMember
from phase_b.flow import b3_retrieve, b3_rerank, b4_plan, b4_tools
from phase_b.flow.b2_normalize import normalize
from phase_b.index import cards, embed, policy, s2, s3
from phase_b.db import connect
from phase_b.llm.fake_adapter import RecordedLLM
from phase_b.s1.loader import LoadReport
from phase_b.s1.publish import publish
from tests.fixtures import helpers as h
from tests.fixtures.fake_embed import fake_embed
from tests.fixtures.items4_search import PREFIX, ROOT, catalog_of, context, model_of

RANKED = [f"area_{a:02d}.metric_{m:02d}" for a in range(3) for m in range(5)]
TARGET = "area_14.metric_07"


def required(name):
    fn = getattr(cards, name, None)
    assert callable(fn), f"task 4 requires cards.{name}"
    return fn


def ids(pack):
    return {m.member_id for m in pack.members}


@pytest.fixture
def search(monkeypatch):
    ctx = context()
    monkeypatch.setattr(config, "CATALOG_MODE", "always_search")
    monkeypatch.setattr(s2, "scan", lambda *a, **kw: [])
    monkeypatch.setattr(s3, "search", lambda *a, **kw: [])
    monkeypatch.setattr(cards, "vector_search",
                        lambda *a, **kw: [(m, 0.95 - i / 1000) for i, m in enumerate(RANKED)])
    monkeypatch.setattr(cards, "fts_search", lambda *a, **kw: [])
    monkeypatch.setattr(cards, "exact_search", lambda *a, **kw: [])
    monkeypatch.setattr(cards, "short_name_search", lambda *a, **kw: [], raising=False)
    monkeypatch.setattr(cards, "fuzzy_search", lambda *a, **kw: [], raising=False)
    return ctx


def retrieve(ctx, text="compare aggregate changes across business periods", **kwargs):
    return b3_retrieve.retrieve(None, ctx.tenant_id, ctx.model_version, ctx.manifest,
                               ctx.user, normalize(text), fake_embed, **kwargs)


def test_question_gets_prefix_once_but_lexical_text_is_unchanged(search, monkeypatch):
    """SRCH-1: only meaning search gets the model's question prefix."""
    seen, lexical = [], []
    def capture(texts):
        seen.extend(texts)
        return fake_embed(texts)
    monkeypatch.setattr(cards, "fts_search", lambda c, t, v, text, allowed, k: lexical.append(text) or [])
    b3_retrieve.retrieve(None, "items4", 1, search.manifest, search.user,
                        normalize("compare totals"), capture)
    assert seen == [PREFIX + "compare totals", "compare totals"]
    assert lexical == ["compare totals"]


def test_short_name_hits_enter_the_product_pack(search, monkeypatch):
    """SRCH-2, SRCH-3: the second meaning list changes the product pack."""
    monkeypatch.setattr(cards, "short_name_search", lambda *a, **kw: [(TARGET, 0.99)])
    pack = retrieve(search)
    assert TARGET in ids(pack)
    assert not pack.not_covered


def test_strong_fuzzy_hit_enters_pack(search, monkeypatch):
    """SRCH-3: a typo found only by fuzzy search is usable."""
    monkeypatch.setattr(cards, "vector_search", lambda *a, **kw: [])
    monkeypatch.setattr(cards, "fuzzy_search", lambda *a, **kw: [(TARGET, 3.0)])
    pack = retrieve(search, "metirc aggregate changes")
    assert not pack.not_covered
    assert TARGET in ids(pack)


def test_best_three_areas_expand_completely(search):
    """SRCH-4: every allowed member of the best three areas enters the pack."""
    pack = retrieve(search)
    expected = {f"area_{a:02d}.metric_{m:02d}" for a in range(3) for m in range(8)}
    assert expected <= ids(pack)
    assert all(f"area_{a:02d}.date_a" in ids(pack) for a in range(3))


@pytest.mark.parametrize("question,wide", [
    ("what is my total", True),
    ("compare totals across periods", True),
    ("compare totals across periods and business divisions", False)])
def test_breadth_uses_content_words_and_only_measures(search, monkeypatch, question, wide):
    """SRCH-5: <=4 content words get 3 measures from each of 10 further areas."""
    ranking = [f"area_{a:02d}.metric_{m:02d}" for a in range(15) for m in range(3)]
    monkeypatch.setattr(cards, "short_name_search",
                        lambda *a, **kw: [(m, 0.99 - i / 1000) for i, m in enumerate(ranking)])
    pack = retrieve(search, question)
    for area in range(3, 13):
        members = {m for m in ids(pack) if m.startswith(f"area_{area:02d}.metric_")}
        if wide:
            assert len(members) == 3
    if not wide:
        assert all("breadth" not in m.sources for m in pack.members)
    assert not any(m.startswith("area_14.metric_") for m in ids(pack))


def test_member_in_several_areas_can_bring_its_other_area_members(search, monkeypatch):
    """SRCH-4: view membership, not the dataset prefix, defines an area."""
    doc = deepcopy(search.manifest)
    views = h.views(doc)
    shared = "area_00.metric_00"
    views[1]["datasets"].append("area_00")
    views[1]["measures"].append(shared)
    ctx = context(doc)
    monkeypatch.setattr(cards, "vector_search",
                        lambda *a, **kw: [(shared, 0.99), ("area_02.metric_00", 0.98),
                                          ("area_03.metric_00", 0.97)])
    pack = retrieve(ctx)
    # Reviewed multi-area rule: equal top-15 counts use the lexical tie-break.
    assert pack.signals["selected_areas"] == ["area_01", "area_02", "area_03"]
    for name in pack.signals["selected_areas"]:
        view = next(v for v in views if v["name"] == name)
        assert set(view["measures"]) <= ids(pack)


def test_area_directory_contains_only_usable_areas(search):
    """SRCH-6, SRCH-7: hidden areas and names are absent from the quoted directory."""
    ctx = context(role="limited")
    pack = ContextPack(members=[PackMember(member_id="area_00.metric_00", kind="measure",
                                          view="area_00", sources=["exact"])], views=["area_00"])
    body = b4_plan._context_body(pack, ctx)
    assert "areas" in body, "the planner needs the allowed area directory for a second try"
    text = json.dumps(body["areas"])
    assert "area_00" in text
    assert "area_01" not in text and "metric_07" not in text.replace("area_00.metric_07", "")


def test_area_descriptions_do_not_change_first_pass_ranking(search):
    """SRCH-4, GEN-2: descriptions must not vote for first-pass areas."""
    before = retrieve(search)
    # Inject model prose into the raw view document, without modifying a shared contract.
    # Current ViewExt does not have description yet, so use an entity description.
    search.manifest["datasets"][-1]["metrics"][0]["description"] = (
        "compare aggregate changes across business periods " * 30)
    after = retrieve(search)
    assert ids(before) == ids(after)


def test_exact_and_session_members_survive_hostile_reranking(search, monkeypatch):
    """SRCH-9, SRCH-11: ordering cannot discard exact hits or prior-plan members."""
    monkeypatch.setattr(cards, "exact_search", lambda *a, **kw: [TARGET])
    retained = "area_13.metric_07"
    pack = retrieve(search, keep=frozenset({retained}), choose=lambda hits, exact: list(reversed(hits)))
    assert {TARGET, retained} <= ids(pack)
    ranked, _ = b3_rerank.apply(pack, "compare totals", search, lambda q, d: list(range(len(d))))
    assert ranked.members[0].member_id == TARGET
    assert retained in ids(ranked)


def test_revoked_session_member_never_returns(search):
    """SRCH-6, SRCH-9: retained context does not override current rights."""
    ctx = context(role="limited")
    pack = retrieve(ctx, session_ir_active=True, keep=frozenset({TARGET}))
    assert TARGET not in ids(pack)


@pytest.fixture
def indexed(app_conn):
    ctx = context()
    ctx.model_version = publish(app_conn, ctx.tenant_id, LoadReport(model=ctx.manifest, items=[]))
    cards.build_cards(app_conn, ctx.tenant_id, ctx.model_version, ctx.manifest, fake_embed)
    return ctx


def test_build_stores_individual_short_names_without_query_prefix(app_conn):
    """SRCH-1, SRCH-2: names, labels and synonyms get their own stored vectors."""
    ctx = context()
    version = publish(app_conn, ctx.tenant_id, LoadReport(model=ctx.manifest, items=[]))
    seen = []
    def capture(texts):
        seen.extend(texts)
        return fake_embed(texts)
    cards.build_cards(app_conn, ctx.tenant_id, version, ctx.manifest, capture)
    assert {"metric_00", "Metric 00 of area 00", "alias 00 00"} <= set(seen)
    assert all(not t.startswith(PREFIX) for t in seen)


def test_best_short_name_counts_once_per_member(indexed, app_conn):
    """SRCH-2: several matching synonyms never produce duplicate member hits."""
    fn = required("short_name_search")
    allowed = policy.allowed_members(indexed.manifest, indexed.user)
    qvec = fake_embed([PREFIX + "alias 00 00"])[0]
    hits = fn(app_conn, indexed.tenant_id, indexed.model_version, qvec, allowed, 20)
    assert len({mid for mid, _ in hits}) == len(hits)
    assert hits[0][0] == "area_00.metric_00"


@pytest.mark.parametrize("name", ["short_name_search", "fuzzy_search"])
def test_new_sql_searches_filter_before_limit(indexed, app_conn, name):
    """SRCH-6: hidden candidates cannot use the limit before the policy filter."""
    fn = required(name)
    allowed = {"area_00.metric_00"}
    statements = []
    class SpyConnection:
        def __getattr__(self, attr):
            return getattr(app_conn, attr)
        def execute(self, sql, params=None):
            statements.append(str(sql).lower())
            return app_conn.execute(sql, params)
    query = fake_embed([PREFIX + "metric"])[0] if name == "short_name_search" else "metri"
    hits = fn(SpyConnection(), indexed.tenant_id, indexed.model_version, query, allowed, 1)
    assert hits and {mid for mid, _ in hits} <= allowed
    searches = [s for s in statements if "limit" in s and "select" in s]
    assert searches
    assert all("where" in s and "any(" in s and s.index("where") < s.index("limit")
               for s in searches)


def test_persisted_names_are_scoped_to_tenant_and_version(indexed, app_conn):
    """SRCH-2, SRCH-6: another version or tenant cannot return a term."""
    fn = required("short_name_search")
    qvec = fake_embed([PREFIX + "alias 00 00"])[0]
    allowed = {"area_00.metric_00"}
    assert fn(app_conn, indexed.tenant_id, indexed.model_version + 1, qvec, allowed, 20) == []
    assert fn(app_conn, "different_synthetic_tenant", indexed.model_version, qvec, allowed, 20) == []


def test_old_published_version_with_no_name_vectors_still_answers(app_conn, monkeypatch):
    """SRCH-10, GEN-1: existing full-card vectors suffice when term rows are absent."""
    ctx = context()
    ctx.model_version = publish(app_conn, ctx.tenant_id, LoadReport(model=ctx.manifest, items=[]))
    # Seed exactly the pre-task index format, without using the new index builder.
    from phase_b.index.scope import vec_text
    row = next(r for r in cards.card_rows(policy.get_model(ctx.manifest))
               if r["member_id"] == "area_00.metric_00")
    with connect.tenant_scope(app_conn, ctx.tenant_id):
        app_conn.execute("INSERT INTO phase_b.member_cards "
                         "(tenant_id, model_version, member_id, card_text, embedding, kind, name, view_name) "
                         "VALUES (%s,%s,%s,%s,%s::vector,%s,%s,%s)",
                         (ctx.tenant_id, ctx.model_version, row["member_id"], row["card_text"],
                          vec_text(fake_embed(["metric"])[0]), "measure", "metric_00", "area_00"))
    monkeypatch.setattr(s2, "scan", lambda *a, **kw: [])
    monkeypatch.setattr(s3, "search", lambda *a, **kw: [])
    pack = b3_retrieve.retrieve(app_conn, ctx.tenant_id, ctx.model_version, ctx.manifest,
                               ctx.user, normalize("metric_00"), fake_embed)
    assert not pack.not_covered
    assert "area_00.metric_00" in ids(pack)


def area_tool(ctx, pb_db):
    tools = b4_tools.make_tools(lambda: connect.connect_app(pb_db), ctx, s2.StubLiveLookup(), fake_embed)
    tool = next((t for t in tools if t.name == "get_area_members"), None)
    assert tool is not None, "SRCH-8 requires the bounded area expansion tool"
    return tool


def test_area_second_try_is_once_and_has_definitions(indexed, pb_db):
    """SRCH-8: one request may fetch at most two areas; the next request is refused."""
    tool = area_tool(indexed, pb_db)
    result = tool.handler({"areas": ["area_10", "area_11"]})
    expected = {f"area_{a}.metric_{m:02d}" for a in ("10", "11") for m in range(8)}
    assert expected <= {m["member_id"] for m in result["members"]}
    assert all("definition" in m for m in result["members"] if m["member_id"] in expected)
    assert "error" in tool.handler({"areas": ["area_12"]})


@pytest.mark.parametrize("areas", [[], ["area_00", "area_01", "area_02"], ["unknown"], ["area_14"]])
def test_invalid_or_hidden_area_request_has_neutral_refusal(pb_db, areas):
    """SRCH-6, SRCH-8: unknown and hidden requests cannot expose catalog existence."""
    ctx = context(role="limited")
    result = area_tool(ctx, pb_db).handler({"areas": areas})
    assert "error" in result
    assert result == area_tool(ctx, pb_db).handler({"areas": ["unknown"]})


def test_area_tool_is_used_by_fake_planner(indexed, pb_db):
    """SRCH-7, SRCH-8, GEN-2: fake planner uses a directory then reads an allowed area."""
    tool = area_tool(indexed, pb_db)
    raw = {"sub_questions": [{"sub_question_id": "sq_1", "question_span": "compare totals",
                              "route": "data",
                              "query_plans": [{"view": "area_10", "measures": ["area_10.metric_00"]}],
                              "purposes": ["headline_kpi"]}]}
    llm = RecordedLLM({"tool_calls": [{"name": tool.name, "args": {"areas": ["area_10"]}}],
                       "output": raw, "input_tokens": 50, "output_tokens": 20})
    result = asyncio.run(b4_plan.plan("compare totals", ContextPack(), indexed, llm, [tool]))
    assert result.status == "ok"
    assert result.llm.input_tokens == 50 and result.llm.output_tokens == 20
    assert len(llm.seen_tool_outputs) == 1 and "area_10.metric_00" in llm.seen_tool_outputs[0]


def test_context_limit_holds_after_area_expansion(search):
    """SRCH-9: initial and expanded member lists share the existing context size bound."""
    pack = ContextPack(members=[PackMember(member_id=m, kind="measure", view=m.split(".")[0],
                                          sources=["area"]) for m in policy.get_model(search.manifest).kinds
                                if ".metric_" in m])
    body = b4_plan._context_body(pack, search)
    b4_plan._add_members(body, pack, search)
    from phase_b.llm.tools import quote_tool_output
    assert len(quote_tool_output(body)) <= LIMITS.context_max_tokens * LIMITS.chars_per_token


def test_corpus_is_unchanged_and_acceptance_has_790_questions():
    """SRCH-12, SRCH-14: hashes pin all six original synthetic sets."""
    manifest = json.loads((ROOT / "manifest.json").read_text())
    count = 0
    for name, files in manifest.items():
        for filename in ("catalog.json", "questions.json"):
            raw = (ROOT / name / filename).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == files[filename]["sha256"]
        questions = json.loads((ROOT / name / "questions.json").read_text(encoding="utf-8"))
        if name in {"set1", "set2", "set3", "set4"}:
            count += sum(bool(q["needed"]) for q in questions)
    assert count == 790



def test_s3_keeps_plain_vector_and_both_meaning_lists_use_prefix(search, monkeypatch):
    """SRCH-1: one embedding batch supplies prefixed meaning and plain S3/gate vectors."""
    expected = fake_embed([PREFIX + "compare totals", "compare totals"])
    seen = {"vector": [], "names": [], "s3": []}
    def vector(c, t, v, q, allowed, k):
        seen["vector"].append(q)
        assert k == 60
        return [(RANKED[0], 0.9)]
    def names(c, t, v, q, allowed, k):
        seen["names"].append(q)
        assert k >= 60
        return []
    monkeypatch.setattr(cards, "vector_search", vector)
    monkeypatch.setattr(cards, "short_name_search", names)
    monkeypatch.setattr(s3, "search", lambda c,t,v,q,*a: seen["s3"].append(q) or [])
    retrieve(search, "compare totals")
    assert seen["vector"] == [expected[0], expected[1]]
    assert seen["names"] == [expected[0]]
    assert seen["s3"] == [expected[1]]


def test_weak_fuzzy_hit_alone_does_not_disable_plain_cosine_gate(search, monkeypatch):
    """SRCH-3: one fuzzy word is not sufficient evidence for a large-catalog answer."""
    monkeypatch.setattr(cards, "vector_search", lambda *a, **kw: [(RANKED[0], 0.2)])
    monkeypatch.setattr(cards, "fuzzy_search", lambda *a, **kw: [(TARGET, 1.0)])
    pack = retrieve(search, "unrelated metirc question")
    assert pack.not_covered and pack.reason == "no_matching_member"


def test_area_choice_is_before_reranking(search):
    """SRCH-4: the reranker orders members but never changes the winning areas."""
    before = retrieve(search)
    after = retrieve(search, choose=lambda hits, exact: list(reversed(hits)))
    assert set(before.views) == set(after.views)
    assert ids(before) == ids(after)


def test_blocked_member_inside_allowed_area_is_never_disclosed(search, pb_db):
    """SRCH-6: area directory, breadth and second try all omit an internal column block."""
    doc = deepcopy(search.manifest)
    h.tenant(doc)["roles"][1]["column_blocks"] = ["area_00.metric_07"]
    ctx = context(doc, role="limited")
    pack = retrieve(ctx, "total", session_ir_active=True)
    assert "area_00.metric_07" not in ids(pack)
    body = b4_plan._context_body(pack, ctx)
    assert "area_00.metric_07" not in json.dumps(body)
    result = area_tool(ctx, pb_db).handler({"areas": ["area_00"]})
    assert "area_00.metric_07" not in json.dumps(result)


def test_second_try_respects_token_budget_and_reports_truncation(indexed, pb_db, monkeypatch):
    """SRCH-8: a cut tool result is honest and keeps joined-rank order."""
    from dataclasses import replace
    monkeypatch.setattr(b4_tools, "LIMITS", replace(LIMITS, context_max_tokens=250))
    result = area_tool(indexed, pb_db).handler({"areas": ["area_00", "area_01"]})
    assert result["truncated"] is True
    assert len(json.dumps(result)) <= 250 * LIMITS.chars_per_token
    assert result["members"]


def test_catalog_tool_finds_typing_error(indexed, pb_db):
    """SRCH-3, SRCH-8: planner lookup uses the same fuzzy and meaning lists as B3."""
    tools = b4_tools.make_tools(lambda: connect.connect_app(pb_db), indexed, s2.StubLiveLookup(), fake_embed)
    result = next(t for t in tools if t.name == "search_catalog").handler({"text": "metri"})
    assert result["members"]


def test_short_name_table_forces_rls_and_plain_sql_isolates_tenants(indexed, app_conn, admin_conn):
    """SRCH-6: isolation must hold even without the helper WHERE clause."""
    row = admin_conn.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                             "WHERE oid=to_regclass('phase_b.member_name_vectors')").fetchone()
    assert row == (True, True)
    app_conn.commit()
    assert app_conn.execute("SELECT member_id FROM phase_b.member_name_vectors").fetchall() == []
    app_conn.commit()
    with connect.tenant_scope(app_conn, "different_synthetic_tenant"):
        assert app_conn.execute("SELECT member_id FROM phase_b.member_name_vectors").fetchall() == []
    with connect.tenant_scope(app_conn, indexed.tenant_id):
        assert app_conn.execute("SELECT member_id FROM phase_b.member_name_vectors").fetchone()


def test_measurement_renders_the_actual_product_prompt_once():
    """SRCH-13: optimize bookkeeping without changing the prompt used for coverage."""
    from types import SimpleNamespace
    from tests.fixtures.items4_measure import render_once
    calls = []
    prompt = '<question>"q"</question><context_data>{"members":[]}</context_data>'
    planner = SimpleNamespace(_user_prompt=lambda *a: calls.append(a) or prompt)
    actual, body = render_once(planner, "q", None, None)
    assert actual == prompt and body == {"members": []} and len(calls) == 1


def test_measurement_metadata_cache_is_scoped_and_preserves_definitions(search):
    """SRCH-6, SRCH-13: metadata cache never crosses users or changes definition text."""
    from tests.fixtures.items4_measure import cached_definitions
    info = policy.get_model(search.manifest)
    gold = b4_tools.definition(info, RANKED[0], search.user)
    original = b4_tools.definition
    with cached_definitions(search):
        assert b4_tools.definition(info, RANKED[0], search.user) == gold
        assert b4_tools.definition(info, RANKED[0], search.user) == gold
        limited = context(role="limited")
        assert b4_tools.definition(info, RANKED[0], limited.user) == original(info, RANKED[0], limited.user)
    assert b4_tools.definition is original



def test_measurement_query_cache_preserves_scope_inputs_and_return_values(search, monkeypatch):
    """SRCH-6, SRCH-13: query reuse never merges tenant/version/allowed sets or mutable returns."""
    from tests.fixtures.items4_measure import cached_definitions
    calls = []
    def original(conn, tenant, version, text, allowed, k):
        calls.append((tenant, version, text, allowed, k))
        return [("area_00.metric_00", 1.0)]
    monkeypatch.setattr(cards, "fts_search", original)
    with cached_definitions(search):
        args = (None, "items4", 1, "metric", {"area_00.metric_00"}, 60)
        first = cards.fts_search(*args)
        first.clear()
        assert cards.fts_search(*args) == [("area_00.metric_00", 1.0)]
        assert len(calls) == 1
        cards.fts_search(None, "other", 1, "metric", {"area_00.metric_00"}, 60)
        cards.fts_search(None, "items4", 2, "metric", {"area_00.metric_00"}, 60)
        cards.fts_search(None, "items4", 1, "metric", {"area_00.metric_01"}, 60)
        assert len(calls) == 4
    assert cards.fts_search is original
