"""Step 14 "Conversations" (spec block EF 5.4), server part: CNV-1 to CNV-16, the three routes, the two tables.

Real parts: the turn, B1, B3, B4, B6, B7, the conversation store, the access record, the routes and the database.
Fake parts: the LLM (recorded), the engine, the card visuals (they set marker values, so that a leak can be found).
Expected values are written by hand. Synthetic names only."""
from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import date, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from phase_b.admin import delete_tenant as dt
from phase_b.contracts.ir import Compare, Filter, TimeRange
from phase_b.contracts.plan import (ClarifyOption, DistinctValuesRequest, FollowUp, FollowUpEdit, PlannedSubQuestion,
                                    PlanOutput)
from phase_b.contracts.response import TurnResponse
from phase_b.contracts.run import VisualData, VisualSpec
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.db.conversations import DbConversationStore
from phase_b.db.user_scope import user_scope
from phase_b.flow import b1_load, followup, turn, viewer
from phase_b.flow.access import ModelAccess
from phase_b.flow.b5_clarify import ClarifyAnswer
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.llm.fake_adapter import RecordedLLM
from tests import ui_common as ui
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
# the invented people model and the real pipeline of item 18, for small groups and masked values
from tests.test_items_personal_db import ONE, _data, _ir, ask as personal_ask, place  # noqa: F401

TIER = "segments_a.tier"
REGION = "events_a.region_code"
BLK = "role_no_tier"              # all rows, segments_a.tier blocked
BLK_B = "role_no_measure_b"       # all rows, a measure that no test question uses is blocked
ONE_AREA = "role_first_area"      # all rows, only the first area
NO_GRANT = "role_nobody"          # not in the model: B1 refuses only a role that it does not know
TABLES = ("conversations", "conversation_turns")
# everything that a hidden answer must not show (the question of the user is not in this list)
MARKS = ("ZZHEAD", "ZZSCOPE", "ZZKPI", "987654", "31337", "31,337", "ZZNARR", "SELECT fake", "ZZSPAN", "ZZTITLE")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


def roles_model(doc):
    h.tenant(doc)["roles"] += [
        {"name": BLK, "access_scope": "all_rows", "column_blocks": [TIER]},
        {"name": BLK_B, "access_scope": "all_rows", "column_blocks": ["events_a.measure_b"]},
        {"name": ONE_AREA, "access_scope": "all_rows", "allowed_views": ["view_a"]}]
    second = h.clone(h.views(doc)[0])
    second["name"] = "view_a2"
    h.views(doc).append(second)


@pytest.fixture(scope="module")
def world(pb_db, fixture_alpha):
    """Never republished. Tests share it and use their own user ids."""
    return ui.make_world(fixture_alpha, pb_db, roles_model)


@pytest.fixture
def own_world(pb_db, fixture_alpha):
    """A tenant of its own, for tests that publish a new version or count all rows."""
    return ui.make_world(fixture_alpha, pb_db, roles_model)


def republish(world, pb_db, mutate):
    """Version 2 of the same tenant, through the publish gate."""
    fx = w4.SimpleNamespace(name="alpha", dsn=world.dsn, model=ui.FIXTURES / "alpha" / "model.yaml")
    doc = w4.doc_of(fx)
    roles_model(doc)
    mutate(doc)
    pub = w4.publish_doc(fx, pb_db, doc, tenant=world.tenant, index=True)
    w4.release_version(pb_db, world.tenant, world.version, pub.version)
    return pub


# ================================================================ harness
class MarkVisuals:
    def build(self, ctx, card, shaped):
        if not shaped:
            return card
        common = dict(run_ids=list(shaped), title="ZZTITLE", subtitle="s", measure="m", priority=1)
        kpi = VisualSpec(kind="kpi_card", data=VisualData(columns=["v"], rows=[[987654]], text=[["ZZKPI 987,654"]]),
                         **common)
        line = VisualSpec(kind="line", data=VisualData(columns=["d", "v"], rows=[["a", 31337], ["b", 31338]],
                                                       text=[["a", "31,337"], ["b", "31,338"]]), **common)
        return card.model_copy(update={"headline": "ZZHEAD", "scope_line": "ZZSCOPE", "kpi_cards": [kpi],
                                       "charts": [line]})


class SpyEngine(ui.FakeEngine):
    def __init__(self):
        self.irs = []

    async def run(self, ir, user, gctx, today=None):
        self.irs.append(ir)
        return await super().run(ir, user, gctx, today)


class Prompts(RecordedLLM):
    def __init__(self, script):
        super().__init__(script)
        self.prompts = []

    async def run(self, **kw):
        self.prompts.append(kw["user_prompt"])
        return await super().run(**kw)


class SavedEvidence:
    def step(self, *a):
        return None

    def build(self, turn_id, response, calls):
        return {"made": "ZZEVIDENCE"}


class Dead:
    """Every step that may not run when a chat is opened."""
    dialect = "postgres"

    def __init__(self):
        self.calls = []

    def __call__(self, *a, **kw):
        self.calls.append("call")
        raise AssertionError("opening a chat must not run this")

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self


def card_of(world, **ir):
    return PlannedSubQuestion(sub_question_id="sq_1", question_span="ZZSPAN", route="data",
                              query_plans=[world.ir(**ir)], purposes=["headline_kpi"])


def route_card(route, **kw):
    return PlannedSubQuestion(sub_question_id="sq_1", question_span="ZZSPAN", route=route, query_plans=[],
                              purposes=[], **kw)


def follow_script(*edits):
    out = PlanOutput(sub_questions=[], overflow_clauses=[], follow_up=FollowUp(edits=list(edits)))
    return {"llm_model": "recorded-model", "tool_calls": [], "output": out.model_dump(mode="json")}


LAST_MONTH = TimeRange(kind="relative", unit="month", n=1, anchor="completed")     # at ui.NOW: February 2025
GROUP_BY_TIER = FollowUpEdit(op="set_grouping", dimensions=[TIER])


def make_deps(world, pb_db, keys, *sqs, script=None, engine=None, evidence=True, **over):
    deps = ui.make_deps(world, pb_db, keys.pub, script or ui.plan_script(*(sqs or [card_of(world)])), engine=engine)
    access = ModelAccess()
    hooks = {"conversations": DbConversationStore(deps.store_connect, access), "access": access,
             "card_visuals": MarkVisuals(), "narrate": ui.TextNarrate("ZZNARR is the text.")}
    if evidence:
        hooks["evidence"] = SavedEvidence()
    return replace(deps, **{**hooks, **over})


