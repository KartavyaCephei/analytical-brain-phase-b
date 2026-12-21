"""v1.0 ops item 2: ask -> clarify card -> reply -> answer, through the API, with the REAL 4c run_turn /
resume_turn (TurnDeps built like tests/test_step4c_turn_e2e.py: recorded LLM, fake narrate, real store DB, real
Cube engine on the F-alpha fixture warehouse).

- /clarify resumes ONE time: b5.resume runs exactly once per reply (live bug: HTTP 500 on the reply).
- the reply gives 200 and the answer card; a second reply with the same state gives the fixed 403.
- the session_id of the reply reaches resume_turn, B1 and the S4 save.
- the UI client sends the session_id with a clarify reply.
Synthetic names only."""
from __future__ import annotations

import secrets

import pytest
from fastapi.testclient import TestClient

from phase_b.api.app import create_app
from phase_b.contracts.response import TurnResponse
from phase_b.flow import b1_load, b5_clarify, turn
from tests.test_step4c_turn_e2e import (  # noqa: F401  (fixtures: keys, _auth_env)
    QUESTION, Harness, _auth_env, _clarify_card, _make_world, _state_payload, cards, keys, script)
from ui_b import client as uc


@pytest.fixture(scope="module")
def alpha_world(pb_db, fixture_alpha):
    w = _make_world("alpha", fixture_alpha, pb_db)
    try:
        yield w
    finally:
        w.runner.close()
        w.proc.stop()


@pytest.fixture
def hx(alpha_world, monkeypatch, pb_db, keys):
    return Harness(alpha_world, monkeypatch, pb_db, keys)


class SavedSessions:
    """A session store that keeps the session_id of every save (the 4c MemorySessionStore drops it)."""

    def __init__(self):
        self.saved: list[str | None] = []

    def save_turn(self, ctx, *, session_id, **kw):
        self.saved.append(session_id)


def _served(hx) -> TestClient:
    """The served app: real run_turn / resume_turn; the LLM plays one clarify card for /ask."""
    deps = hx.deps(script(_clarify_card(hx, 1)))
    return TestClient(create_app(dbname=hx.pb_db, public_key=hx.keys.pub, turn_deps=deps,
                                 span_exporter=lambda s: None))


def _hdr(hx, uid="user_1"):
    return {"Authorization": f"Bearer {hx.token(uid=uid)}"}


def _count_resume(monkeypatch) -> list:
    calls, real = [], b5_clarify.resume

    def spy(*a, **kw):
        calls.append(a[2] if len(a) > 2 else kw.get("clarify_state_id"))
        return real(*a, **kw)
    monkeypatch.setattr(b5_clarify, "resume", spy)
    return calls


def test_ask_clarify_reply_answer_through_the_api(hx, monkeypatch):
    hx.session = SavedSessions()
    c = _served(hx)
    session_id = f"sess_{secrets.token_hex(4)}"
    r = c.post("/ask", json={"question": QUESTION, "session_id": session_id}, headers=_hdr(hx))
    assert r.status_code == 200
    card = cards(TurnResponse.model_validate(r.json()))["sq_1"]
    assert card.status == "clarify" and card.clarify_state_id
    assert [o.label for o in card.clarify_options] == ["option_one", "option_two"]

    loads, real_load = [], b1_load.load

    def load_spy(conn, user, **kw):
        loads.append(kw.get("session_id"))
        return real_load(conn, user, **kw)
    monkeypatch.setattr(b1_load, "load", load_spy)
    resumes = _count_resume(monkeypatch)
    reply = c.post("/clarify", json={"clarify_state_id": card.clarify_state_id, "option_index": 1,
                                     "session_id": session_id}, headers=_hdr(hx))
    assert reply.status_code == 200, reply.json()
    ans = cards(TurnResponse.model_validate(reply.json()))["sq_1"]
    assert ans.status == "ok" and ans.route == "data"
    assert resumes == [card.clarify_state_id], "the reply must resume the state exactly once"
    assert loads == [session_id]
    assert hx.session.saved == [session_id, session_id]           # the ask and the reply, same session
    assert "used" in _state_payload(hx, card.clarify_state_id)     # consumed (tombstone)

    again = c.post("/clarify", json={"clarify_state_id": card.clarify_state_id, "option_index": 1,
                                     "session_id": session_id}, headers=_hdr(hx))
    assert again.status_code == 403 and again.json() == {"detail": "invalid_clarify_state"}


def test_a_reply_by_another_user_is_403_and_leaves_the_state_usable(hx):
    c = _served(hx)
    r = c.post("/ask", json={"question": QUESTION}, headers=_hdr(hx))
    sid = cards(TurnResponse.model_validate(r.json()))["sq_1"].clarify_state_id
    other = c.post("/clarify", json={"clarify_state_id": sid, "option_index": 0}, headers=_hdr(hx, "user_2"))
    assert other.status_code == 403 and other.json() == {"detail": "invalid_clarify_state"}
    own = c.post("/clarify", json={"clarify_state_id": sid, "option_index": 0}, headers=_hdr(hx))
    assert own.status_code == 200
    assert cards(TurnResponse.model_validate(own.json()))["sq_1"].status == "ok"


def test_the_ui_client_sends_the_session_id_with_a_reply(hx):
    hx.session = SavedSessions()
    api = _served(hx)
    session_id = f"sess_{secrets.token_hex(4)}"
    ui = uc.ApiClient("http://testserver", hx.token(), http=api)
    first = ui.ask(QUESTION, session_id)
    sid = cards(first)["sq_1"].clarify_state_id
    resp = ui.clarify(sid, option_index=1, session_id=session_id)
    assert cards(resp)["sq_1"].status == "ok"
    assert hx.session.saved == [session_id, session_id]
