"""Step 14 (spec block EF 5.4): the three conversation routes against a small in-memory store.

Real parts: auth, B1, the routes, the verdicts table. Fake parts: the store and the access check. Synthetic names."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from phase_b.db import connect
from phase_b.flow import turn
from phase_b.offline import verdict as verdicts
from tests import ui_common as ui

NOON = datetime(2025, 3, 15, 12, 0, tzinfo=timezone.utc)


class MemoryStore:
    """The interface of db/conversations.py. Chats by (tenant, user)."""
    def __init__(self):
        self.rows, self.turns, self.calls = {}, {}, []

    def add(self, ctx_key, cid, turns=(), **row):
        base = {"conversation_id": cid, "title": "first question", "saved": False, "turn_count": len(turns),
                "last_at": NOON, "last_summary": {"kind_label": "Number", "scope_line": "ZZSCOPE",
                                                  "value_text": "ZZKPI", "spark": [1.0, 2.0]},
                "last_access": {"ok": True}}
        self.rows.setdefault(ctx_key, {})[cid] = {**base, **row}
        self.turns[(*ctx_key, cid)] = list(turns)

    def list_page(self, ctx, *, saved=False, q=None, cursor=None, limit=20):
        self.calls.append(("list", saved, q, cursor, limit))
        if cursor == "bad":
            raise ValueError("cursor")
        rows = list(self.rows.get((ctx.tenant_id, ctx.user.user_id), {}).values())
        return rows[:limit], "next" if len(rows) > limit else None

    def turns_page(self, ctx, conversation_id, before_seq=None, limit=10):
        self.calls.append(("turns", conversation_id, before_seq, limit))
        key = (ctx.tenant_id, ctx.user.user_id)
        row = self.rows.get(key, {}).get(conversation_id)
        if row is None:
            return None
        return {"conversation_id": conversation_id, "saved": row["saved"],
                "turns": self.turns[(*key, conversation_id)], "older_before_seq": None}

    def set_saved(self, ctx, conversation_id, saved):
        row = self.rows.get((ctx.tenant_id, ctx.user.user_id), {}).get(conversation_id)
        if row is None:
            return None
        row["saved"] = saved
        return saved


class OkAccess:
    def record(self, *a):
        return {}

    def allowed(self, ctx, record):
        return record.get("ok") is True


def _script(world):
    return ui.plan_script(ui.sq(1, plans=[world.ir()]))      # no turn runs here


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


@pytest.fixture(scope="module")
def world(pb_db, fixture_alpha):
    return ui.make_world(fixture_alpha, pb_db)


@pytest.fixture
def env(world, pb_db, keys):
    """-> (client, store, user id, headers). Each test has its own user."""
    store, uid = MemoryStore(), "u_" + uuid.uuid4().hex[:8]
    deps = ui.make_deps(world, pb_db, keys.pub, _script(world), conversations=store, access=OkAccess())
    return ui.served(pb_db, keys.pub, deps), store, uid, _auth(world, keys, uid)


def _auth(world, keys, uid, **claims):
    return {"Authorization": "Bearer " + ui.mint_test_token(
        private_key=keys.priv, tenant_id=world.tenant, user_id=uid, roles=[world.role], audience=ui.AUD,
        issuer=ui.ISS, **claims)}


def a_turn(seq, ok=True, created_at=NOON, **response):
    tid = uuid.uuid4().hex
    return {"seq": seq, "record": {"turn_id": tid, "question": f"question {seq}", "created_at": created_at,
                                   "response": {"turn_id": tid, "zz_unknown_key": 1, **response},
                                   "access": {"ok": ok}}}


BAD = (422, {"detail": "invalid_request"})
NOT_FOUND = (404, {"detail": "not_found"})


def reply(res):
    return res.status_code, res.json()


@pytest.mark.parametrize("path", [
    "/conversations?cursor=bad", "/conversations?saved=perhaps", "/conversations?zz=1",
    "/conversations?q=" + "a" * 201, "/conversations?q=%00",
    "/conversations/c1/turns?before_seq=abc", "/conversations/c1/turns?before_seq=0",
    "/conversations/c1/turns?before_seq=99999999999999999999"])
def test_bad_parameters_are_422_after_auth(env, path):
    client, _, _, headers = env
    assert reply(client.get(path, headers=headers)) == BAD
    assert reply(client.get(path)) == (401, {"detail": "unauthorized"})


def test_the_parameters_reach_the_store(env):
    client, store, uid, headers = env
    assert reply(client.get("/conversations", headers=headers)) == (200, {"items": [], "next_cursor": None})
    client.get("/conversations?saved=true&q=word&cursor=abc", headers=headers)
    assert store.calls == [("list", False, None, None, 20), ("list", True, "word", "abc", 20)]


def test_turns_and_saved_of_an_unknown_chat_are_404(env):
    client, _, _, headers = env
    assert reply(client.get("/conversations/c_none/turns", headers=headers)) == NOT_FOUND
    assert reply(client.put("/conversations/c_none/saved", json={"saved": True}, headers=headers)) == NOT_FOUND


def test_saved_is_set_and_unset(env, world):
    client, store, uid, headers = env
    store.add((world.tenant, uid), "c1")
    assert reply(client.put("/conversations/c1/saved", json={"saved": True}, headers=headers)) == (200, {"saved": True})
    assert reply(client.put("/conversations/c1/saved", json={"saved": False}, headers=headers)) == (
        200, {"saved": False})
    for bad in ({"saved": "perhaps"}, {"saved": True, "extra": 1}, {}):
        assert reply(client.put("/conversations/c1/saved", json=bad, headers=headers)) == BAD, bad


def test_a_list_row_and_a_hidden_list_row(env, world):
    client, store, uid, headers = env
    store.add((world.tenant, uid), "c_open", turns=[a_turn(1)])
    store.add((world.tenant, uid), "c_closed", last_access={"ok": False})
    shown, hidden = client.get("/conversations", headers=headers).json()["items"]
    assert shown == {"conversation_id": "c_open", "title": "first question", "date_text": "Mar 15, 2025",
                     "question_count": 1, "kind_label": "Number", "saved": False, "scope_line": "ZZSCOPE",
                     "value_text": "ZZKPI", "spark": [1.0, 2.0]}
    assert (hidden["scope_line"], hidden["value_text"], hidden["spark"]) == (None, None, None)
    assert (hidden["title"], hidden["kind_label"], hidden["date_text"]) == ("first question", "Number", "Mar 15, 2025")


def test_a_shown_turn_is_as_stored_and_a_hidden_turn_has_no_answer(env, world, pb_db):
    client, store, uid, headers = env
    turns = [a_turn(1, ok=False), a_turn(2), a_turn(3, created_at="2025-03-15T12:00:00+00:00")]
    store.add((world.tenant, uid), "c1", turns=turns)
    ids = [t["record"]["turn_id"] for t in turns]
    with connect.connect_app(pb_db) as conn:
        verdicts.record(conn, world.tenant, uid, ids[0], f"{ids[0]}:sq_1", "correct")      # hidden: never shown
        verdicts.record(conn, world.tenant, uid, ids[1], f"{ids[1]}:sq_1", "wrong_time")
        verdicts.record(conn, world.tenant, "u_stranger", ids[1], f"{ids[1]}:sq_2", "correct")
    body = client.get("/conversations/c1/turns", headers=headers).json()
    assert (body["conversation_id"], body["saved"], body["older_before_seq"]) == ("c1", False, None)
    hidden, shown, text_time = body["turns"]
    assert hidden == {"seq": 1, "turn_id": ids[0], "question": "question 1", "asked_at_text": shown["asked_at_text"],
                      "state": "hidden", "response": None, "verdicts": {}}
    assert shown["state"] == "shown" and shown["response"] == turns[1]["record"]["response"]
    assert shown["verdicts"] == {f"{ids[1]}:sq_1": "wrong_time"}
    assert shown["asked_at_text"].startswith("Mar 15, 2025, 12:00")
    assert text_time["asked_at_text"] == shown["asked_at_text"]
    assert store.calls[-1] == ("turns", "c1", None, 10)
    client.get("/conversations/c1/turns?before_seq=5", headers=headers)
    assert store.calls[-1] == ("turns", "c1", 5, 10)


def test_date_texts_use_the_time_zone_of_the_user(env, world, keys):
    client, store, uid, _ = env
    store.add((world.tenant, uid), "c1", turns=[a_turn(1)])
    headers = _auth(world, keys, uid, tz="Pacific/Auckland")
    assert client.get("/conversations", headers=headers).json()["items"][0]["date_text"] == "Mar 16, 2025"
    (t,) = client.get("/conversations/c1/turns", headers=headers).json()["turns"]
    assert t["asked_at_text"].startswith("Mar 16, 2025, 1:00")


def test_without_a_store_the_list_is_empty_and_a_chat_is_not_found(world, pb_db, keys):
    deps = ui.make_deps(world, pb_db, keys.pub, _script(world), conversations=turn.NoConversations())
    client, headers = ui.served(pb_db, keys.pub, deps), _auth(world, keys, "u_nostore")
    assert reply(client.get("/conversations", headers=headers)) == (200, {"items": [], "next_cursor": None})
    assert reply(client.get("/conversations/c1/turns", headers=headers)) == NOT_FOUND
    assert reply(client.put("/conversations/c1/saved", json={"saved": True}, headers=headers)) == NOT_FOUND