def tok(world, keys, uid="user_1", roles=None):
    return ui.mint_test_token(private_key=keys.priv, tenant_id=world.tenant, user_id=uid,
                              roles=roles or [world.role], audience=ui.AUD, issuer=ui.ISS)


def ctx_of(world, pb_db, uid="user_1", roles=None):
    with connect.connect_app(pb_db) as conn:
        return b1_load.load(conn, UserContext(tenant_id=world.tenant, user_id=uid, roles=roles or [world.role],
                                              attributes={}))


def client_of(world, pb_db, keys, deps=None):
    return ui.served(pb_db, keys.pub, deps or make_deps(world, pb_db, keys))


def auth(token):
    return {"Authorization": "Bearer " + token}


def get_list(client, token, **params):
    res = client.get("/conversations", params=params, headers=auth(token))
    assert res.status_code == 200, (res.status_code, res.text)
    return res.json()


def get_turns(client, token, cid, **params):
    res = client.get(f"/conversations/{cid}/turns", params=params, headers=auth(token))
    assert res.status_code == 200, (res.status_code, res.text)
    return res.json()


def put_saved(client, token, cid, body):
    return client.put(f"/conversations/{cid}/saved", json=body, headers=auth(token))


def doc_of_response(resp: TurnResponse) -> dict:
    return resp.model_dump(mode="json")


def assert_shown(t):
    assert t["state"] == "shown" and t["response"] is not None, t


def assert_hidden(t):
    assert t["state"] == "hidden" and t.get("response") is None, t
    assert [m for m in MARKS if m in json.dumps(t)] == []


def stored(admin_conn, table, tenant) -> list[str]:
    """Every column of every row of the tenant, as text. The table must be there."""
    assert admin_conn.execute("SELECT to_regclass(%s)", (f"phase_b.{table}",)).fetchone()[0], f"no table {table}"
    return [r[0] for r in admin_conn.execute(
        f"SELECT row_to_json(t)::text FROM phase_b.{table} t WHERE tenant_id = %s", (tenant,)).fetchall()]


# ================================================================ helper check (passes today)
def test_helpers_publish_a_new_version_and_show_the_markers(own_world, pb_db, keys):
    """Check of the harness: markers are in the live reply; version 2 with a masked, a removed or a new text is served."""
    world = own_world
    live = doc_of_response(ui.ask(make_deps(world, pb_db, keys, card_of(world, dimensions=[TIER])), tok(world, keys)))
    assert live["answers"][0]["status"] == "ok"
    assert [m for m in MARKS if m not in json.dumps(live)] == []
    pub = republish(world, pb_db, lambda d: h.dim_ext(d, "segments_a", "tier").update(pii="mask"))
    assert ctx_of(world, pb_db).model_version == pub.version == world.version + 1


# ================================================================ store: CNV-1 to CNV-5, CNV-11, D-1
def test_the_stored_reply_equals_the_live_reply(world, pb_db, keys):
    """CNV-1, CNV-5, CNV-7: POST /ask, then GET the turns: the same reply, the question, the date and time."""
    deps, token = make_deps(world, pb_db, keys), tok(world, keys, "u_equal")
    client = client_of(world, pb_db, keys, deps)
    res = client.post("/ask", json={"question": ui.QUESTION, "session_id": "c_equal"}, headers=auth(token))
    assert res.status_code == 200
    body = get_turns(client, token, "c_equal")
    assert (body["conversation_id"], body["saved"], body.get("older_before_seq")) == ("c_equal", False, None)
    (t,) = body["turns"]
    assert_shown(t)
    assert t["response"] == res.json()
    assert (t["question"], t["turn_id"], t["verdicts"]) == (ui.QUESTION, res.json()["turn_id"], {})
    assert "12:00" in t["asked_at_text"] and "15" in t["asked_at_text"]


def test_save_and_read_turn_keep_the_whole_record(world, pb_db, keys):
    """CNV-1: question, reply with values, evidence, plans and access record; read only by the owner (UI-12)."""
    deps = make_deps(world, pb_db, keys)
    resp = ui.ask(deps, tok(world, keys, "u_record"), session_id="c_record")
    ctx = ctx_of(world, pb_db, "u_record")
    record = deps.conversations.read_turn(ctx, resp.turn_id)
    assert record is not None
    assert (record.turn_id, record.conversation_id, record.question) == (resp.turn_id, "c_record", ui.QUESTION)
    assert record.created_at == ui.NOW
    assert record.response == doc_of_response(resp)
    assert record.evidence == {"made": "ZZEVIDENCE"}
    assert record.plans["sq_1"]["base"]["view"] == "view_a" and record.plans["sq_1"]["rerun"] is not None
    assert deps.access.allowed(ctx, record.access) is True
    assert deps.conversations.read_turn(ctx_of(world, pb_db, "u_other"), resp.turn_id) is None


def test_a_turn_without_a_session_is_its_own_chat(world, pb_db, keys):
    """CNV-1: conversation_id is the turn id when /ask has no session."""
    token = tok(world, keys, "u_nosession")
    resp = ui.ask(make_deps(world, pb_db, keys), token)
    (item,) = get_list(client_of(world, pb_db, keys), token)["items"]
    assert item["conversation_id"] == resp.turn_id


@pytest.mark.parametrize("kind", ["refused", "error", "clarify", "not_covered"])
def test_every_turn_with_a_reply_is_stored(world, pb_db, keys, kind):
    """CNV-1: refused, error, clarify and not-covered turns."""
    roles, engine = None, None
    sq = card_of(world)
    if kind == "refused":
        roles, sq = [BLK], card_of(world, dimensions=[TIER])
    elif kind == "error":
        class Broken(ui.FakeEngine):
            async def run(self, *a, **kw):
                raise RuntimeError("synthetic")
        engine = Broken()
    elif kind == "clarify":
        patch = world.ir().model_dump(mode="json")
        sq = route_card("clarify", clarify_question="Which one?",
                        clarify_options=[ClarifyOption(label="first one", ir_patch=patch),
                                         ClarifyOption(label="second one", ir_patch=patch)])
    else:
        sq = route_card("not_covered", not_covered_reason="no_matching_member")
    token = tok(world, keys, f"u_{kind}", roles)
    resp = ui.ask(make_deps(world, pb_db, keys, sq, engine=engine), token, session_id=f"c_{kind}")
    assert resp.answers[0].status == {"refused": "policy_denied"}.get(kind, kind)
    (t,) = get_turns(client_of(world, pb_db, keys), token, f"c_{kind}")["turns"]
    assert_shown(t)
    assert t["response"] == doc_of_response(resp)


