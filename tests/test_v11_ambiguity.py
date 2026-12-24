"""v1.1 Task 19 (ASK-1 to ASK-7): the approved default or a question. The five made-up companies, models only: no
database, no LLM. A word that fits several measures is added here as a synonym on a copy of the model."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import re
from types import SimpleNamespace

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter, IRv1
from phase_b.contracts.pack import ContextPack, PackMember
from phase_b.contracts.plan import PlannedSubQuestion, PlanOutput
from phase_b.contracts.run import QueryRun
from phase_b.flow import b2_normalize, b3_retrieve, b4_ambiguity as amb, b4_plan, b14_answer
from phase_b.flow.b1_load import LoadedContext
from phase_b.index import cards, policy, s2, s3
from phase_b.llm.fake_adapter import RecordedLLM
from tests.fixtures import helpers as h
from tests.fixtures.companies import load_company


def company(name: str, user: str, words: dict[str, str]):
    """(model copy, user) with `words` ({"<dataset>.<measure>": synonym}) added."""
    c = load_company(name, None)
    doc = h.clone(c.model)
    for member, word in words.items():
        h.metric(doc, *member.split("."))["ai_context"] = {"synonyms": [word]}
    return doc, c.users[user]


def ask(doc, user, question, view, measure, *, dims=(), mode=None, session_view=None):
    """apply() on a one-measure plan: (the sub-question after it, the notes)."""
    if mode:
        doc["nonportable_extensions"][0]["data"]["tenant"]["ambiguity_mode"] = mode
    ir = IRv1(view=view, measures=[measure], dimensions=list(dims))
    plan = PlanOutput(sub_questions=[PlannedSubQuestion(
        sub_question_id="sq_1", question_span=question, route="data", query_plans=[ir], purposes=["headline_kpi"])])
    notes: dict = {}
    out = amb.apply(plan, question, SimpleNamespace(manifest=doc, user=user), session_view=session_view, notes=notes)
    return out.sub_questions[0], notes.get("sq_1", {})


def offered(sq) -> list[str]:
    return [o.ir_patch["measures"][0] for o in sq.clarify_options]


BANK = {"daily_position.balance_total": "book value", "loan_book.principal_total": "book value"}


# ---------------------------------------------------------------- the order, one company each
def test_bank_same_name_in_two_views_takes_the_default_of_the_default_view():
    doc, user = company("bank", "all", BANK)
    sq, note = ask(doc, user, "what is the book value", "lending", "loan_book.principal_total")
    assert sq.route == "data" and sq.query_plans[0].measures == ["daily_position.balance_total"]
    assert sq.query_plans[0].view == "deposits"
    text = note["note:default_measure"]
    assert text.startswith("Deposit balance (Deposits)") and "Lent amount (Lending)" in text


def test_bank_the_conversation_wins_over_the_default_and_a_clear_word_wins_over_both():
    doc, user = company("bank", "all", BANK)
    sq, note = ask(doc, user, "what is the book value", "deposits", "daily_position.balance_total",
                   session_view="lending")
    assert sq.query_plans[0].measures == ["loan_book.principal_total"] and not note
    sq, note = ask(doc, user, "what is the book value in deposits", "deposits", "daily_position.balance_total",
                   session_view="lending")
    assert sq.query_plans[0].measures == ["daily_position.balance_total"] and not note


def test_one_matching_measure_is_used_without_a_note():
    doc, user = company("bank", "all", BANK)
    sq, note = ask(doc, user, "what is the lent amount", "lending", "loan_book.principal_total")
    assert sq.route == "data" and not note
    assert amb.choose(policy.get_model(doc), user, ["loan_book.principal_total"], session_view=None,
                      mode="always_ask").kind == "use"


def test_always_ask_asks_even_with_a_default_or_a_conversation():
    doc, user = company("bank", "all", BANK)
    sq, note = ask(doc, user, "what is the book value", "lending", "loan_book.principal_total",
                   mode="always_ask", session_view="lending")
    assert sq.route == "clarify" and len(sq.clarify_options) == 2 and not note


def test_shop_two_defaults_ask():
    words = dict.fromkeys(["order_lines.sales_value", "order_lines.refund_rate", "refunds.paid_back"], "takings")
    doc, user = company("shop", "all", words)
    sq, note = ask(doc, user, "show the takings", "sales", "order_lines.sales_value")
    assert sq.route == "clarify" and len(sq.clarify_options) == 3 and not note


def test_hospital_the_default_beyond_the_option_limit_is_still_used():
    members = ["attendances.visit_count", "attendances.wait_total", "attendances.waits_recorded",
               "attendances.longest_wait", "open_case_census.open_cases_now"]
    doc, user = company("hospital", "all", {**dict.fromkeys(members, "load"),
                                            "attendances.wait_average": "load per queue"})
    assert len(members) + 1 > LIMITS.max_planned_queries_per_card
    sq, note = ask(doc, user, "show the load", "casualty", "attendances.visit_count")
    assert sq.query_plans[0].measures == ["attendances.wait_average"] and note


def test_subscription_one_view_default_and_hidden_default():
    words = {"agreements.ended_count": "volume", "agreements.member_count": "booked volume of people",
             "agreements.fee_total": "booked volume in money",
             "agreements.agreement_count": "booked volume of papers"}
    doc, user = company("subscription", "all", words)
    h.views(doc)[0]["ext"]["default_kpis"] = ["agreements.fee_total"]
    sq, note = ask(doc, user, "show the booked volume", "memberships", "agreements.member_count")
    assert sq.query_plans[0].measures == ["agreements.fee_total"] and note
    # the support agent may not see fee_total: not used, not offered, not named
    agent = load_company("subscription", None).users["support_agent"]
    sq, note = ask(doc, agent, "show the booked volume", "memberships", "agreements.member_count")
    assert sq.route == "clarify" and not note and "agreements.fee_total" not in offered(sq)
    assert "Monthly fees" not in " ".join(o.label for o in sq.clarify_options)


def test_one_view_a_shared_word_with_one_unit_is_not_chosen_silently():
    words = dict.fromkeys(["agreements.agreement_count", "agreements.member_count"], "headcount")
    doc, user = company("subscription", "all", words)
    sq, note = ask(doc, user, "show the headcount", "memberships", "agreements.agreement_count")
    assert sq.query_plans[0].measures == ["agreements.member_count"] and note
    sq, note = ask(doc, user, "show the headcount", "memberships", "agreements.agreement_count", mode="always_ask")
    assert sq.route == "clarify" and len(sq.clarify_options) == 2 and not note


def test_a_measure_in_two_views_runs_in_the_view_that_decided():
    words = dict.fromkeys(["attendances.visit_count", "attendances.wait_average"], "load")
    doc, user = company("hospital", "all", words)
    census = h.views(doc)[1]
    census["datasets"].append("attendances")
    census["measures"].append("attendances.visit_count")
    census["ext"]["default_kpis"] = ["attendances.visit_count"]
    sq, _ = ask(doc, user, "show the load", "casualty", "attendances.wait_average", session_view="census")
    assert (sq.query_plans[0].measures, sq.query_plans[0].view) == (["attendances.visit_count"], "census")
    h.views(doc)[0]["ext"]["default_kpis"] = []
    sq, note = ask(doc, user, "show the load", "casualty", "attendances.wait_average")
    assert (sq.query_plans[0].measures, sq.query_plans[0].view) == (["attendances.visit_count"], "census")
    assert note["note:default_measure"].startswith("Attendances (")


def test_a_hidden_match_is_not_used_and_not_counted():
    doc, user = company("hospital", "ward_clerk", {})
    got = amb.choose(policy.get_model(doc), user,
                     ["attendances.wait_average", "open_case_census.open_cases_now"],
                     session_view="casualty", mode="use_default")
    assert (got.kind, got.member) == ("use", "open_case_census.open_cases_now")


def test_multi_country_unclear_word_takes_the_default():
    doc, user = company("multi_country", "all", {
        "trade_entries.trade_value": "volume", "trade_entries.lots_traded": "booked volume in lots",
        "trade_entries.entry_count": "booked volume in entries"})
    sq, note = ask(doc, user, "show the booked volume", "trading", "trade_entries.lots_traded")
    assert sq.query_plans[0].measures == ["trade_entries.entry_count"] and note


def test_no_default_asks():
    doc, user = company("bank", "all", BANK)
    for view in h.views(doc):
        view["ext"]["default_kpis"] = []
    sq, note = ask(doc, user, "what is the book value", "lending", "loan_book.principal_total")
    assert sq.route == "clarify" and len(sq.clarify_options) == 2 and not note


def test_a_default_that_cannot_carry_the_grouping_is_not_chosen():
    doc, user = company("bank", "all", {**BANK, "loan_book.priced_loans": "book value"})
    sq, note = ask(doc, user, "what is the book value by loan purpose", "lending", "loan_book.priced_loans",
                   dims=["loan_book.loan_purpose"])
    assert sq.query_plans[0].measures == ["loan_book.principal_total"] and note


# ---------------------------------------------------------------- in B4, and on the card
def _context(doc, user, session_turns=()):
    return LoadedContext(user=user.model_copy(update={"policy_hash": "0" * 64}), tenant_id=user.tenant_id,
                         model_version=1, manifest=doc, allowed_views=policy.allowed_views(doc, user),
                         settings={"calendar": {"type": "gregorian", "fiscal_year_start_month": 1,
                                                "fiscal_year_label": "end_year", "week_start": "mon",
                                                "timezone": "UTC"}, "locale": {}},
                         session_turns=list(session_turns))


def _b4(ctx, question, view, measure, **ir):
    out = {"sub_questions": [{"sub_question_id": "sq_1", "question_span": question, "route": "data",
                              "query_plans": [{"view": view, "measures": [measure], **ir}],
                              "purposes": ["headline_kpi"]}]}
    llm = RecordedLLM({"llm_model": "recorded-model-1", "tool_calls": [], "output": out})
    return asyncio.run(b4_plan.plan(question, ContextPack(), ctx, llm, []))


def test_b4_returns_the_note_and_uses_the_business_line_of_the_saved_turn():
    doc, user = company("bank", "all", BANK)
    r = _b4(_context(doc, user), "what is the book value", "lending", "loan_book.principal_total")
    assert r.plan.sub_questions[0].query_plans[0].measures == ["daily_position.balance_total"]
    assert "note:default_measure" in r.notes["sq_1"]
    turn = {"cards": [{"route": "data", "status": "ok", "irs": [{"view": "lending"}]}]}
    r = _b4(_context(doc, user, [turn]), "what is the book value", "deposits", "daily_position.balance_total")
    assert r.plan.sub_questions[0].query_plans[0].measures == ["loan_book.principal_total"] and not r.notes


def test_the_card_shows_the_choice_and_the_others():
    doc, user = company("bank", "all", BANK)
    _, note = ask(doc, user, "what is the book value", "lending", "loan_book.principal_total")
    run = QueryRun(run_id="r", sub_question_id="sq_1", purpose="headline_kpi", ir=None, sql=None, params=None,
                   statements=0, rows_meta=None, shape=None, status="ok", error_code=None, cache_hit=False,
                   derived_labels=note)
    [text] = b14_answer._notes_of([run], SimpleNamespace(manifest=doc, user=user))
    assert "approved default" in text and "Deposit balance" in text and "Lent amount" in text
    assert "balance_total" not in text


# ---------------------------------------------------------------- ASK-6: the context
def test_a_found_dimension_brings_the_measures_of_its_views(monkeypatch):
    doc, user = company("hospital", "all", {})
    monkeypatch.setattr(b3_retrieve, "LIMITS", dataclasses.replace(LIMITS, small_catalog_max_members=0))
    monkeypatch.setattr(cards, "vector_search", lambda *a: [("wards.specialty", 0.9)])
    monkeypatch.setattr(cards, "fts_search", lambda *a: [])
    monkeypatch.setattr(cards, "short_name_search", lambda *a: [])
    monkeypatch.setattr(cards, "fuzzy_search", lambda *a: [])
    monkeypatch.setattr(cards, "exact_search", lambda *a: [])
    monkeypatch.setattr(s2, "scan", lambda *a: [])
    monkeypatch.setattr(s3, "search", lambda *a: [])

    def measures(who):
        pack = b3_retrieve.retrieve(None, who.tenant_id, 1, doc, who, b2_normalize.normalize("by specialty"),
                                    lambda texts: [[0.0] for _ in texts])
        return {m.member_id for m in pack.members if m.kind == "measure"}

    both = {m for v in h.views(doc) for m in v["measures"]}
    assert measures(user) == both
    assert measures(load_company("hospital", None).users["ward_clerk"]) == {"open_case_census.open_cases_now"}


def test_definitions_never_push_members_out_of_the_context(monkeypatch):
    doc, user = company("hospital", "all", {})
    ids = [m for v in h.views(doc) for m in v["measures"]]
    pack = ContextPack(members=[PackMember(member_id=m, kind="measure", sources=["vector"]) for m in ids])
    monkeypatch.setattr(b4_plan, "LIMITS", dataclasses.replace(LIMITS, context_max_tokens=600))
    prompt = b4_plan._user_prompt("how many", pack, _context(doc, user))
    body = json.loads(re.search(r"<context_data>(.*?)</context_data>", prompt, re.S)[1])
    assert [m["member_id"] for m in body["members"]] == ids
    assert 0 < len(body["definitions"]) < len(ids)


def test_the_context_stays_under_the_token_limit_and_keeps_named_measures_first(monkeypatch):
    doc, user = company("hospital", "all", {})
    ids = [m for v in h.views(doc) for m in v["measures"]]
    named = ids[-1]
    pack = ContextPack(members=[PackMember(member_id=m, kind="measure", sources=["exact" if m == named else "vector"])
                                for m in ids])
    monkeypatch.setattr(b4_plan, "LIMITS", dataclasses.replace(LIMITS, context_max_tokens=200))
    prompt = b4_plan._user_prompt("how many", pack, dataclasses.replace(_context(doc, user), manifest=doc))
    text = re.search(r"<context_data>(.*?)</context_data>", prompt, re.S)[1]
    body = json.loads(text)
    kept = [m["member_id"] for m in body["members"]]
    assert named in kept and len(kept) < len(ids) and set(body.get("definitions", {})) <= set(kept)
    assert len(text) <= 200 * LIMITS.chars_per_token


def test_every_option_of_a_question_back_holds_the_whole_period():
    # the LLM writes the last day of the period; the plan inside an option must end one day later, as a direct plan does
    doc, user = company("bank", "all", BANK)
    doc["nonportable_extensions"][0]["data"]["tenant"]["ambiguity_mode"] = "always_ask"
    october = {"kind": "absolute", "unit": "month", "start": "2025-10-01", "end": "2025-10-31"}
    r = _b4(_context(doc, user), "book value in October 2025", "lending", "loan_book.principal_total", time=october)
    options = r.plan.sub_questions[0].clarify_options
    assert len(options) == 2 and [o.ir_patch["time"]["end"] for o in options] == ["2025-11-01"] * 2


# ---------------------------------------------------------------- a measure word inside the filter of the plan (T2)
CANCELLED = Filter(member="shop_orders2.status_code", op="eq", values=["Cancelled"])


@pytest.mark.parametrize("question, filters, asked", [
    ("How many customers with cancelled orders in March?", [CANCELLED], False),
    ("How many customers had any cancelled orders in March?", [CANCELLED], False),
    ("How many customers with cancelled orders in March?", [], True),                    # the plan lost the filter
    ("How many customers with orders in March?", [CANCELLED], True),                     # no word of the filter
    ("How many customers and cancelled orders in March?", [CANCELLED], True),            # two numbers are asked
    ("How many cancelled orders and customers in March?", [CANCELLED], True),
    ("How many customers and orders with cancelled orders in March?", [CANCELLED], True),
    ("How many customers without cancelled orders in March?", [CANCELLED], True),
    ("How many customers with cancelled orders in March?",
     [CANCELLED.model_copy(update={"op": "neq"})], True),
])
def test_a_measure_word_inside_the_filter_of_the_plan_is_no_second_measure(question, filters, asked):
    """REL-1, ASK-1: "customers with cancelled orders" asks for customers; "orders" belongs to the filter."""
    c = load_company("shop", None, items=True)
    ir = IRv1(view="shopping", measures=["shop_orders2.customer_count"], filters=filters)
    plan = PlanOutput(sub_questions=[PlannedSubQuestion(sub_question_id="sq_1", question_span=question, route="data",
                                                        query_plans=[ir], purposes=["headline_kpi"])])
    user = next(iter(c.users.values()))
    out = amb.apply(plan, question, SimpleNamespace(manifest=c.model, user=user)).sub_questions[0]
    assert (out.query_plans != [ir]) is asked, (out.route, out.query_plans)      # a question back, or the default (ASK-2)
