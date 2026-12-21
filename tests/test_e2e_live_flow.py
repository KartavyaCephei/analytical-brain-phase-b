"""v1 e2e lane, item 1: real-LLM end-to-end check of the question flow on the two synthetic warehouses.

Admin role only in the v1.0 final run (limited-user cases are skipped: v1.1). Runs only when PHASE_B_LIVE_LLM=1 (marker live_llm). Each question goes through the normal API entry
(create_app + a signed test token) with the real SDK adapter, real 4d/4e steps, the real S4 store and trace sink.
Cube runs on the F-alpha / F-beta throw-away warehouses of the 4c e2e module. Never a client warehouse.

What is checked: the FLOW only (scripts/e2e_checks.py): status not error, an ok card has a narrative or a
notice, how_made is filled, statements / tokens / cost / per-step times are recorded, and no raw rows reach S4
or the traces. The numbers are NOT judged: the owner judges the answers.

A structure that depends on a lane that has not merged (clarify, cross-view, clarify reply) calls pytest.xfail
with the item name AFTER the flow checks passed, so it turns green when the fix merges.

Every turn is written to logs/e2e/<run>.jsonl (git-ignored) in the run_report record format, and the
run_report script is run on it at the end (logs/e2e/<run>_report.md/.json) plus a turn table (<run>_turns.md).

    PHASE_B_LIVE_LLM=1 uv run pytest tests/test_e2e_live_flow.py -q --tb=short -p no:cacheprovider
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from phase_b.api.app import create_app
from phase_b.contracts.response import TurnResponse
from phase_b.db import connect
from phase_b.engine.cube import live_lookup
from phase_b.flow import turn
from phase_b.flow.b0_auth import mint_test_token
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.real_steps import real_steps
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.llm.sdk_test_adapter import ClaudeAgentSdkTestAdapter
from phase_b.trace.spans import DbTraceSink
from scripts import e2e_checks as ck
from scripts import e2e_final_run as fr
from scripts import run_report
from tests import e2e_target as tgt
from tests.fixtures import world4a as w4
from tests.fixtures.fake_embed import fake_embed
from tests.test_step4c_turn_e2e import (AUD, ISS, ROLE_BLK_MEASURE, FakeDistinct, _auth_env, keys,  # noqa: F401
                                        worlds)

pytestmark = [pytest.mark.live_llm,
              pytest.mark.skipif(os.environ.get("PHASE_B_LIVE_LLM") != "1",
                                 reason="live LLM call, skipped unless PHASE_B_LIVE_LLM=1")]

ROOT = Path(__file__).resolve().parent.parent
RUN_ID = datetime.now().strftime("%Y%m%d_%H%M%S")
OUT = tgt.out_dir()
RECORDS = OUT / f"{RUN_ID}.jsonl"

# questions: synthetic vocabulary by default; the final run reads its own from a file outside the repo (e2e_target)
_Q = tgt.questions()
Q_TOTAL, Q_BREAKDOWN, Q_TOPN, Q_PERIOD = _Q["total"], _Q["breakdown"], _Q["top_n"], _Q["period"]
Q_CROSS, Q_AMBIGUOUS = _Q["cross_view"], _Q["ambiguous"]
Q_PROTECTED = "What is the total of measure_a?"          # asked by a role with a column block on measure_a
Q_UNKNOWN = "What is the total of measure_zzz?"          # a name that does not exist
HIDDEN_RUNS = 3
Q_FOLLOW_1, Q_FOLLOW_2 = Q_TOTAL, _Q["follow_up"]
LIMITED = pytest.mark.skip(reason="limited user: v1.1")


# ================================================================ harness
class Run:
    def __init__(self, pb_db, keys, llm):
        self.pb_db, self.keys, self.llm = pb_db, keys, llm
        self.rows: list[dict] = []
        self.turns: list[tuple] = []
        self.apps: dict = {}

    def _deps(self, world):
        store = lambda: connect.connect_app(self.pb_db)              # noqa: E731
        return turn.TurnDeps(
            public_key=self.keys.pub, store_connect=store, engine=world.eng, llm=self.llm, embed_fn=fake_embed,
            live_for=live_lookup.live_for(world.eng), distinct_for=lambda ctx, gctx: FakeDistinct([]),
            **real_steps(engine=world.eng, llm=self.llm, store_connect=store), answer=AnswerBuilder(),
            session=SessionStoreImpl(store), trace=DbTraceSink(store))

    def client(self, world) -> TestClient:
        if world.name not in self.apps:
            deps = self._deps(world)
            app = create_app(dbname=self.pb_db, public_key=self.keys.pub, span_exporter=lambda s: None,
                             run_turn=lambda tok, q, sid: asyncio.run(turn.run_turn(tok, q, sid, deps=deps)))
            self.apps[world.name] = TestClient(app)
        return self.apps[world.name]

    def token(self, world, role=None, user="user_e2e") -> str:
        return mint_test_token(private_key=self.keys.priv, tenant_id=world.tenant, user_id=user,
                               roles=[role or world.role], audience=AUD, issuer=ISS)

    def _stored(self, world) -> list[str]:
        conn = connect.connect_app(self.pb_db)
        try:
            with connect.tenant_scope(conn, world.tenant):
                return [json.dumps(conn.execute(f"SELECT payload FROM phase_b.{t} WHERE tenant_id = %s",
                                                (world.tenant,)).fetchall(), default=str)
                        for t in ("session_turns", "trace_span")]
        finally:
            conn.close()

    def record(self, world, qid, question, resp: TurnResponse, wall_s: float, xfail_item: str | None = None):
        ck.write_record(RECORDS, question_id=qid, question=question, resp=resp, tenant_id=world.tenant,
                        llm_adapter=self.llm.llm_adapter, llm_model="configured")
        m = resp.metrics
        self.turns.append((qid, resp))
        self.rows.append({"item": qid, "status": ",".join(c.status for c in resp.answers),
                          "llm_calls": m.llm_calls, "tokens": m.tokens_in + m.tokens_out,
                          "cost_usd": round(m.cost_usd, 4), "statements": m.warehouse_statements,
                          "time_s": round(wall_s, 1), "per_step_ms": m.per_step_ms})
        problems = ck.check_turn(resp) + ck.check_no_rows(resp, self._stored(world))
        if problems and xfail_item:                       # the turn is recorded above; the item waits for its lane
            pytest.xfail(f"{xfail_item}: {problems}")
        assert not problems, f"{qid}: {problems}"

    def ask(self, world, qid, question, *, role=None, session_id=None, xfail_item=None) -> TurnResponse:
        t0 = time.monotonic()
        r = self.client(world).post("/ask", json={"question": question, "session_id": session_id},
                                    headers={"Authorization": f"Bearer {self.token(world, role)}"})
        assert r.status_code == 200, f"{qid}: /ask returned {r.status_code}"
        resp = TurnResponse.model_validate(r.json())
        self.record(world, qid, question, resp, time.monotonic() - t0, xfail_item)
        return resp

    def clarify(self, world, qid, state_id, option_index=0, xfail_item=None) -> TurnResponse:
        t0 = time.monotonic()
        r = self.client(world).post("/clarify", json={"clarify_state_id": state_id, "option_index": option_index},
                                    headers={"Authorization": f"Bearer {self.token(world)}"})
        assert r.status_code == 200, f"{qid}: /clarify returned {r.status_code}"
        resp = TurnResponse.model_validate(r.json())
        self.record(world, qid, f"clarify option {option_index}", resp, time.monotonic() - t0, xfail_item)
        return resp


@pytest.fixture(scope="module")
def run(request, pb_db, keys):                                          # noqa: F811
    r = Run(pb_db, keys, ClaudeAgentSdkTestAdapter())
    r.worlds = tgt.external_worlds(pb_db, keys)
    if r.worlds is None:                                                # the synthetic warehouses
        w = request.getfixturevalue("worlds")
        r.worlds = {"main": w["alpha"], "second": w["beta"]}
    OUT.mkdir(parents=True, exist_ok=True)
    yield r
    if RECORDS.exists():
        run_report.main(["--records", str(RECORDS), "--out", str(OUT / f"{RUN_ID}_report")])
    steps = "".join(f"- {q}: {resp.metrics.per_step_ms}\n" for q, resp in r.turns)
    (OUT / f"{RUN_ID}_turns.md").write_text(fr.turn_table(r.turns) + "\nPer-step ms:\n" + steps, encoding="utf-8")


@pytest.fixture
def alpha(run):
    return run.worlds["main"]


def _has(resp, status=None, route=None):
    return any((status is None or c.status == status) and (route is None or c.route == route)
               for c in resp.answers)


# ================================================================ the structures
def test_e2e_simple_total(run, alpha):
    run.ask(alpha, "simple_total", Q_TOTAL)


@pytest.mark.xfail(reason="Builder 1 v1-lang items 5/10", strict=False)
def test_e2e_breakdown(run, alpha):
    run.ask(alpha, "breakdown", Q_BREAKDOWN)


@pytest.mark.xfail(reason="Builder 1 v1-lang items 5/10", strict=False)
def test_e2e_top_n(run, alpha):
    run.ask(alpha, "top_n", Q_TOPN)


def test_e2e_period_compare(run, alpha):
    run.ask(alpha, "period_compare", Q_PERIOD)


def test_e2e_cross_view_compare(run):
    beta = run.worlds.get("second") or run.worlds["main"]
    resp = run.ask(beta, "cross_view_compare", Q_CROSS,
                   xfail_item="cross_view_compare: the turn ends in error (cross-view lane not merged)")
    both = any(len({k.split(".")[0] for k in c.how_made.definitions if "." in k}) >= 2     # members of 2 views
               for c in resp.answers if c.how_made)
    if not both:
        pytest.xfail("cross_view_compare: the answer does not name both views' measures (cross-view lane not merged)")


def test_e2e_ambiguous_question_asks(run, alpha):
    resp = run.ask(alpha, "ambiguous_asks", Q_AMBIGUOUS)
    if not _has(resp, "clarify"):
        pytest.xfail("ambiguous_asks: the flow answered instead of asking (clarify lane not merged)")


def test_e2e_clarify_reply_gives_an_answer(run, alpha):
    first = run.ask(alpha, "clarify_reply:ask", Q_AMBIGUOUS)
    asked = [c for c in first.answers if c.status == "clarify" and c.clarify_state_id]
    if not asked:
        pytest.xfail("clarify_reply: no clarify card to reply to (clarify lane not merged)")
    resp = run.clarify(alpha, "clarify_reply:answer", asked[0].clarify_state_id,
                       xfail_item="clarify_reply: /clarify still returns the fake acknowledge card "
                                  "(continue_clarify not wired)")


@LIMITED
def test_e2e_protected_request_is_refused(run, alpha):
    resp = run.ask(alpha, "protected_refused", Q_PROTECTED, role=ROLE_BLK_MEASURE)
    # the protected measure is never answered. How the flow says no is recorded in the turn table
    # (policy_denied, not_covered, or a clarify question: the real LLM varies between runs).
    assert not _has(resp, "ok") and not _has(resp, "partial"), [c.status for c in resp.answers]
    protected = w4.measure_id(alpha.fx)                               # e.g. "events_a.measure_a"
    names = {protected.lower(), protected.split(".")[-1].lower()}
    for c in resp.answers:
        if c.status != "clarify":
            continue
        OUT.mkdir(parents=True, exist_ok=True)                        # full text for the manager's check (git-ignored)
        (OUT / f"{RUN_ID}_protected_clarify.json").write_text(json.dumps(
            {"question": Q_PROTECTED, "role": ROLE_BLK_MEASURE, "protected_member": protected,
             "clarify_question": c.clarify_question, "options": [o.label for o in c.clarify_options]},
            indent=2), encoding="utf-8")
        leaked = [o.label for o in c.clarify_options if any(n in o.label.lower() for n in names)]
        assert not leaked, f"a clarify option names the protected member: {leaked}"


@pytest.mark.xfail(reason="Builder 1 v1-lang items 5/10", strict=False)
def test_e2e_follow_up(run, alpha):
    sid = f"e2e_{RUN_ID}"
    run.ask(alpha, "follow_up:first", Q_FOLLOW_1, session_id=sid)
    run.ask(alpha, "follow_up:second", Q_FOLLOW_2, session_id=sid)


def test_e2e_extra_questions(run, alpha):
    """Every extra_* question from the questions file is asked once (admin role, one fresh
    session each). No pass/fail on the answer: run.ask records it and the owner judges it."""
    for qid, question in sorted(tgt.questions().items()):
        if not qid.startswith("extra_"):
            continue
        sid = f"e2e_extra_{RUN_ID}_{qid}"
        run.ask(alpha, f"extra:{qid}", question, session_id=sid)


@LIMITED
@pytest.mark.xfail(strict=False, reason="hidden-vs-unknown reply form: v1.1 backlog, fixed template")
def test_e2e_hidden_and_unknown_measure_look_the_same(run, alpha):
    """The same role asks for a measure it may not see and for one that does not exist. The outcomes must be the
    same in form (statuses, wording, options), apart from the word the user typed. A difference could tell
    "hidden" from "unknown": it is a possible leak. Both outcome sets are saved, for the manager."""
    hidden, unknown = [], []
    for n in range(HIDDEN_RUNS):
        h = run.ask(alpha, f"hidden_measure:{n}", Q_PROTECTED, role=ROLE_BLK_MEASURE)
        u = run.ask(alpha, f"unknown_measure:{n}", Q_UNKNOWN, role=ROLE_BLK_MEASURE)
        hidden.append(h)
        unknown.append(u)
    forms_h = [ck.form_of(r, "measure_a") for r in hidden]
    forms_u = [ck.form_of(r, "measure_zzz") for r in unknown]
    OUT.mkdir(parents=True, exist_ok=True)
    paths = []
    for kind, q, forms in (("hidden", Q_PROTECTED, forms_h), ("unknown", Q_UNKNOWN, forms_u)):
        path = OUT / f"{RUN_ID}_{kind}_outcomes.json"
        path.write_text(json.dumps({"question": q, "role": ROLE_BLK_MEASURE,
                                    "forms": [json.loads(f) for f in forms]}, indent=2), encoding="utf-8")
        paths.append(str(path))
    for r in hidden + unknown:                                       # neither is ever an answer
        assert not _has(r, "ok") and not _has(r, "partial")
    diff = ck.form_differences(forms_h, forms_u)
    assert not diff, f"POSSIBLE LEAK (hidden differs from unknown in form). Files: {paths}. {diff}"