def test_auth_refusals_and_500_are_not_stored(world, pb_db, keys):
    """CNV-1."""
    client = client_of(world, pb_db, keys)
    good = tok(world, keys, "u_notstored")
    assert client.post("/ask", json={"question": ui.QUESTION}, headers=auth(good)).status_code == 200
    assert len(get_list(client, good)["items"]) == 1                                   # control

    class Broken:
        async def build(self, **kw):
            raise RuntimeError("synthetic")

    bad = client_of(world, pb_db, keys, make_deps(world, pb_db, keys, answer=Broken()))
    assert bad.post("/ask", json={"question": "q500"}, headers=auth(good)).status_code == 500
    assert client.post("/ask", json={"question": "q401"}, headers=auth("no.such.token")).status_code == 401
    ui.ask(make_deps(world, pb_db, keys), tok(world, keys, "u_notstored", [NO_GRANT]))
    assert len(get_list(client, good)["items"]) == 1


def test_a_clarify_reply_is_stored_with_the_label_or_the_free_text(world, pb_db, keys):
    """CNV-1, CNV-2."""
    patch = world.ir().model_dump(mode="json")
    sq = route_card("clarify", clarify_question="Which one?",
                    clarify_options=[ClarifyOption(label="first one", ir_patch=patch),
                                     ClarifyOption(label="second one", ir_patch=patch)])
    deps, token = make_deps(world, pb_db, keys, sq), tok(world, keys, "u_clarify2")
    one = ui.ask(deps, token, session_id="c_label").answers[0]
    ui.resume(deps, token, one.clarify_state_id, ClarifyAnswer(option_index=1), session_id="c_label")
    two = ui.ask(deps, token, session_id="c_free").answers[0]
    free = ui.with_llm(deps, ui.plan_script(card_of(world)))
    ui.resume(free, token, two.clarify_state_id, ClarifyAnswer(free_text="my own words"), session_id="c_free")
    client = client_of(world, pb_db, keys)
    assert [t["question"] for t in get_turns(client, token, "c_label")["turns"]] == [ui.QUESTION, "second one"]
    assert [t["question"] for t in get_turns(client, token, "c_free")["turns"]] == [ui.QUESTION, "my own words"]


def test_two_users_with_one_session_id_have_two_chats(world, pb_db, keys):
    """CNV-3: nothing of the other chat is read."""
    first, second = tok(world, keys, "u_same_1"), tok(world, keys, "u_same_2")
    ui.ask(make_deps(world, pb_db, keys), first, "question of the first", session_id="c_same")
    deps = make_deps(world, pb_db, keys)
    llm = Prompts(ui.plan_script(card_of(world)))
    ui.ask(replace(deps, llm=llm), second, "question of the second", session_id="c_same")
    client = client_of(world, pb_db, keys)
    assert [t["question"] for t in get_turns(client, first, "c_same")["turns"]] == ["question of the first"]
    assert [t["question"] for t in get_turns(client, second, "c_same")["turns"]] == ["question of the second"]
    assert "ZZSPAN" not in llm.prompts[0]


def test_clarify_on_the_session_of_another_user_stays_refused(world, pb_db, keys):
    """CNV-3: 403 as today (passes today)."""
    deps = make_deps(world, pb_db, keys)
    deps = replace(deps, session=SessionStoreImpl(deps.store_connect, now=lambda: ui.NOW))
    ui.ask(deps, tok(world, keys, "u_owner"), session_id="c_owned")
    res = client_of(world, pb_db, keys, deps).post(
        "/clarify", json={"clarify_state_id": "x", "option_index": 0, "session_id": "c_owned"},
        headers=auth(tok(world, keys, "u_intruder")))
    assert (res.status_code, res.json()) == (403, {"detail": "invalid_clarify_state"})


def test_values_are_in_the_conversation_tables_only(own_world, pb_db, keys, admin_conn):
    """CNV-4: session_turns and the trace hold no value and no answer text."""
    world = own_world
    deps = make_deps(world, pb_db, keys)
    deps = replace(deps, session=SessionStoreImpl(deps.store_connect, now=lambda: ui.NOW))
    ui.ask(deps, tok(world, keys), session_id="c_values")
    session = repr(stored(admin_conn, "session_turns", world.tenant))
    traced = repr(deps.trace.events)
    for mark in ("ZZHEAD", "ZZSCOPE", "ZZKPI", "987654", "31337", "ZZNARR"):
        assert mark not in session and mark not in traced
    turns = repr(stored(admin_conn, "conversation_turns", world.tenant))
    assert all(mark in turns for mark in ("ZZHEAD", "987654", "ZZNARR", "ZZEVIDENCE"))


def test_opening_a_chat_calls_no_llm_no_runner_and_passes_the_viewer(world, pb_db, keys, monkeypatch):
    """CNV-5, D-1, UI-11: list, turns and the bookmark with every step dead; the reply goes through for_viewer."""
    token = tok(world, keys, "u_dead")
    resp = ui.ask(make_deps(world, pb_db, keys), token, session_id="c_dead")
    dead, seen = Dead(), []
    deps = replace(make_deps(world, pb_db, keys), llm=dead, engine=dead, embed_fn=dead, live_for=dead,
                   distinct_for=dead, shape=dead, card_visuals=dead, narrate=dead, number_check=dead, answer=dead)
    monkeypatch.setattr(viewer, "for_viewer", lambda response, user: seen.append(user.user_id) or response)
    client = client_of(world, pb_db, keys, deps)
    assert len(get_list(client, token)["items"]) == 1
    (t,) = get_turns(client, token, "c_dead")["turns"]
    assert put_saved(client, token, "c_dead", {"saved": True}).status_code == 200
    assert t["response"] == doc_of_response(resp)
    assert dead.calls == [] and seen == ["u_dead"]


