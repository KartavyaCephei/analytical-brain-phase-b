"""Onboarding items, block D, first delivery of the lead: the shared contract of business rules and benchmarks (SHR-1,
SHR-2, SHR-3, SHR-5, SHR-6), the capability table (D.6) and the shared files (D.8). No warehouse and no LLM. Two Cube
processes only compile: Cube never reaches a database. Synthetic fixtures only."""
from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import nullcontext
from datetime import date

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import BenchmarkUse, Compare, Filter, Having, IRv1, Rank, RuleUse, Share, TimeRange
from phase_b.contracts.plan import CrossFactCombine, FollowUpEdit
from phase_b.contracts.s1_ext import Benchmark
from phase_b.engine import capabilities as cap
from phase_b.engine import rls
from phase_b.engine.cube import translate
from phase_b.engine.cube.client import CubeClient
from phase_b.engine.cube.engine import CubeEngine, EngineRefusal
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import b4_plan, benchmarks, followup
from phase_b.flow import b7_validate as b7
from phase_b.s1 import benchmark_checks, item_checks, rule_checks
from tests.fixtures import world4b_validate as w
from tests.step3b_common import ctx, doc, user
from tests.test_items_gates import _bench_doc, _blocking, _card, _entity, _ir, _rule_doc
from tests.test_v1_b4_lookup_units import _dummy_ctx
from tests.test_v1_engine import FakeProcess

ACTIVE = [RuleUse(name="active customers")]
MD, EK, STOCK = "flows_b.measure_d", "flows_b.entity_key", "snap_b.measure_h"
YEAR = TimeRange(kind="absolute", start=date(2024, 1, 1), end=date(2025, 1, 1))


@pytest.fixture(autouse=True)
def audit(monkeypatch):
    monkeypatch.setattr(b7.connect, "tenant_scope", lambda *a: nullcontext())
    monkeypatch.setattr(b7.security_audit, "write_event", lambda *a: None)


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


def _validate(doc_: dict, name: str, sq, role: str | None = None, question: str | None = None):
    return b7.validate(None, w.ctx_of(doc_, role or w.W[name].all_rows_role), sq, turn_id="turn_items",
                       question=question, spans=(sq.question_span,))


# ================================================================ SHR-1: nothing changes without the new fields
OLD_IRS = {
    "plain": dict(view="view_b", measures=[MD], dimensions=[EK], time=YEAR),
    "trend": dict(view="view_b", measures=[MD], time_grain="month", time=YEAR),
    "rank": dict(view="view_b", measures=[MD], dimensions=[EK], time=YEAR, rank=Rank(by=MD, n=3)),
    "share": dict(view="view_b", measures=[MD], dimensions=[EK], time=YEAR, share=Share(measure=MD, by=EK)),
    "having": dict(view="view_b", measures=[MD], dimensions=[EK], time=YEAR,
                   having=[Having(measure=MD, op="gt", values=[1.5])], limit=7),
    "stock": dict(view="view_d", measures=[STOCK], dimensions=["snap_b.entity_key"], time=YEAR, limit=5),
}
# sha256 of the Cube queries of OLD_IRS, written with the code before this block
OLD_QUERIES = "11d70014dc03c66a978f0b885b807b7e1d4f13637e489a204dece46a4b41a328"


def _query_sent(ir: IRv1, warehouse: str) -> dict:
    process = FakeProcess()
    process.engine = warehouse
    engine = CubeEngine(process, lambda: None)
    engine.register("t1", 1, doc("beta"))
    sent = []
    engine._proc.token = lambda claims: "t"
    engine.client.post = lambda path, body, token: sent.append(body["query"]) or (400, {"error": "stop"})
    with pytest.raises(EngineRefusal):
        engine.compile(ir, user("t1", "role_b2"), ctx("t1"), today=date(2025, 3, 1))
    return sent[0]


def test_a_question_without_the_new_fields_sends_the_same_cube_query():
    """SHR-1. The SQL is Cube's text of this query, so it is the same too."""
    sent = [_query_sent(IRv1(**ir), warehouse) for warehouse in ("postgres", "mssql") for ir in OLD_IRS.values()]
    assert hashlib.sha256(json.dumps(sent, sort_keys=True).encode()).hexdigest() == OLD_QUERIES


def test_a_stored_question_of_before_loads():
    """SHR-1."""
    stored = {"ir_version": "1", "view": "view_b", "measures": [MD], "time": {"kind": "all_time"}}
    ir = IRv1.model_validate(stored)
    assert (ir.rules, ir.benchmark) == ([], None)
    assert cap.operations_of(ir, None) == {"ir_version", "ir_version:1", "view", "measures", "time"}


