"""Task 4 acceptance. Product B3/index/B4 packing, original synthetic corpus, offline models only."""
from __future__ import annotations

import json
import os
import math
import time
from pathlib import Path

import pytest

from phase_b import config
from phase_b.config import LIMITS
from phase_b.flow import b3_retrieve, b3_rerank, b4_plan
from phase_b.flow.b2_normalize import normalize
from phase_b.index import cards, policy, s2, s3
from phase_b.s1.loader import LoadReport
from phase_b.s1.publish import publish
from tests.fixtures.items4_search import corpus, context, model_of

pytestmark = pytest.mark.skipif(os.environ.get("PHASE_B_ITEMS4_MEASURE") != "1",
                                reason="measurement only: set PHASE_B_ITEMS4_MEASURE=1")

FLOORS = {"set1": 172, "set2": 170, "set3": 177, "set4": 125}
LAB_NEW = {"set1": 208, "set2": 193, "set3": 191, "set4": 147}


def test_product_coverage_and_token_report(app_conn, monkeypatch, tmp_path):
    """SRCH-11..14: >=739/790, no set regression; both reranker modes and per-question tokens."""
    # A product feature gate gives a clear failing-test reason before loading any model.
    assert callable(getattr(cards, "short_name_search", None)), "SRCH-2 missing short-name vector search"
    assert callable(getattr(cards, "fuzzy_search", None)), "SRCH-3 missing fuzzy word search"
    from fastembed import TextEmbedding
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    try:
        encoder = TextEmbedding("BAAI/bge-small-en-v1.5", local_files_only=True, threads=4)
        cross = TextCrossEncoder(config.RERANK_MODEL, local_files_only=True)
    except Exception:
        pytest.skip("SRCH-13 measurement unavailable: local embedding/reranker cache is incomplete")
    memo = {}
    def embed(texts):
        missing = list(dict.fromkeys(t for t in texts if t not in memo))
        if missing:
            memo.update(zip(missing, ([float(x) for x in v] for v in encoder.embed(missing))))
        return [memo[t] for t in texts]
    def score(question, texts):
        return [float(s) for s in cross.rerank(question, texts)]
    monkeypatch.setattr(config, "CATALOG_MODE", "always_search")
    monkeypatch.setattr(s2, "scan", lambda *a, **kw: [])
    monkeypatch.setattr(s3, "search", lambda *a, **kw: [])
    import types, sys
    def old_module(name):
        source = Path("tests/fixtures/items4_before") / (name + ".py")
        module = types.ModuleType("_items4_before_" + name)
        sys.modules[module.__name__] = module
        exec(compile(source.read_text(), str(source), "exec"), module.__dict__)
        return module
    old_cards = old_module("cards")
    old_retrieve = old_module("b3_retrieve")
    old_retrieve.cards = old_cards
    old_plan = old_module("b4_plan")
    from tests.fixtures.items4_measure import render_once, cached_definitions, checkpoint
    restored = checkpoint("logs/items4_checkpoint.json") if os.environ.get("PHASE_B_ITEMS4_RESUME") == "1" else {}
    rows = list(restored.values())
    summary = {}
    report = Path("logs/items4_product_retrieval.json")
    report.parent.mkdir(exist_ok=True)
    stream = Path("logs/items4_product_retrieval.jsonl")
    stream.write_text("".join(json.dumps(row) + "\n" for row in rows))
    metadata = {"before_commit": "b08025c", "resumed_records": len(rows),
                "timing_note": "Harness timings; immutable permissions, definitions and index results cached within each corpus.",
                "prompt_tokens": "Full bounded prompt estimate, including hypothetical prompts for B3 refusals."}
    for set_name in ("set1", "set2", "set3", "set4", "set5", "set6"):
        catalog, questions = corpus(set_name)
        ctx = context(model_of(catalog), tenant=f"items4_{set_name}")
        ctx.model_version = publish(app_conn, ctx.tenant_id, LoadReport(model=ctx.manifest, items=[]))
        cards.build_cards(app_conn, ctx.tenant_id, ctx.model_version, ctx.manifest, embed)
        from tests.fixtures.items4_search import PREFIX
        embed([form for q in questions for form in (q["question"], PREFIX + q["question"])])
        allowed = policy.allowed_members(ctx.manifest, ctx.user)
        info = policy.get_model(ctx.manifest)
        member_views = policy.member_views(info, ctx.user)
        summary[set_name] = {}
        with cached_definitions(ctx):
            for mode in ("before", "rerank_off", "rerank_on", "without_fts"):
                mode_rows = []
                for number, q in enumerate(questions):
                    key = set_name, mode, number
                    if key in restored:
                        row = restored[key]
                        assert row["question"] == q["question"], "Checkpoint corpus changed"
                        mode_rows.append(row)
                        continue
                    text, rerank_ms = q["question"], []
                    def choose(order, exact):
                        new, trace = b3_rerank.order(text, ctx, order, exact, score)
                        rerank_ms.append((trace or {}).get("ms", 0))
                        return new
                    started = time.monotonic()
                    retrieve_fn = old_retrieve.retrieve if mode == "before" else b3_retrieve.retrieve
                    planner = old_plan if mode == "before" else b4_plan
                    actual_fts = cards.fts_search
                    if mode == "without_fts":
                        cards.fts_search = lambda *a, **kw: []
                    try:
                        pack = retrieve_fn(app_conn, ctx.tenant_id, ctx.model_version, ctx.manifest, ctx.user,
                                           normalize(text), embed, choose=choose if mode == "rerank_on" else None)
                    finally:
                        cards.fts_search = actual_fts
                    prompt, body = render_once(planner, text, pack, ctx)
                    visible = {m["member_id"] for m in body["members"]}
                    assert visible <= allowed
                    expected = [set(q["needed"]), *map(set, q.get("also_ok", []))] if q["needed"] else []
                    meanings = [set(m) for m in q.get("meanings", [])]
                    found = sum(m <= visible for m in meanings)
                    from phase_b.contracts.plan import PlanOutput, PlannedSubQuestion
                    from phase_b.contracts.ir import IRv1
                    from phase_b.flow import b4_ambiguity
                    measure = next((m for m in q["needed"] if info.kinds.get(m) == "measure"), None)
                    asked = False
                    if measure and not meanings:
                        view = member_views[measure][0]
                        plan = PlanOutput(sub_questions=[PlannedSubQuestion(
                            sub_question_id="sq_1", question_span=text, route="data",
                            query_plans=[IRv1(view=view, measures=[measure])], purposes=["headline_kpi"])])
                        asked = b4_ambiguity.apply(plan, text, ctx).sub_questions[0].route == "clarify"
                    row = {"set": set_name, "question_index": number, "question": text, "mode": mode,
                           "right": any(option <= visible for option in expected) if expected else None,
                           "all_meanings": bool(meanings) and found == len(meanings),
                           "meanings_found": found, "refused": pack.not_covered,
                           "code_ambiguity_asked": asked,
                           "prompt_tokens_estimate": math.ceil(len(prompt) / LIMITS.chars_per_token),
                           "plain_top_cosine": pack.top_cosine,
                           "prefixed_top_cosine": pack.signals.get("prefixed_top_cosine"),
                           "refusal_reason": pack.reason, "rerank_ms": sum(rerank_ms),
                           "elapsed_ms": round(1000 * (time.monotonic() - started), 2)}
                    rows.append(row)
                    mode_rows.append(row)
                    with stream.open("a") as out:
                        out.write(json.dumps(row) + "\n")
                    # Keep a resumable checkpoint independently of pytest's temporary directory.
                    if len(rows) % 50 == 0:
                        Path("logs/items4_checkpoint.json").write_text(json.dumps(rows))
                def truth(row):
                    return questions[row["question_index"]]
                answerable = [r for r in mode_rows if truth(r)["needed"] or truth(r).get("meanings")]
                vague = [r for r in mode_rows if truth(r).get("meanings")]
                short = [r for r in vague if len(cards.content_words(r["question"])) <= 4]
                summary[set_name][mode] = {
                    "right": sum(r["right"] is True for r in mode_rows),
                    "scored": sum(r["right"] is not None for r in mode_rows),
                    "refused_answerable": sum(r["refused"] for r in answerable),
                    "refused_unanswerable": sum(r["refused"] for r in mode_rows if r not in answerable),
                    "vague_questions": len(vague), "all_meanings": sum(r["all_meanings"] for r in vague),
                    "at_least_two_meanings": sum(r["meanings_found"] >= 2 for r in vague),
                    "clear_code_clarifications": sum(r["code_ambiguity_asked"] for r in mode_rows),
                    "short_vague_questions": len(short),
                    "short_all_meanings": sum(r["all_meanings"] for r in short),
                    "short_at_least_two_meanings": sum(r["meanings_found"] >= 2 for r in short),
                    "mean_prompt_tokens_estimate": sum(r["prompt_tokens_estimate"] for r in mode_rows) / len(mode_rows)}
                report.write_text(json.dumps({"metadata": metadata, "summary": summary, "questions": rows}, indent=2))
                Path("logs/items4_checkpoint.json").write_text(json.dumps(rows))
                print(set_name, mode, json.dumps(summary[set_name][mode]), flush=True)
    assert sum(summary[s]["rerank_off"]["scored"] for s in FLOORS) == 790
    assert sum(summary[s]["rerank_off"]["right"] for s in FLOORS) >= 739
    assert all(summary[s]["rerank_off"]["right"] >= max(floor, summary[s]["before"]["right"])
               for s, floor in FLOORS.items())
    # The 0.70 gate itself is not changed by task 4: the new search refuses no more answerable questions than before.
    assert all(summary[s]["rerank_off"]["refused_answerable"] <= summary[s]["before"]["refused_answerable"] for s in summary)
    assert all(r["prompt_tokens_estimate"] > 0 for r in rows)