def test_an_old_answer_without_the_new_fields_is_returned_as_stored(world, pb_db, keys, admin_conn):
    """D-1, UI-14: the stored JSON is not validated against the contract of today."""
    token = tok(world, keys, "u_old")
    resp = ui.ask(make_deps(world, pb_db, keys), token, session_id="c_old")
    old = {"turn_id": resp.turn_id, "trace_id": "r", "turn_summary": None, "zz_unknown_key": 1,
           "answers": [{"sub_question_id": "sq_1", "question_span": "q", "route": "data", "status": "ok",
                        "narrative": "n", "narrative_notice": None, "how_made": None,
                        "verdict_target_id": "t:sq_1"}]}
    client = client_of(world, pb_db, keys)
    assert len(get_turns(client, token, "c_old")["turns"]) == 1                        # control
    admin_conn.execute("UPDATE phase_b.conversation_turns SET response = %s WHERE tenant_id = %s AND turn_id = %s",
                       (Jsonb(old), world.tenant, resp.turn_id))
    (t,) = get_turns(client, token, "c_old")["turns"]
    assert_shown(t)
    assert t["response"] == old


def test_a_store_that_fails_gives_the_notice(world, pb_db, keys):
    """CNV-11: the real store, its database not reachable."""
    def no_database():
        raise psycopg.OperationalError("synthetic")

    deps = make_deps(world, pb_db, keys, conversations=DbConversationStore(no_database, ModelAccess()))
    resp = ui.ask(deps, tok(world, keys, "u_nostore"))
    assert resp.answers[0].status == "ok" and resp.answers[0].narrative_notice == turn.NOTICE_NOT_SAVED


@ONE
def test_the_stored_answer_has_only_what_the_live_answer_showed(place, pb_db, keys, monkeypatch, admin_conn):
    """CNV-1, CNV-5: masked names and small groups, with the real engine."""
    real = turn.TurnDeps

    def with_store(**kw):
        access = ModelAccess()
        return real(**kw, access=access, conversations=DbConversationStore(kw["store_connect"], access))

    monkeypatch.setattr(turn, "TurnDeps", with_store)
    seen = []
    for plan in (_data(_ir(place, dims=[place.m("name")])),
                 _data(_ir(place, "person_count", dims=[place.m("town")], towns=(0, 1, 2, 3)))):
        obs = personal_ask(place, keys, monkeypatch, plan, label="cnv")
        assert obs.card.status == "ok", obs.card
        seen.append(obs)
    tenant = seen[0].tenant
    token = ui.mint_test_token(private_key=keys.priv, tenant_id=tenant, user_id="user_1", roles=["role_all"],
                               audience=ui.AUD, issuer=ui.ISS)
    client = ui.served(pb_db, keys.pub, real(**make_deps_fields(pb_db, keys)))
    items = get_list(client, token)["items"]
    assert len(items) == 2
    answers = {}
    for item in items:
        (t,) = get_turns(client, token, item["conversation_id"])["turns"]
        assert_shown(t)
        answers[t["turn_id"]] = t["response"]
    assert answers == {o.response.turn_id: doc_of_response(o.response) for o in seen}
    everything = repr([stored(admin_conn, table, tenant) for table in TABLES])
    assert [n for n in place.p.people if n in everything] == []
    assert "fewer than" in everything


def make_deps_fields(pb_db, keys) -> dict:
    """TurnDeps fields for a server that only reads: every step is dead."""
    access, dead = ModelAccess(), Dead()
    store = lambda: connect.connect_app(pb_db)                          # noqa: E731
    return dict(public_key=keys.pub, store_connect=store, engine=dead, llm=dead, embed_fn=dead, live_for=dead,
                distinct_for=dead, shape=dead, card_visuals=dead, narrate=dead, number_check=dead, answer=dead,
                session=dead, trace=dead, conversations=DbConversationStore(store, access), access=access)


# ================================================================ turns and list: CNV-6, CNV-8, CNV-16
def test_turns_come_in_pages_of_10(world, pb_db, keys):
    """CNV-6: 25 turns give 10, 10, 5; the newest page first, inside a page oldest first."""
    deps, token = make_deps(world, pb_db, keys), tok(world, keys, "u_pages")
    resp = ui.ask(deps, token, session_id="c_seed")
    ctx = ctx_of(world, pb_db, "u_pages")
    seed = deps.conversations.read_turn(ctx, resp.turn_id)
    assert seed is not None
    for i in range(1, 26):
        deps.conversations.save(ctx, seed.model_copy(update={
            "turn_id": uuid.uuid4().hex, "conversation_id": "c_pages", "question": f"q{i}"}))
    client = client_of(world, pb_db, keys)
    pages, before = [], None
    for _ in range(3):
        body = get_turns(client, token, "c_pages", **({"before_seq": before} if before is not None else {}))
        pages.append([t["question"] for t in body["turns"]])
        seqs = [t["seq"] for t in body["turns"]]
        assert seqs == sorted(seqs)
        before = body.get("older_before_seq")
    assert pages == [[f"q{i}" for i in range(16, 26)], [f"q{i}" for i in range(6, 16)],
                     [f"q{i}" for i in range(1, 6)]]
    assert before is None
    (item,) = [i for i in get_list(client, token)["items"] if i["conversation_id"] == "c_pages"]
    assert (item["question_count"], item["title"]) == (25, "q1")


def test_the_list_row_shows_the_first_question_and_the_last_answer(world, pb_db, keys):
    """CNV-8: title, number of questions, date, type, scope line, number and small chart."""
    deps, token = make_deps(world, pb_db, keys), tok(world, keys, "u_row")
    ui.ask(deps, token, "first question", session_id="c_row")
    ui.ask(deps, token, "second question", session_id="c_row")
    (item,) = get_list(client_of(world, pb_db, keys), token)["items"]
    assert (item["conversation_id"], item["title"], item["question_count"], item["saved"]) == (
        "c_row", "first question", 2, False)
    assert (item["scope_line"], item["value_text"], item["spark"]) == ("ZZSCOPE", "ZZKPI 987,654", [31337.0, 31338.0])
    assert item["date_text"] and item["kind_label"]