# ================================================================ the fields (SHR-3: only names)
def test_the_new_fields_hold_names_only():
    """SHR-3."""
    assert set(RuleUse.model_fields) == {"name", "keep"} and RuleUse(name="x").keep == "yes"
    assert set(BenchmarkUse.model_fields) == {"kind", "asked", "name"}
    assert BenchmarkUse().model_dump() == {"kind": "benchmark", "asked": "any", "name": None}


@pytest.mark.parametrize("fields", [
    {"op": "set_rule", "rule": RuleUse(name="x")}, {"op": "remove_rule"},
    {"op": "set_benchmark", "benchmark": BenchmarkUse(asked="target")},
], ids=lambda f: f["op"])
def test_the_new_follow_up_edits(fields):
    """SHR-3 SHR-7. The edits load. A rule and a benchmark can be set; a rule that is not there cannot be removed."""
    edit = FollowUpEdit(**fields)
    if edit.op == "set_rule":
        assert followup.apply_edits(IRv1(view="view_b", measures=[MD]), [edit]).rules == [edit.rule]
        return
    if edit.op == "set_benchmark":
        assert followup.apply_edits(IRv1(view="view_b", measures=[MD]), [edit]).benchmark == edit.benchmark
        return
    with pytest.raises(followup.EditRefused):
        followup.apply_edits(IRv1(view="view_b", measures=[MD]), [edit])


@pytest.mark.parametrize("fields", [
    {"op": "set_rule"}, {"op": "set_benchmark"}, {"op": "remove_rule", "rule": RuleUse(name="x")},
    {"op": "set_rule", "rule": RuleUse(name="x"), "measure": MD}, {"op": "set_period", "time": YEAR,
                                                                   "benchmark": BenchmarkUse()},
])
def test_a_follow_up_edit_takes_exactly_its_own_fields(fields):
    """SHR-3."""
    with pytest.raises(ValueError):
        FollowUpEdit(**fields)


# ================================================================ SHR-2, D.6: the table
def test_the_rows_of_the_table():
    """SHR-2."""
    other, rank, share = cap.BENCHMARK_WITH_OTHER_PARTS, frozenset({"benchmark", "rank"}), {"benchmark", "share"}
    assert cap.TABLE["rules"] == cap._all(cap.BUILT)
    assert cap.TABLE["benchmark"] == {**cap._all(other), "single": cap.BUILT}
    assert cap.TABLE["rules:several"] == cap._all("rule_only_one")
    assert cap.CONFLICTS[frozenset({"rules", "share"})] == cap._all("rule_with_share")
    assert cap.CONFLICTS[rank] == cap.CONFLICTS[frozenset(share)] == cap._all(other)


@pytest.mark.parametrize("part, code", [
    (dict(rules=ACTIVE), "deferred_feature"), (dict(benchmark=BenchmarkUse()), "benchmark_with_other_parts"),
    (dict(rules=ACTIVE * 2), "rule_only_one"),
], ids=["rule", "benchmark", "two_rules"])
def test_the_engine_never_drops_a_rule_or_a_benchmark(part, code):
    """SHR-2 BEN-9: also without B7, a rule that is refused and a benchmark across compared plans send no
    query. One plan with a benchmark runs its number (the flow makes the comparison): the query of the plan without it."""
    from phase_b.engine.crossview import run_crossview
    engine = CubeEngine(FakeProcess(), lambda: None)
    engine.register("t1", 1, doc("beta"))
    ir = IRv1(view="view_b", measures=[MD], time=YEAR, **part)
    if "benchmark" in part:
        plain = IRv1(view="view_b", measures=[MD], time=YEAR)
        assert _query_sent(ir, "postgres") == _query_sent(plain, "postgres")
    else:
        res = asyncio.run(engine.run(ir, user("t1", "role_b2"), ctx("t1")))
        assert (res.status, res.error_code, res.rows) == ("not_covered", code, [])
    both = asyncio.run(run_crossview(engine, [ir, ir], CrossFactCombine(side_indices=[0, 1]), user("t1", "role_b2"),
                                     ctx("t1"), card=True))
    assert (both.status, both.statements) == ("not_covered", 0)
    assert both.error_code == code
    assert engine.client.requests == []


NEW_CODES = ("value_meaning_order", "rule_period_not_complete", "rule_measure_not_counted",
             "rule_count_measure_missing", "rule_not_in_area", "rule_not_used", "rule_only_one", "rule_with_share",
             "rule_too_many_rows", "benchmark_kind_not_supported", "benchmark_not_used", "benchmark_with_other_parts")