def test_the_list_searches_the_question_text_only(world, pb_db, keys):
    """CNV-8: any question of the chat; not the answer; % and _ are plain characters; q of 201 characters: 422."""
    deps, token = make_deps(world, pb_db, keys), tok(world, keys, "u_search")
    ui.ask(deps, token, "Alpha question", session_id="c_alpha")
    ui.ask(deps, token, "and the walrus 5%_x", session_id="c_alpha")
    ui.ask(deps, token, "Beta question", session_id="c_beta")
    client = client_of(world, pb_db, keys)

    def found(q):
        return sorted(i["conversation_id"] for i in get_list(client, token, q=q)["items"])

    assert found("question") == ["c_alpha", "c_beta"]
    assert found("WALRUS") == ["c_alpha"]
    assert found("5%_x") == ["c_alpha"]
    assert found("%") == ["c_alpha"] and found("_") == ["c_alpha"]
    assert found("ZZNARR") == [] and found("ZZHEAD") == []
    assert len(get_list(client, token, q="a" * 200)["items"]) == 0
    res = client.get("/conversations", params={"q": "a" * 201}, headers=auth(token))
    assert (res.status_code, res.json()) == (422, {"detail": "invalid_request"})


def test_a_chat_can_be_saved_and_the_list_filtered(world, pb_db, keys):
    """CNV-8: All / Saved; PUT saved."""
    deps, token = make_deps(world, pb_db, keys), tok(world, keys, "u_saved")
    ui.ask(deps, token, session_id="c_keep")
    ui.ask(deps, token, session_id="c_drop")
    client = client_of(world, pb_db, keys)
    res = put_saved(client, token, "c_keep", {"saved": True})
    assert (res.status_code, res.json()) == (200, {"saved": True})
    assert [i["conversation_id"] for i in get_list(client, token, saved=True)["items"]] == ["c_keep"]
    assert {i["conversation_id"]: i["saved"] for i in get_list(client, token)["items"]} == {
        "c_keep": True, "c_drop": False}
    assert get_turns(client, token, "c_keep")["saved"] is True
    ui.ask(deps, token, session_id="c_keep")                                # a new turn keeps the bookmark
    assert get_turns(client, token, "c_keep")["saved"] is True
    assert put_saved(client, token, "c_keep", {"saved": False}).json() == {"saved": False}
    assert get_list(client, token, saved=True)["items"] == []
    for bad in ({"saved": "perhaps"}, {"saved": True, "extra": 1}, {}):
        res = put_saved(client, token, "c_keep", bad)
        assert (res.status_code, res.json()) == (422, {"detail": "invalid_request"}), bad


def test_the_list_comes_in_pages_of_20(world, pb_db, keys):
    """CNV-8: 21 chats give 20 and 1."""
    deps, token = make_deps(world, pb_db, keys, route_card("acknowledge")), tok(world, keys, "u_many")
    for i in range(21):
        ui.ask(replace(deps, now=lambda i=i: ui.NOW + timedelta(minutes=i)), token, session_id=f"c_{i}")
    client = client_of(world, pb_db, keys)
    first = get_list(client, token)
    assert len(first["items"]) == 20 and first["next_cursor"]
    second = get_list(client, token, cursor=first["next_cursor"])
    assert len(second["items"]) == 1 and second.get("next_cursor") is None
    ids = [i["conversation_id"] for i in first["items"] + second["items"]]
    assert sorted(ids) == sorted(f"c_{i}" for i in range(21))


def test_old_answers_show_the_verdicts_of_the_user_only(world, pb_db, keys):
    """CNV-16."""
    deps, token = make_deps(world, pb_db, keys), tok(world, keys, "u_verdict")
    one = ui.ask(deps, token, session_id="c_verdict")
    two = ui.ask(deps, token, session_id="c_verdict")
    client = client_of(world, pb_db, keys)
    target = one.answers[0].verdict_target_id
    res = client.post("/verdict", json={"turn_id": one.turn_id, "verdict_target_id": target, "verdict": "correct"},
                      headers=auth(token))
    assert res.status_code == 200
    res = client.post("/verdict", json={"turn_id": two.turn_id, "verdict_target_id": two.answers[0].verdict_target_id,
                                        "verdict": "wrong_time"}, headers=auth(tok(world, keys, "u_stranger")))
    assert res.status_code == 200                                    # stored for the stranger, never shown here
    assert [t["verdicts"] for t in get_turns(client, token, "c_verdict")["turns"]] == [{target: "correct"}, {}]


# ================================================================ routes and row security: API, UI-12, UI-13
ROUTES = [("get", "/conversations", None), ("get", "/conversations/c_x/turns", None),
          ("put", "/conversations/c_x/saved", {"saved": True})]


@pytest.mark.parametrize("method, path, body", ROUTES, ids=["list", "turns", "saved"])
def test_each_route_checks_the_token_and_the_grants(world, pb_db, keys, method, path, body):
    """API: 401 without a token, 403 no_access with zero grants."""
    client = client_of(world, pb_db, keys)
    kw = {"json": body} if body else {}
    res = client.request(method.upper(), path, **kw)
    assert (res.status_code, res.json()) == (401, {"detail": "unauthorized"})
    res = client.request(method.upper(), path, headers=auth(tok(world, keys, roles=[NO_GRANT])), **kw)
    assert (res.status_code, res.json()) == (403, {"detail": "no_access"})


def test_another_user_and_another_tenant_get_404_and_an_empty_list(world, own_world, pb_db, keys):
    """API, 2.2: the same body as for a chat that does not exist."""
    owner = tok(world, keys, "u_private")
    ui.ask(make_deps(world, pb_db, keys), owner, session_id="c_private")
    client = client_of(world, pb_db, keys)
    assert len(get_turns(client, owner, "c_private")["turns"]) == 1                    # control
    strangers = {"user": tok(world, keys, "u_private_2"), "tenant": tok(own_world, keys, "u_private")}
    for who, token in strangers.items():
        assert get_list(client, token) == {"items": [], "next_cursor": None}, who
        assert get_list(client, token, q="total")["items"] == [], who
        for cid in ("c_private", "c_does_not_exist"):
            res = client.get(f"/conversations/{cid}/turns", headers=auth(token))
            assert (res.status_code, res.json()) == (404, {"detail": "not_found"}), (who, cid)
            res = put_saved(client, token, cid, {"saved": True})
            assert (res.status_code, res.json()) == (404, {"detail": "not_found"}), (who, cid)
    assert get_turns(client, owner, "c_private")["saved"] is False


@pytest.mark.parametrize("table", TABLES)
def test_row_security_with_tenant_and_user(world, own_world, pb_db, keys, admin_conn, table):
    """UI-12: forced row security, also when a query names no user."""
    ui.ask(make_deps(world, pb_db, keys), tok(world, keys, "u_rls"), session_id="c_rls")
    assert stored(admin_conn, table, world.tenant)
    assert admin_conn.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass",
                              (f"phase_b.{table}",)).fetchone() == (True, True)
    mine = f"SELECT count(*) FROM phase_b.{table} WHERE user_id = 'u_rls'"
    every = f"SELECT count(*) FROM phase_b.{table}"                        # no filter at all
    with connect.connect_app(pb_db) as conn:
        with user_scope(conn, world.tenant, "u_rls"):
            assert conn.execute(mine).fetchone()[0] > 0
        with user_scope(conn, world.tenant, "u_rls_2"):
            assert conn.execute(every).fetchone()[0] == 0
        try:                                                  # no grant to change a row is as good as 0 rows
            with user_scope(conn, world.tenant, "u_rls_2"):
                assert conn.execute(f"UPDATE phase_b.{table} SET tenant_id = tenant_id").rowcount == 0
        except psycopg.errors.InsufficientPrivilege:
            pass
        with user_scope(conn, own_world.tenant, "u_rls"):
            assert conn.execute(every).fetchone()[0] == 0
        with connect.tenant_scope(conn, world.tenant):                     # tenant set, user not set
            assert conn.execute(every).fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):          # a row cannot be given to another user
            with user_scope(conn, world.tenant, "u_rls"):
                conn.execute(f"UPDATE phase_b.{table} SET user_id = 'u_rls_2'")


def test_delete_a_client_removes_both_tables(own_world, world, pb_db, keys, admin_conn):
    """UI-13."""
    ui.ask(make_deps(own_world, pb_db, keys), tok(own_world, keys), session_id="c_gone")
    ui.ask(make_deps(world, pb_db, keys), tok(world, keys, "u_stays"), session_id="c_stays")
    assert all(stored(admin_conn, t, own_world.tenant) for t in TABLES)
    result = dt.delete_tenant(admin_conn, own_world.tenant, langfuse_delete=lambda t: None)
    assert all(result["deleted"].get(f"phase_b.{t}", 0) > 0 for t in TABLES)
    assert [stored(admin_conn, t, own_world.tenant) for t in TABLES] == [[], []]
    assert all(stored(admin_conn, t, world.tenant) for t in TABLES)


def assert_nothing_leaks(world, pb_db, keys, uid, roles, resp):
    """The turn is hidden in turns, list, search and verdicts, and gives no base to a follow-up."""
    client, token = client_of(world, pb_db, keys), tok(world, keys, uid, roles)
    res = client.post("/verdict", json={"turn_id": resp.turn_id, "note": "ZZNOTE", "verdict": "correct",
                                        "verdict_target_id": resp.answers[0].verdict_target_id}, headers=auth(token))
    assert res.status_code == 200
    t = _now_sees(world, pb_db, keys, uid, roles)
    assert_hidden(t)
    assert t["question"] == ui.QUESTION and "ZZNOTE" not in json.dumps(t) and "ZZEVIDENCE" not in json.dumps(t)
    for params in ({}, {"q": "total"}):
        (item,) = get_list(client, token, **params)["items"]
        assert (item.get("scope_line"), item.get("value_text"), item.get("spark")) == (None, None, None)
        assert item["title"] == ui.QUESTION
        assert [m for m in (*MARKS, "ZZNOTE") if m in json.dumps(item)] == []
    # last, because it adds a turn
    card, prompt = _follow(world, pb_db, keys, uid, FollowUpEdit(op="set_time_grain", grain="month"), roles=roles)
    assert (card.status, card.clarify_question) == ("clarify", followup.Q_FULL), card
    assert [m for m in (*MARKS, "ZZNOTE") if m in prompt] == []


# ================================================================ access to old answers: CNV-9, CNV-10
def _chat(world, pb_db, keys, uid, sq, roles=None, status="ok", **over):
    """One turn, seen as shown by its owner (the control of every test below)."""
    token = tok(world, keys, uid, roles)
    resp = ui.ask(make_deps(world, pb_db, keys, sq, **over), token, session_id=f"c_{uid}")
    assert resp.answers[0].status == status, resp.answers[0]
    (t,) = get_turns(client_of(world, pb_db, keys), token, f"c_{uid}")["turns"]
    assert_shown(t)
    assert t["response"] == doc_of_response(resp)
    return resp


def _now_sees(world, pb_db, keys, uid, roles=None):
    (t,) = get_turns(client_of(world, pb_db, keys), tok(world, keys, uid, roles), f"c_{uid}")["turns"]
    return t


def test_a_lost_member_hides_the_turn_in_turns_list_search_and_access(world, pb_db, keys):
    """CNV-9: no value, question of the planner, number or small chart; the question of the user stays."""
    resp = _chat(world, pb_db, keys, "u_lost", card_of(world, dimensions=[TIER]))
    deps = make_deps(world, pb_db, keys)
    ctx = ctx_of(world, pb_db, "u_lost", [BLK])
    record = deps.conversations.read_turn(ctx_of(world, pb_db, "u_lost"), resp.turn_id)
    assert record is not None and deps.access.allowed(ctx, record.access) is False      # the evidence route asks this
    assert_nothing_leaks(world, pb_db, keys, "u_lost", [BLK], resp)


def test_a_changed_row_right_hides_the_turn(own_world, pb_db, keys):
    """CNV-9: the row rule of role_a changes in version 2; the role name stays."""
    world = own_world
    resp = _chat(world, pb_db, keys, "u_rows", card_of(world), roles=["role_a"])
    republish(world, pb_db, lambda d: h.tenant(d)["row_grants"][0].update(values=["code_1"]))
    assert_nothing_leaks(world, pb_db, keys, "u_rows", ["role_a"], resp)


def test_a_removed_role_hides_the_turn(world, pb_db, keys):
    """CNV-9: all rows before, only the row grants of role_a now."""
    resp = _chat(world, pb_db, keys, "u_role", card_of(world), roles=["role_all", "role_a"])
    assert_nothing_leaks(world, pb_db, keys, "u_role", ["role_a"], resp)