def test_every_new_code_has_its_sentence_and_its_full_text():
    """D.6, D.2 to D.4. SENTENCES: one general sentence. USER_TEXTS: the text of the spec, with places for names."""
    assert set(cap.USER_TEXTS) == set(NEW_CODES) <= set(cap.SENTENCES)
    assert cap.user_text("rule_period_not_complete", rule="active customers", period="month") == (
        'The rule "active customers" is counted per month. Ask for one complete month, or ask for the numbers by month.')
    assert cap.user_text("rule_too_many_rows", entity="Customer") == (
        "There are too many Customer in this period to calculate the rule safely.")


def test_the_planner_prompt_does_not_change_until_the_parts_are_built():
    """D.6 GEN-1: a model without rules and benchmarks gives the same prompt."""
    new = ("rule_only_one", "rule_with_share", "benchmark_with_other_parts")
    texts = [cap.REFUSALS[c].planner for c in new]
    prompt = b4_plan._system_prompt(_dummy_ctx())
    assert all(texts) and not any(t in prompt for t in texts) and not set(new) & set(cap.refused_codes())
    both = frozenset({"rules", "benchmark"})
    assert set(new) <= set(cap.refused_codes(both)) and all(t in cap.prompt_rules(both) for t in texts)
    assert texts[0] in cap.prompt_rules(frozenset({"rules"})) and texts[2] not in cap.prompt_rules(frozenset({"rules"}))


# ================================================================ B7: refused with the present codes
@pytest.mark.parametrize("written", ["active customers", "Active  CUSTOMERS "])
def test_a_plan_with_a_rule_passes(name, written):
    """SHR-2 SHR-6: rules are built. The text of the question does not name the rule."""
    r = _validate(_rule_doc(name), name, _card(name, rules=[RuleUse(name=written)]))
    assert (r.status, r.code) == ("ok", None)


def test_a_measure_with_the_words_of_the_rule_does_not_hide_the_field(name):
    """SHR-2: the exception of GAT-2 is for the text of the question only; a rule in the plan is always checked."""
    doc_ = _rule_doc(name)
    ds, met = w.W[name].measure.split(".")
    w.h.metric(doc_, ds, met)["display_name"] = "Active customers"
    role = _blocking(doc_, _entity(name))
    assert _validate(doc_, name, _card(name, rules=ACTIVE), role=role).code == "deferred_feature"


def test_an_unknown_and_a_hidden_rule_give_the_same_answer(name):
    """SHR-5 GEN-6."""
    unknown = _validate(w.doc_of(name), name, _card(name, rules=ACTIVE))
    doc_ = _rule_doc(name)
    hidden = _validate(doc_, name, _card(name, rules=ACTIVE), role=_blocking(doc_, _entity(name)))
    assert unknown == hidden
    assert (unknown.code, unknown.notice) == ("deferred_feature", "This question is not supported yet.")


def test_a_plan_with_a_benchmark_is_not_refused_without_a_usable_one(name):
    """SHR-2 SHR-5 BEN-6 BEN-10 BEN-33: visible, hidden, unknown and none defined are no refusal. A hidden and an
    unknown name are chosen like none at all, so the card says the same (BEN-T2)."""
    doc_ = _bench_doc(name)
    role = _blocking(doc_, w.W[name].measure_2)
    cases = ((doc_, "annual plan figure", None), (doc_, "annual plan figure", role), (doc_, "other", None),
             (w.doc_of(name), None, None))
    results = [_validate(d, name, _card(name, benchmark=BenchmarkUse(name=n)), role=r) for d, n, r in cases]
    assert {(r.status, r.code, r.notice) for r in results} == {("ok", None, None)}
    assert results[1] == results[2]
    chosen = []
    for d, n, r in cases:
        info = w.policy.get_model(d)
        who = w.ctx_of(d, r or w.W[name].all_rows_role).user
        chosen.append(benchmarks.choose(info, who, w.W[name].measure, BenchmarkUse(name=n)))
    assert chosen[0].name == "annual plan figure" and chosen[1:] == [None, None, None]


# ================================================================ BEN-7 to BEN-9 in B7, once benchmarks are built
@pytest.fixture
def built(monkeypatch):
    monkeypatch.setitem(cap.DECLARATIONS, "measure.benchmarks", None)


OTHER_PARTS = {
    "two_measures": lambda x: dict(measures=[x.measure, x.measure_2]),
    "compare": lambda x: dict(compare=Compare(kind="previous_period"),
                              time=TimeRange(kind="relative", unit="month", n=1, anchor="completed")),
    "rank": lambda x: dict(dimensions=[x.dim], rank=Rank(by=x.measure, n=3)),
    "share": lambda x: dict(dimensions=[x.dim], share=Share(measure=x.measure, by=x.dim)),
}
WITH_OTHERS = "A benchmark can be used for one number at a time, without a ranking, a share or another comparison."