def test_a_masked_member_hides_the_turn(own_world, pb_db, keys):
    """CNV-9: the member is now more protected."""
    world = own_world
    resp = _chat(world, pb_db, keys, "u_mask", card_of(world, dimensions=[TIER]))
    republish(world, pb_db, lambda d: h.dim_ext(d, "segments_a", "tier").update(pii="mask"))
    assert_nothing_leaks(world, pb_db, keys, "u_mask", None, resp)


def test_a_removed_name_hides_the_turn(own_world, pb_db, keys):
    """CNV-9, Q-1: the right cannot be checked."""
    world = own_world
    _chat(world, pb_db, keys, "u_gone", card_of(world, dimensions=[TIER]))

    def without_tier(doc):
        for view in h.views(doc):
            view["dimensions"].remove(TIER)

    republish(world, pb_db, without_tier)
    assert_hidden(_now_sees(world, pb_db, keys, "u_gone"))


def test_a_new_model_version_alone_hides_nothing(own_world, pb_db, keys):
    """CNV-10."""
    world = own_world
    resp = _chat(world, pb_db, keys, "u_version", card_of(world, dimensions=[TIER]), roles=["role_a"])
    pub = republish(world, pb_db, lambda d: d.update(description="Synthetic model, version two"))
    assert ctx_of(world, pb_db, roles=["role_a"]).model_version == pub.version
    t = _now_sees(world, pb_db, keys, "u_version", ["role_a"])
    assert_shown(t)
    assert t["response"] == doc_of_response(resp)


@pytest.mark.parametrize("case", ["explain", "value_list_dimension", "value_list_filter"])
def test_explain_and_value_list_cards_record_their_members(world, pb_db, keys, case):
    """CNV-9: explained members; area, split and filter members of a value list."""
    over = {}
    if case == "explain":
        sq = route_card("explain", explain_members=[world.measure, TIER])
    else:
        dim, filters = (TIER, []) if case == "value_list_dimension" else (
            REGION, [Filter(member=TIER, op="eq", values=["tier_1"])])
        sq = route_card("distinct_values",
                        distinct_values=DistinctValuesRequest(view="view_a", dimension=dim, filters=filters))

        class Source:
            def fetch(self, **kw):
                return ["ZZVALUE"]

        over["distinct_for"] = lambda ctx, gctx: Source()
    _chat(world, pb_db, keys, f"u_{case}", sq, **over)
    assert_hidden(_now_sees(world, pb_db, keys, f"u_{case}", [BLK]))


def test_a_catalog_card_records_the_areas_it_lists(world, pb_db, keys):
    """CNV-9."""
    resp = _chat(world, pb_db, keys, "u_catalog", route_card("catalog_overview"))
    assert len(resp.answers[0].tables) == 2
    assert_hidden(_now_sees(world, pb_db, keys, "u_catalog", [ONE_AREA]))


@pytest.mark.parametrize("case", ["refused", "error", "acknowledge"])
def test_refused_error_and_acknowledge_cards_record_nothing(world, pb_db, keys, case):
    """CNV-9: they stay visible when the rights change."""
    roles, over, status = None, {}, "ok"
    sq = route_card("acknowledge")
    if case == "refused":
        roles, sq, status = [BLK], card_of(world, dimensions=[TIER]), "policy_denied"
    elif case == "error":
        class Broken(ui.FakeEngine):
            async def run(self, *a, **kw):
                raise RuntimeError("synthetic")
        over["engine"], sq, status = Broken(), card_of(world), "error"
    _chat(world, pb_db, keys, f"u_none_{case}", sq, roles=roles, status=status, **over)
    assert_shown(_now_sees(world, pb_db, keys, f"u_none_{case}", ["role_a"]))


def test_an_answer_with_a_hidden_default_filter_stays_visible_to_its_owner(pb_db, fixture_alpha, keys):
    """CNV-9: the default filter is on a plain column (not a member of the area) that the user never picked."""
    def mutate(doc):
        h.views(doc)[0]["ext"]["default_filters"] = [
            {"filter": {"member": "events_a.amount_a", "op": "gte", "values": [0]}, "overridable": False}]

    world = ui.make_world(fixture_alpha, pb_db, mutate)
    _chat(world, pb_db, keys, "u_default", card_of(world))


def test_a_member_of_a_default_filter_that_the_user_cannot_see_is_not_recorded(world, pb_db, keys):
    """CNV-9 at record / allowed: the run holds a filter on a blocked member (B7 refuses such a card today, so the run
    of a real turn is changed here). The owner may still see the answer."""
    seen = []

    class Spy(ModelAccess):
        def record(self, ctx, response, runs_by_card, planned=None):
            seen.append((response, runs_by_card, planned))
            return super().record(ctx, response, runs_by_card, planned)

    ui.ask(make_deps(world, pb_db, keys, access=Spy()), tok(world, keys, "u_blockdefault", [BLK]))
    (response, runs, planned), = seen
    hidden = Filter(member=TIER, op="neq", values=["tier_9"])
    runs = {card: [r.model_copy(update={"ir": r.ir.model_copy(update={"filters": [hidden]})}) for r in rs]
            for card, rs in runs.items()}
    assert runs["sq_1"]
    ctx = ctx_of(world, pb_db, "u_blockdefault", [BLK])
    record = ModelAccess().record(ctx, response, runs, planned)
    assert ModelAccess().allowed(ctx, record) is True


# ================================================================ follow-up in an old chat: CNV-12, CNV-13, CNV-14
def _follow(world, pb_db, keys, uid, *edits, roles=None, later=timedelta(days=120), engine=None):
    """A follow-up long after the session limit, with the real session store. -> (card, planner prompt)."""
    clock = ui.NOW + later
    deps = make_deps(world, pb_db, keys, script=follow_script(*edits), engine=engine)
    llm = Prompts(follow_script(*edits))
    deps = replace(deps, llm=llm, now=lambda: clock,
                   session=SessionStoreImpl(deps.store_connect, now=lambda: clock))
    resp = ui.ask(deps, tok(world, keys, uid, roles), "and by tier?", session_id=f"c_{uid}")
    return resp.answers[0], llm.prompts[0]


def _first(world, pb_db, keys, uid, sq=None, roles=None, engine=None):
    deps = make_deps(world, pb_db, keys, sq or card_of(world, time=LAST_MONTH), engine=engine)
    deps = replace(deps, session=SessionStoreImpl(deps.store_connect, now=lambda: ui.NOW))
    resp = ui.ask(deps, tok(world, keys, uid, roles), session_id=f"c_{uid}")
    assert resp.answers[0].status == "ok", resp.answers[0]
    return resp


def test_a_follow_up_after_the_session_limit_uses_the_stored_plan_and_its_dates(world, pb_db, keys):
    """CNV-12, CNV-13 (REL-4): 120 days later "last month" is still February 2025."""
    _first(world, pb_db, keys, "u_later")
    engine = SpyEngine()
    card, prompt = _follow(world, pb_db, keys, "u_later", GROUP_BY_TIER, engine=engine)
    assert card.status == "ok", card
    assert "ZZSPAN" in prompt
    (ir,) = engine.irs
    assert (ir.view, ir.measures, ir.dimensions) == ("view_a", ["events_a.measure_a"], [TIER])
    assert (ir.time.start, ir.time.end) == (date(2025, 2, 1), date(2025, 3, 1))


def test_a_new_turn_without_data_does_not_hide_the_stored_base(world, pb_db, keys):
    """CNV-12: after the session limit the user first gets a turn without data; the next follow-up still has its base."""
    _first(world, pb_db, keys, "u_thanks")
    clock = ui.NOW + timedelta(days=120)
    deps = make_deps(world, pb_db, keys, route_card("acknowledge"))
    deps = replace(deps, now=lambda: clock, session=SessionStoreImpl(deps.store_connect, now=lambda: clock))
    thanks = ui.ask(deps, tok(world, keys, "u_thanks"), "thanks", session_id="c_u_thanks")
    assert thanks.answers[0].route == "acknowledge"
    engine = SpyEngine()
    card, prompt = _follow(world, pb_db, keys, "u_thanks", GROUP_BY_TIER, engine=engine)
    assert card.status == "ok", card
    assert [(ir.dimensions, ir.time.start) for ir in engine.irs] == [([TIER], date(2025, 2, 1))]
    assert "ZZSPAN" in prompt and thanks.turn_id in prompt         # the new turn stays in the context


def test_model_version_and_policy_hash_do_not_block_a_stored_base(own_world, pb_db, keys):
    """CNV-12: a new version, and a role that blocks a member which the answer did not use."""
    world = own_world
    _first(world, pb_db, keys, "u_block")
    before = ctx_of(world, pb_db, "u_block")
    republish(world, pb_db, lambda d: d.update(description="Synthetic model, version two"))
    after = ctx_of(world, pb_db, "u_block", [BLK_B])
    assert (after.model_version, after.user.policy_hash != before.user.policy_hash) == (world.version + 1, True)
    engine = SpyEngine()
    card, _ = _follow(world, pb_db, keys, "u_block", GROUP_BY_TIER, roles=[BLK_B], engine=engine)
    assert card.status == "ok", card
    assert [ir.dimensions for ir in engine.irs] == [[TIER]]


def test_a_removed_name_asks_for_the_full_question(own_world, pb_db, keys):
    """CNV-14: the follow-up works before the removal and asks after it."""
    world = own_world
    _first(world, pb_db, keys, "u_name", card_of(world, dimensions=[TIER], time=LAST_MONTH))
    month = FollowUpEdit(op="set_period", time=TimeRange(kind="absolute", start=date(2025, 1, 1),
                                                         end=date(2025, 2, 1)))
    card, _ = _follow(world, pb_db, keys, "u_name", month)
    assert card.status == "ok", card

    def without_tier(doc):
        for view in h.views(doc):
            view["dimensions"].remove(TIER)

    republish(world, pb_db, without_tier)
    card, _ = _follow(world, pb_db, keys, "u_name", month)
    assert (card.status, card.clarify_question) == ("clarify", followup.Q_FULL), card


def test_a_comparison_has_no_base(pb_db, fixture_alpha, keys):
    """CNV-14: with the real engine (a comparison has two sides)."""
    from phase_b.engine.cube.process import CubeProcess
    from tests.step3b_common import engine_for

    world = ui.make_world(fixture_alpha, pb_db)
    proc = CubeProcess(fixture_alpha).start()
    runner = None
    try:
        engine, runner = engine_for(proc, fixture_alpha, pb_db)
        engine.register(world.tenant, world.version, world.manifest)
        _first(world, pb_db, keys, "u_compare",
               card_of(world, time=LAST_MONTH, compare=Compare(kind="previous_period")), engine=engine)
        token = tok(world, keys, "u_compare")
        (t,) = get_turns(client_of(world, pb_db, keys), token, "c_u_compare")["turns"]      # it is stored
        assert_shown(t)
        card, _ = _follow(world, pb_db, keys, "u_compare", GROUP_BY_TIER, engine=engine)
        assert (card.status, card.clarify_question) == ("clarify", followup.Q_FULL), card
    finally:
        if runner is not None:
            runner.close()
        proc.stop()


def test_the_planner_never_gets_the_text_of_a_hidden_turn(world, pb_db, keys):
    """CNV-14."""
    _first(world, pb_db, keys, "u_secret", card_of(world, dimensions=[TIER], time=LAST_MONTH))
    edit = FollowUpEdit(op="set_time_grain", grain="month")
    card, prompt = _follow(world, pb_db, keys, "u_secret", edit)
    assert card.status == "ok" and "ZZSPAN" in prompt, card                              # control
    card, prompt = _follow(world, pb_db, keys, "u_secret", edit, roles=[BLK], later=timedelta(days=240))
    assert (card.status, card.clarify_question) == ("clarify", followup.Q_FULL), card
    assert [m for m in MARKS if m in prompt] == []


def test_the_base_is_the_newest_turn_that_the_user_may_still_see(world, pb_db, keys):
    """CNV-12: the newest turn is hidden, an older one is not."""
    old = card_of(world, time=LAST_MONTH).model_copy(update={"question_span": "ZZOLD"})
    _first(world, pb_db, keys, "u_newest", old)
    _first(world, pb_db, keys, "u_newest", card_of(world, dimensions=[TIER], time=LAST_MONTH))
    engine = SpyEngine()
    card, prompt = _follow(world, pb_db, keys, "u_newest", FollowUpEdit(op="set_time_grain", grain="month"),
                           roles=[BLK], engine=engine)
    assert card.status == "ok", card
    assert "ZZOLD" in prompt and "ZZSPAN" not in prompt
    assert [(ir.dimensions, ir.time_grain) for ir in engine.irs] == [([], "month")]