@pytest.mark.parametrize("part", OTHER_PARTS)
def test_a_benchmark_with_another_part_is_refused(name, built, part):
    """BEN-9, and the nearest allowed case: the same plan without the benchmark."""
    more = OTHER_PARTS[part](w.W[name])
    r = _validate(_bench_doc(name), name, _card(name, benchmark=BenchmarkUse(), **more))
    assert (r.status, r.code, r.notice) == ("not_covered", "benchmark_with_other_parts", WITH_OTHERS)
    assert _validate(_bench_doc(name), name, _card(name, **more)).status == "ok"


def test_a_benchmark_in_compared_plans_is_refused(name, built):
    """BEN-9."""
    plans = [_ir(name, benchmark=BenchmarkUse()), _ir(name)]
    sq = w.card(plans=plans).model_copy(update={"combine": CrossFactCombine(side_indices=[0, 1])})
    assert _validate(_bench_doc(name), name, sq).code == "benchmark_with_other_parts"


@pytest.mark.parametrize("details, code", [
    (dict(kind="seasonal_baseline", years=2), "benchmark_kind_not_supported"),
    (dict(kind="peer", by="x.y"), "benchmark_kind_not_supported"),
    (dict(kind="historical_baseline", offset_months=1), None),
], ids=["seasonal", "peer", "allowed"])
def test_a_kind_that_is_not_built_is_refused(name, built, monkeypatch, details, code):
    """BEN-7: the chosen benchmark decides."""
    monkeypatch.setattr(benchmarks, "choose", lambda *a: Benchmark(name="b", source="owner", **details))
    r = _validate(_bench_doc(name), name, _card(name, benchmark=BenchmarkUse()))
    assert r.code == code and r.notice == (code and "This kind of benchmark is not supported yet.")


@pytest.mark.parametrize("hidden, use, refused", [(False, None, True), (True, None, False),
                                                  (False, BenchmarkUse(), False)],
                         ids=["left_out", "hidden", "used"])
def test_a_named_benchmark_that_the_plan_leaves_out(name, built, hidden, use, refused):
    """BEN-8."""
    doc_, question = _bench_doc(name), "is it above the annual plan figure"
    role = _blocking(doc_, w.W[name].measure_2) if hidden else None
    r = _validate(doc_, name, _card(name, question, benchmark=use), role=role, question=question)
    assert (r.code == "benchmark_not_used") is refused and (r.status == "ok") is not refused
    if refused:
        assert r.notice == ("The question names a benchmark, but the calculation did not use it. Please ask the question "
                            "again in other words.")


def test_the_empty_form_of_the_choice_finds_nothing(name):
    """D.8: Dev 4 fills it."""
    info = w.policy.get_model(_bench_doc(name))
    assert benchmarks.choose(info, w.ctx_of(info.doc, "role").user, w.W[name].measure, BenchmarkUse()) is None


# ================================================================ D.8: the load checks have their place
def test_the_load_checks_of_rules_and_benchmarks_are_called(name, monkeypatch):
    """D.8."""
    seen = []
    model = w.policy.get_model(w.doc_of(name))._m
    assert rule_checks.check(model) is None and benchmark_checks.check(model) is None
    monkeypatch.setattr(rule_checks, "check", lambda m: seen.append(("rules", m)))
    monkeypatch.setattr(benchmark_checks, "check", lambda m: seen.append(("benchmarks", m)))
    item_checks.check_static(model)
    assert seen == [("rules", model), ("benchmarks", model)]


# ================================================================ the limit of the inner queries
@pytest.mark.parametrize("warehouse, dialect, text", [("postgres", "postgres", "LIMIT "), ("mssql", "tsql", "TOP ")])
def test_cube_compiles_the_limit_of_the_inner_queries(warehouse, dialect, text):
    """RUL-27: the limit stands in the SQL in both dialects. Cube compiles only; the address leads to no database."""
    dsn = "host=127.0.0.1 port=1 dbname=x user=x password=x" if warehouse == "postgres" else None
    model, who = doc("beta"), user("t1", "role_b2")
    query = translate.ir_to_cube_query(IRv1(view="view_b", measures=[MD], dimensions=[EK], time=YEAR), model,
                                       dialect=dialect)
    with CubeProcess(dsn, engine=warehouse) as process:
        process.register_model("t1", 1, translate.to_cube_model(model, dialect))
        token = process.token(rls.security_context(model, who, ["view_b"], "t1", 1))
        client, query = CubeClient(process), {**query, "order": []}         # as inside a CTE: T-SQL then uses TOP
        assert LIMITS.rule_inner_cap == 1_000_000 and LIMITS.semi_additive_inner_cap == 50_000
        assert f"{text}1000000" in client.sql({**query, "limit": LIMITS.rule_inner_cap}, token).sql
        assert f"{text}10000 " in client.sql(query, token).sql + " "          # without a limit: Cube's own, as before
