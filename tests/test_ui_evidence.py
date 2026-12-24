"""Step 12 "Evidence" (spec block EF 5.2): GET /turns/{turn_id}/evidence. Every test goes through the public path: a
real turn with the real TurnEvidence, an in-memory conversation store, then the route. The form of the stored evidence
is not asserted. Synthetic names only; no live AI.

Also here: the small harness that tests/test_ui_progress.py shares (labels, store, fake engine, fake narrator)."""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest

from phase_b import config
from phase_b.contracts.ir import Filter, TimeRange
from phase_b.contracts.plan import ClarifyOption, FollowUp, FollowUpEdit, PlanOutput
from phase_b.contracts.response import TurnMetrics
from phase_b.contracts.run import VisualData, VisualSpec
from phase_b.contracts.ui import EvidenceReply, TurnRecord
from phase_b.db import connect
from phase_b.engine.base import EngineResult
from phase_b.flow import b0_auth, b1_load, turn
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.evidence import TurnEvidence, cost_text, time_text
from phase_b.flow.steps import Narration
from phase_b.index.s2 import StubLiveLookup
from phase_b.llm.fake_adapter import RecordedLLM
from phase_b.llm.recording import recorded
from tests import ui_common as ui
from tests.fixtures import helpers as h
from tests.test_items_personal_db import (BIG_SIZE, _crowd_card, _crowd_number, _markers, _data, _ir,  # noqa: F401
                                          ask as people_ask, keys as people_keys, place, ONE)

MEASURE, MEASURE_2, AREA, GRADE = "Alpha Amount", "Alpha Quantity", "Alpha Area", "Hidden Grade"
DEFINITION = "Sum of every amount of the invented events."
ROW_MARK, FILTER_MARK, PARAM_MARK = "ZZROWMARKER", "ZZHIDDENFILTER", "ZZPARAMMARKER"
LIMITED, NO_SQL = "role_ui_limited", "role_ui_nosql"
HIDDEN_WORDS = "A default filter set by your administrator was applied"
JANUARY = TimeRange(kind="absolute", start=date(2025, 1, 1), end=date(2025, 2, 1))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


# ================================================================ shared harness
def labels(doc):
    """Hand-written names, so that the expected texts do not come from the code."""
    for name, label in (("measure_a", MEASURE), ("measure_b", MEASURE_2)):
        h.metric(doc, "events_a", name)["display_name"] = label
    h.metric(doc, "events_a", "measure_a")["description"] = DEFINITION
    h.field(doc, "events_a", "region_code")["display_name"] = AREA
    h.field(doc, "segments_a", "tier")["display_name"] = GRADE
    h.tenant(doc)["roles"].append({"name": NO_SQL, "access_scope": "all_rows", "can_view_sql": False})


def limited(default_filter: bool):
    """A role that may not see segments_a.tier; with `default_filter`, the area filters on it."""
    def mutate(doc):
        labels(doc)
        h.tenant(doc)["roles"].append({"name": LIMITED, "access_scope": "all_rows",
                                       "column_blocks": ["segments_a.tier"]})
        if default_filter:
            h.views(doc)[0]["ext"]["default_filters"] = [
                {"filter": {"member": "segments_a.tier", "op": "neq", "values": [FILTER_MARK]}, "overridable": False}]
    return mutate


@pytest.fixture(scope="module")
def world(pb_db, fixture_alpha):
    return ui.make_world(fixture_alpha, pb_db, labels)


class MemoryStore:
    """The interface of db/conversations.py (ConversationStore), in memory. Stored as JSON, as the table does."""

    def __init__(self):
        self.rows: dict[tuple, str] = {}
        self.saved = threading.Event()

    def save(self, ctx, record):
        self.rows[ctx.tenant_id, ctx.user.user_id, record.turn_id] = record.model_dump_json()
        self.saved.set()

    def read_turn(self, ctx, turn_id):
        raw = self.rows.get((ctx.tenant_id, ctx.user.user_id, turn_id))
        return None if raw is None else TurnRecord.model_validate_json(raw)

    def base_turns(self, ctx, conversation_id):
        return []

    def records(self):
        return [TurnRecord.model_validate_json(r) for r in self.rows.values()]


class MemoryAccess:
    def __init__(self):
        self.ok = True

    def record(self, ctx, response, runs_by_card, planned=None):
        return {"areas": ["view_a"]}

    def allowed(self, ctx, record):
        return self.ok


class Engine:
    """A fake engine. The SQL names the measures, so a card can be recognised. `together`: the calls wait until that
    many are running (never longer than 10 s), so that the cards really run at the same time."""
    dialect = "postgres"

    def __init__(self, *, cached=False, together=1, sleep=0.0, values=(10.0,)):
        self.cached, self.together, self.sleep, self.values, self.calls = cached, together, sleep, values, 0

    async def run(self, ir, user, gctx, today=None):
        self.calls += 1
        deadline = time.monotonic() + 10
        while self.calls < self.together and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        await asyncio.sleep(self.sleep)
        columns = [*ir.dimensions, *ir.measures]
        row = tuple(["north"] * len(ir.dimensions) + [self.values[0]] * len(ir.measures))
        sql = "SELECT " + ", ".join(m.split(".")[1] for m in ir.measures) + " FROM fake WHERE x = %s"
        return EngineResult([row], columns, "ok", None, sql, [PARAM_MARK, ROW_MARK], from_cache=self.cached)


class Paid:
    """One AI call with a known or unknown cost."""

    def __init__(self, cost, model):
        self.cost, self.model = cost, model

    async def run(self, **kw):
        tokens = None if self.cost is None else 10
        return SimpleNamespace(input_tokens=tokens, output_tokens=tokens, reported_cost_usd=self.cost,
                               llm_model=self.model)


class AiNarrate:
    """A writer that calls the AI once per entry of `costs` (two entries: a retry)."""

    def __init__(self, costs=(0.5,), fail=False):
        self.costs, self.fail = costs, fail

    async def narrate(self, ctx, card, runs, shaped, question=""):
        for cost in self.costs:
            await recorded(Paid(cost, "model-writer"), "narrate", card=card.sub_question_id).run(model="model-writer")
        if self.fail:
            raise RuntimeError("writer failed")
        return Narration(text="The total is shown.", llm_calls=len(self.costs))


class Check:
    def __init__(self, result=True):
        self.result = result

    def check(self, ctx, narrative, runs, shaped, question=""):
        return self.result


def script(*sqs, cost=0.25) -> dict:
    out = ui.plan_script(*sqs)
    if cost is not None:
        out["cost_usd"] = cost
    return out


def one(world, **ir):
    return ui.sq(1, plans=[world.ir(**ir)])


def build(world, pb_db, keys, plan, *, engine=None, **change):
    store, access = MemoryStore(), MemoryAccess()
    deps = ui.make_deps(world, pb_db, keys.pub, plan, engine=engine or Engine(), evidence=TurnEvidence(),
                        conversations=store, access=access)
    return replace(deps, **change) if change else deps


def run(world, pb_db, keys, plan=None, *, role=None, question=ui.QUESTION, **kw):
    deps = build(world, pb_db, keys, plan or script(one(world)), **kw)
    return ui.ask(deps, ui.token(world, keys, role), question=question), deps


class Boom:
    dialect = "postgres"

    async def run(self, *a, **kw):
        raise AssertionError("opening the evidence must use no AI and no query")


def get(deps, pb_db, keys, turn_id, tok):
    client = ui.served(pb_db, keys.pub, replace(deps, llm=Boom(), engine=Boom()))
    return client.get(f"/turns/{turn_id}/evidence", headers={"Authorization": f"Bearer {tok}"} if tok else {})


def evidence(world, pb_db, keys, resp, deps, role=None) -> dict:
    res = get(deps, pb_db, keys, resp.turn_id, ui.token(world, keys, role))
    assert res.status_code == 200, (res.status_code, res.json())
    doc = EvidenceReply.model_validate(res.json()).model_dump(mode="json")        # optional keys: null
    assert doc["state"] == "shown" and doc["groups"], doc
    return doc


def steps(doc, card=None) -> dict[str, dict]:
    """kind -> step, of one card, or of the turn (card None)."""
    found = [s for g in doc["groups"] if g["sub_question_id"] == card for s in g["steps"]]
    return {s["kind"]: s for s in found}


def everything(doc) -> list[dict]:
    return [s for g in doc["groups"] for s in g["steps"]]


def words(doc) -> str:
    """Every text of the reply, without ids and the question of the user."""
    texts = [g["title"] for g in doc["groups"]]
    for s in everything(doc):
        texts += [s["title"], s["selection"] or "", s["why"]]
        texts += [f"{f['label']}: {f['text']}" for f in s["facts"]]
    return "\n".join(texts)


def facts(doc, label) -> str:
    return "\n".join(f["text"] for s in everything(doc) for f in s["facts"] if f["label"] == label)


def zero(text) -> bool:
    return text == "0.00 USD"


# ================================================================ the helpers (passes today)
def test_helpers_of_this_file_work(world, pb_db, keys, fixture_alpha):
    """Helpers: the labelled model publishes, a turn runs and is stored, the store is per user, an unknown role has no
    grants."""
    resp, deps = run(world, pb_db, keys)
    assert resp.answers[0].status == "ok", resp.answers[0]
    assert resp.answers[0].how_made.definitions["events_a.measure_a"] == DEFINITION
    record, = deps.conversations.records()
    assert record.turn_id == resp.turn_id and record.access == {"areas": ["view_a"]}

    def ctx(uid, role):
        token = ui.token(world, keys, role, uid=uid)
        with connect.connect_app(pb_db) as conn:
            user = b0_auth.verify_token(token, public_key=keys.pub, audit_conn=conn)
            return b1_load.load(conn, user)

    assert deps.conversations.read_turn(ctx("user_1", None), resp.turn_id) is not None
    assert deps.conversations.read_turn(ctx("user_2", None), resp.turn_id) is None
    with pytest.raises(b1_load.LoadRefused):
        ctx("user_1", "role_nobody")


# ================================================================ the route
def test_the_owner_opens_the_evidence_without_ai_or_query(world, pb_db, keys):
    """EVI-1: made during the turn, stored with it, opened with no AI and no query (both raise here)."""
    resp, deps = run(world, pb_db, keys)
    doc = evidence(world, pb_db, keys, resp, deps)
    assert (doc["turn_id"], doc["question"]) == (resp.turn_id, ui.QUESTION)
    record, = deps.conversations.records()
    assert record.evidence, "nothing was stored with the turn"
    assert evidence(world, pb_db, keys, resp, deps) == doc


def test_only_the_owner_of_the_turn_reads_it(world, pb_db, keys):
    """EVI-1, UI 2.2: 404 for another user and for an unknown turn (same body), 401, 403 without grants."""
    resp, deps = run(world, pb_db, keys)
    evidence(world, pb_db, keys, resp, deps)
    other = get(deps, pb_db, keys, resp.turn_id, ui.token(world, keys, uid="user_2"))
    unknown = get(deps, pb_db, keys, "no_such_turn", ui.token(world, keys))
    assert (other.status_code, other.json()) == (404, {"detail": "not_found"})
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "not_found"})
    anonymous = get(deps, pb_db, keys, resp.turn_id, None)
    assert (anonymous.status_code, anonymous.json()) == (401, {"detail": "unauthorized"})
    none = get(deps, pb_db, keys, resp.turn_id, ui.token(world, keys, "role_nobody"))
    assert (none.status_code, none.json()) == (403, {"detail": "no_access"})


def test_a_hidden_turn_shows_no_field_of_the_evidence(world, pb_db, keys):
    """EVI-1, CNV-9: when access is lost the state is hidden and no step, time or cost is sent."""
    resp, deps = run(world, pb_db, keys)
    evidence(world, pb_db, keys, resp, deps)
    deps.access.ok = False
    res = get(deps, pb_db, keys, resp.turn_id, ui.token(world, keys))
    assert res.status_code == 200, res.json()
    doc = res.json()
    assert (doc["state"], doc["turn_id"]) == ("hidden", resp.turn_id)
    assert not doc.get("groups") and not doc.get("total_time_text") and not doc.get("total_cost_text")
    assert MEASURE not in res.text and "SELECT" not in res.text


# ================================================================ the steps
def test_the_steps_of_one_data_card(world, pb_db, keys):
    """EVI-2: the titles of the spec, in the turn group and in the card group; no summary for one card."""
    resp, deps = run(world, pb_db, keys)
    doc = evidence(world, pb_db, keys, resp, deps)
    assert {k: s["title"] for k, s in steps(doc).items()} == {"interpret": "Interpret the question",
                                                             "search": "Find the names"}
    card = [(s["kind"], s["title"]) for g in doc["groups"] if g["sub_question_id"] == "sq_1" for s in g["steps"]]
    assert card == [("scope", "Set the data scope"), ("calculate", "Calculate the result"),
                    ("chart", "Choose the chart"), ("write", "Write the text"), ("check", "Check the numbers")]
    assert doc["parallel"] is False


def test_a_step_that_did_not_happen_is_absent(world, pb_db, keys):
    """EVI-2: no text, no check; a clarify card has no calculation, chart, text or check."""
    resp, deps = run(world, pb_db, keys, narrate=ui.TextNarrate(None))
    kinds = set(steps(evidence(world, pb_db, keys, resp, deps), "sq_1"))
    assert {"scope", "calculate", "chart"} <= kinds and "check" not in kinds

    patch = world.ir().model_dump(mode="json")
    ask = ui.sq(1, route="clarify", clarify_question="Which one?",
                clarify_options=[ClarifyOption(label="first one", ir_patch=patch),
                                 ClarifyOption(label="second one", ir_patch=patch)])
    resp, deps = run(world, pb_db, keys, script(ask))
    assert resp.answers[0].status == "clarify"
    doc = evidence(world, pb_db, keys, resp, deps)
    assert set(steps(doc)) == {"interpret", "search"}
    assert not {s["kind"] for s in everything(doc)} & {"calculate", "chart", "write", "check", "summary"}


def two_cards(world, pb_db, keys, **kw):
    plan = script(ui.sq(1, plans=[world.ir()]), ui.sq(2, plans=[world.ir(measures=["events_a.measure_b"])]))
    return run(world, pb_db, keys, plan, **kw)


def summarizer(cost, text="Both totals are shown."):
    async def summarize(ctx, cards, runs_by_card, shaped):
        await recorded(Paid(cost, "model-summary"), "summary").run(model="model-summary")
        return text, Narration(text=text, llm_calls=1, cost_usd=cost)
    return summarize


def test_two_parallel_cards_have_their_own_steps(world, pb_db, keys):
    """EVI-2, EVI-4: the cards run at the same time; each group holds only its own SQL and names."""
    resp, deps = two_cards(world, pb_db, keys, engine=Engine(together=2))
    doc = evidence(world, pb_db, keys, resp, deps)
    assert doc["parallel"] is True
    for card, mine, other in (("sq_1", "measure_a", "measure_b"), ("sq_2", "measure_b", "measure_a")):
        group = {"groups": [g for g in doc["groups"] if g["sub_question_id"] == card]}
        assert f"SELECT {mine} FROM fake" in words(group) and f"SELECT {other}" not in words(group)
        assert set(steps(doc, card)) == {"scope", "calculate", "chart", "write", "check"}


def test_the_summary_is_a_step_of_the_turn(world, pb_db, keys):
    """EVI-2, EVI-3: "Summary" when made, with its own model and cost."""
    resp, deps = two_cards(world, pb_db, keys, answer=AnswerBuilder(summarize=summarizer(1.0), now=lambda: ui.NOW))
    assert resp.turn_summary
    summary = steps(evidence(world, pb_db, keys, resp, deps))["summary"]
    assert (summary["title"], summary["ai"], summary["model"]) == ("Summary", True, "model-summary")
    assert summary["cost_text"] == "1.00 USD"


def test_two_turns_at_the_same_time_do_not_mix(world, pb_db, keys):
    """EVI-1, EVI-2: one recorder serves every turn; two turns of two cards each, all four running together."""
    engine = Engine(together=4)
    a = script(ui.sq(1, plans=[world.ir()]), ui.sq(2, plans=[world.ir()]))
    b_ir = world.ir(measures=["events_a.measure_b"])
    b = script(ui.sq(1, plans=[b_ir]), ui.sq(2, plans=[b_ir]))
    deps = build(world, pb_db, keys, a, engine=engine)
    deps_b = ui.with_llm(deps, b)
    token = ui.token(world, keys)

    async def both():
        return await asyncio.wait_for(asyncio.gather(turn.run_turn(token, "question one", None, deps=deps),
                                                     turn.run_turn(token, "question two", None, deps=deps_b)), 60)

    first, second = asyncio.run(both())
    for resp, question, mine, other in ((first, "question one", "measure_a", "measure_b"),
                                        (second, "question two", "measure_b", "measure_a")):
        doc = evidence(world, pb_db, keys, resp, deps)
        assert doc["question"] == question
        assert len([s for s in everything(doc) if s["kind"] == "calculate"]) == 2
        assert f"SELECT {mine} FROM fake" in words(doc) and f"SELECT {other}" not in words(doc)


# ================================================================ time, AI, model, cost
def test_each_step_has_time_ai_model_and_cost(world, pb_db, keys):
    """EVI-3: a step with AI shows the real model; a step without AI has ai false, cost 0 and no model."""
    resp, deps = run(world, pb_db, keys, narrate=AiNarrate((0.5,)))
    doc = evidence(world, pb_db, keys, resp, deps)
    assert all(re.fullmatch(r"\d+ ms|\d+\.\d s", s["time_text"]) for s in everything(doc))
    interpret, write = steps(doc)["interpret"], steps(doc, "sq_1")["write"]
    assert (interpret["ai"], interpret["model"]) == (True, config.MODEL_B4_PLAN) and interpret["cost_text"] == "0.25 USD"
    assert (write["ai"], write["model"]) == (True, "model-writer") and write["cost_text"] == "0.50 USD"
    plain = [steps(doc)["search"], *[steps(doc, "sq_1")[k] for k in ("scope", "calculate", "chart", "check")]]
    for s in plain:
        assert s["ai"] is False and s["model"] is None and zero(s["cost_text"]), s
    assert doc["total_cost_text"] == "0.75 USD"


def test_a_text_made_by_code_is_a_step_without_ai(world, pb_db, keys):
    """EVI-3."""
    resp, deps = run(world, pb_db, keys)            # TextNarrate makes no AI call
    write = steps(evidence(world, pb_db, keys, resp, deps), "sq_1")["write"]
    assert write["ai"] is False and write["model"] is None and zero(write["cost_text"])


def test_a_retry_counts_both_calls(world, pb_db, keys):
    """EVI-3, EVI-5."""
    resp, deps = run(world, pb_db, keys, narrate=AiNarrate((0.5, 1.0)))
    doc = evidence(world, pb_db, keys, resp, deps)
    assert steps(doc, "sq_1")["write"]["cost_text"] == "1.50 USD" and doc["total_cost_text"] == "1.75 USD"


@pytest.mark.parametrize("unknown", ["plan", "writer"])
def test_one_unknown_cost_makes_the_total_unknown(world, pb_db, keys, unknown):
    """EVI-5: never 0 for an unknown cost, also when the metrics of the answer hold a number."""
    plan = script(one(world), cost=None if unknown == "plan" else 0.25)
    resp, deps = run(world, pb_db, keys, plan, narrate=AiNarrate((None if unknown == "writer" else 0.5,)))
    assert isinstance(resp.metrics, TurnMetrics) and resp.metrics.cost_usd is not None
    doc = evidence(world, pb_db, keys, resp, deps)
    assert doc["total_cost_text"] == "Unknown"
    step = steps(doc)["interpret"] if unknown == "plan" else steps(doc, "sq_1")["write"]
    assert step["ai"] is True and step["cost_text"] == "Unknown"


@pytest.mark.parametrize("how", ["writer_fails", "summary_withheld"])
def test_the_cost_of_a_call_without_a_step_is_in_the_total(world, pb_db, keys, how):
    """EVI-5: the total is the sum of all call costs, also of a call whose text is not shown."""
    if how == "writer_fails":
        resp, deps = run(world, pb_db, keys, narrate=AiNarrate((0.5,), fail=True))
        want = "0.75 USD"
    else:
        answer = AnswerBuilder(summarize=summarizer(1.0), number_check=Check(False), now=lambda: ui.NOW)
        resp, deps = two_cards(world, pb_db, keys, answer=answer)
        assert resp.turn_summary is None
        want = "1.25 USD"
    doc = evidence(world, pb_db, keys, resp, deps)
    assert doc["total_cost_text"] == want
    assert "summary" not in {s["kind"] for s in everything(doc)}


def test_total_time_is_the_wall_clock_not_the_sum(world, pb_db, keys):
    """EVI-4: two cards of 1.5 s each at the same time."""
    resp, deps = two_cards(world, pb_db, keys, engine=Engine(together=2, sleep=1.5))
    doc = evidence(world, pb_db, keys, resp, deps)
    text = doc["total_time_text"]
    number = float(re.search(r"\d[\d.,]*", text).group().replace(",", ""))
    seconds = number / 1000 if "ms" in text else number
    latency = resp.metrics.latency_ms / 1000
    assert abs(seconds - latency) <= 0.6 and seconds < 2.9, (text, latency)
    assert doc["parallel"] is True


# ================================================================ reasons and facts
def test_the_reasons_are_made_by_code(world, pb_db, keys):
    """EVI-6: each step has a reason; the AI is asked only by the turn itself; a failed check reads differently."""
    seen = []

    class Counting(RecordedLLM):
        async def run(self, **kw):
            seen.append(1)
            return await super().run(**kw)

    plan = script(one(world))
    resp, deps = run(world, pb_db, keys, plan, llm=Counting(plan))
    passed = evidence(world, pb_db, keys, resp, deps)
    assert all(s["why"].strip() for s in everything(passed)) and len(seen) == 1
    resp, deps = run(world, pb_db, keys, number_check=Check(False))
    failed = evidence(world, pb_db, keys, resp, deps)
    assert steps(failed, "sq_1")["check"]["why"] != steps(passed, "sq_1")["check"]["why"]


def test_a_default_filter_is_given_as_a_reason(pb_db, fixture_alpha, keys):
    """EVI-6, EVI-10: the step says that a default was used; "Parameters" never holds its value."""
    def mutate(doc):
        labels(doc)
        h.views(doc)[0]["ext"]["default_filters"] = [
            {"filter": {"member": "segments_a.tier", "op": "neq", "values": [FILTER_MARK]}, "overridable": False}]

    world = ui.make_world(fixture_alpha, pb_db, mutate)
    resp, deps = run(world, pb_db, keys)
    assert resp.answers[0].status == "ok", resp.answers[0]
    doc = evidence(world, pb_db, keys, resp, deps)
    scope = steps(doc, "sq_1")["scope"]
    assert "default" in (scope["why"] + json.dumps(scope["facts"])).casefold()
    assert GRADE in words(doc)
    assert FILTER_MARK not in facts(doc, "Parameters")


def test_every_user_sees_names_definitions_filters_and_dates(world, pb_db, keys):
    """EVI-7."""
    plan = script(one(world, dimensions=["events_a.region_code"], time=JANUARY,
                      filters=[Filter(member="events_a.region_code", op="eq", values=["code_1"])]))
    deps = build(world, pb_db, keys, plan)
    deps.live_for = lambda ctx, gctx: StubLiveLookup({"events_a.region_code": ["code_1"]})
    resp = ui.ask(deps, ui.token(world, keys))
    assert resp.answers[0].status == "ok", resp.answers[0]
    doc = evidence(world, pb_db, keys, resp, deps)
    text = words(doc)
    for expected in (MEASURE, DEFINITION, AREA, "code_1", "2025"):
        assert expected in text, expected
    assert steps(doc, "sq_1")["chart"]["why"].strip()
    parameters = facts(doc, "Parameters")
    assert "code_1" in parameters and "2025" in parameters
    assert PARAM_MARK not in json.dumps(doc) and ROW_MARK not in json.dumps(doc)


def test_sql_parameters_cost_and_model_are_for_every_user(world, pb_db, keys):
    """EVI-8, EVI-10: a role with can_view_sql false gets the same keys and facts; SQL with placeholders; the SQL
    parameters are never shown."""
    def shape(doc):
        return [(g["sub_question_id"], [(s["kind"], sorted(s), [f["label"] for f in s["facts"]],
                                         s.get("model"), s.get("cost_text") is None) for s in g["steps"]])
                for g in doc["groups"]]

    docs = []
    for role in (None, NO_SQL):
        resp, deps = run(world, pb_db, keys, role=role, narrate=AiNarrate())
        doc = evidence(world, pb_db, keys, resp, deps, role)
        sent = get(deps, pb_db, keys, resp.turn_id, ui.token(world, keys, role)).json()           # the raw keys
        assert "SELECT measure_a FROM fake WHERE x = %s" in facts(doc, "SQL")
        assert any(f["code"] and "%s" in f["text"] for s in everything(doc) for f in s["facts"])
        assert doc["total_cost_text"] and steps(doc)["interpret"]["model"]
        assert PARAM_MARK not in json.dumps(doc) and ROW_MARK not in json.dumps(doc)
        docs.append(shape(sent))
    assert docs[0] == docs[1]


def test_tables_columns_joins_and_the_expression_come_from_the_model(world, pb_db, keys):
    """EVI-8, EVI-9: a split on another table. The fake SQL holds none of these names."""
    resp, deps = run(world, pb_db, keys, script(one(world, dimensions=["segments_a.tier"])))
    assert resp.answers[0].status == "ok", resp.answers[0]
    text = words(evidence(world, pb_db, keys, resp, deps))
    for expected in ("events_a", "segments_a", "seg_id", "tier", "SUM(amount_a)"):
        assert expected in text, expected


@pytest.mark.parametrize("cached", [True, False])
def test_a_result_from_the_cache_says_so(world, pb_db, keys, cached):
    """EVI-12."""
    resp, deps = run(world, pb_db, keys, engine=Engine(cached=cached))
    assert ("From a stored result" in words(evidence(world, pb_db, keys, resp, deps))) is cached


# ================================================================ what must never be there
def test_the_values_of_a_row_right_are_nowhere(pb_db, fixture_alpha, keys):
    """EVI-10: the parameters come from the plan, never from the SQL parameters, which hold the row right here."""
    def mutate(doc):
        labels(doc)
        h.tenant(doc)["roles"].append({"name": LIMITED, "access_scope": "grants"})
        h.tenant(doc)["row_grants"].append({"role": LIMITED, "dataset": {"parts": ["wh_a", "events_a"]},
                                            "column": "region_code", "op": "in", "value_source": "literal",
                                            "values": ["code_1", ROW_MARK]})

    world = ui.make_world(fixture_alpha, pb_db, mutate, role=LIMITED)
    resp, deps = run(world, pb_db, keys, script(one(world, time=JANUARY)))
    assert resp.answers[0].status == "ok", resp.answers[0]
    doc = evidence(world, pb_db, keys, resp, deps)
    assert "SELECT measure_a" in facts(doc, "SQL") and "2025" in facts(doc, "Parameters")
    stored = deps.conversations.records()[0].evidence
    for marker in (ROW_MARK, PARAM_MARK):
        assert marker not in json.dumps(doc) and marker not in json.dumps(stored)
    assert "code_1" not in words(doc)


def test_a_member_of_the_plan_that_the_user_may_not_see_is_not_named(pb_db, fixture_alpha, keys):
    """EVI-11: the plan of the AI names a blocked member; the card is refused."""
    world = ui.make_world(fixture_alpha, pb_db, limited(default_filter=False), role=LIMITED)
    resp, deps = run(world, pb_db, keys, script(one(world, dimensions=["segments_a.tier"])),
                     question="What is the total?")
    assert resp.answers[0].status == "policy_denied"
    doc = evidence(world, pb_db, keys, resp, deps)
    assert "interpret" in steps(doc)
    text = json.dumps(doc)
    assert GRADE not in text and "tier" not in text


def test_a_join_does_not_name_a_blocked_key_column(pb_db, fixture_alpha, keys):
    """EVI-11: the role may not see the key column of the join; the tables stay."""
    def mutate(doc):
        labels(doc)
        h.tenant(doc)["roles"].append({"name": LIMITED, "access_scope": "all_rows",
                                       "column_blocks": ["segments_a.seg_id"]})
    world = ui.make_world(fixture_alpha, pb_db, mutate, role=LIMITED)
    resp, deps = run(world, pb_db, keys, script(one(world, dimensions=["segments_a.tier"])))
    assert resp.answers[0].status == "ok", resp.answers[0]
    doc = evidence(world, pb_db, keys, resp, deps)
    assert "segments_a" in facts(doc, "Join") and "seg_id" not in json.dumps(doc)


def test_a_hidden_default_filter_is_not_named(pb_db, fixture_alpha, keys, monkeypatch):
    """EVI-10, EVI-11: fixed words. B6 and B7 refuse such a card today; they are switched off here to reach the
    builder."""
    async def allowed(t, sq, clarify_base):
        return SimpleNamespace(status="ok")

    monkeypatch.setattr(turn, "_validate", allowed)
    monkeypatch.setattr(turn, "_refusal", lambda sq, vr: None)
    monkeypatch.setattr(turn, "_resolve_all", lambda conn, live, ctx, irs: [[] for _ in irs])
    world = ui.make_world(fixture_alpha, pb_db, limited(default_filter=True), role=LIMITED)
    resp, deps = run(world, pb_db, keys, question="What is the total?")
    assert resp.answers[0].status == "ok", resp.answers[0]
    how = deps.conversations.records()[0].response["answers"][0]["how_made"]
    assert HIDDEN_WORDS in how["filters_applied"], "the query of the turn holds the hidden filter"
    doc = evidence(world, pb_db, keys, resp, deps)
    assert HIDDEN_WORDS in words(doc)
    text, stored = json.dumps(doc), json.dumps(deps.conversations.records()[0].evidence)
    for marker in (FILTER_MARK, GRADE, "tier"):
        assert marker not in text and marker not in stored, marker


# ================================================================ formats, titles, selection, earlier answers
@pytest.mark.parametrize("ms, text", [(0, "0 ms"), (850, "850 ms"), (999, "999 ms"), (1000, "1.0 s"),
                                      (1300, "1.3 s"), (62400, "62.4 s")])
def test_the_form_of_a_time(ms, text):
    """EVI-3, EVI-4."""
    assert time_text(ms) == text


@pytest.mark.parametrize("cost, text", [(0.0, "0.00 USD"), (0.25, "0.25 USD"), (1.5, "1.50 USD"),
                                        (0.01, "0.01 USD"), (0.0012, "0.0012 USD"), (0.0001, "0.0001 USD"),
                                        (0.00009, "less than 0.0001 USD"), (None, "Unknown")])
def test_the_form_of_a_cost(cost, text):
    """EVI-3, EVI-5."""
    assert cost_text(cost) == text


def test_a_stored_turn_without_evidence(world, pb_db, keys):
    """EVI-1: shown, with no step and no total."""
    class Failing(TurnEvidence):
        def build(self, turn_id, response, calls):
            raise RuntimeError("no evidence")

    resp, deps = run(world, pb_db, keys, evidence=Failing())
    res = get(deps, pb_db, keys, resp.turn_id, ui.token(world, keys))
    assert res.status_code == 200, res.json()
    doc = res.json()
    assert (doc["state"], doc["groups"], doc["total_time_text"], doc["total_cost_text"]) == ("shown", [], None, None)


def test_group_titles_and_selection(world, pb_db, keys):
    """EVI-2, EVI-7: the span of the card; the selection by display names, the chart kind in words."""
    resp, deps = run(world, pb_db, keys, script(one(world, dimensions=["events_a.region_code"])))
    doc = evidence(world, pb_db, keys, resp, deps)
    assert [g["title"] for g in doc["groups"]] == ["The question", "span_1"]
    card = steps(doc, "sq_1")
    assert card["scope"]["selection"] == card["calculate"]["selection"] == f"{MEASURE} by {AREA}"
    assert card["chart"]["selection"] == "Bar chart"
    for s in (steps(doc)["interpret"], steps(doc)["search"], card["write"], card["check"]):
        assert s["selection"] is None


def test_the_filters_kept_from_the_earlier_answer_are_a_reason(world, pb_db, keys):
    """EVI-6: a follow-up names what it keeps, by display name and value."""
    base = world.ir(filters=[Filter(member="events_a.region_code", op="eq", values=["code_1"])])
    earlier = [{"turn_id": "old", "saved_at": "2025-03-15T11:00:00+00:00", "model_version": world.version,
                "policy_hash": "x", "cards": [{"sub_question_id": "sq_1", "route": "data", "status": "ok",
                                               "label": "earlier", "base": base.model_dump(mode="json"),
                                               "irs": [base.model_dump(mode="json")], "runs": []}]}]
    plan = {"llm_model": "recorded-model", "tool_calls": [], "cost_usd": 0.25,
            "output": PlanOutput(sub_questions=[], follow_up=FollowUp(
                edits=[FollowUpEdit(op="set_period", time=JANUARY)])).model_dump(mode="json")}
    deps = build(world, pb_db, keys, plan)
    deps.conversations.base_turns = lambda ctx, conversation_id: earlier
    deps.live_for = lambda ctx, gctx: StubLiveLookup({"events_a.region_code": ["code_1"]})
    resp = ui.ask(deps, ui.token(world, keys), question="And in January?", session_id="chat_old")
    assert resp.answers[0].status == "ok", resp.answers[0]
    why = steps(evidence(world, pb_db, keys, resp, deps))["interpret"]["why"]
    assert why == f"An earlier answer was changed. Kept filters: {AREA}: code_1."


def test_steps_of_turns_that_never_end_are_dropped(world, pb_db, keys):
    """EVI-1: memory is bounded when `build` never comes."""
    from phase_b.flow import evidence as module

    recorder = TurnEvidence()
    resp, deps = run(world, pb_db, keys)
    ctx = SimpleNamespace(manifest=None, user=None)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(module, "Names", lambda ctx: None)
        for i in range(module.MAX_TURNS + 50):
            recorder.step(f"turn_{i}", None, "summary", 1, {"ctx": ctx})
    assert len(recorder._turns) == module.MAX_TURNS
    assert recorder.build("turn_0", resp, ()) == {}


@ONE
def test_the_ai_of_a_why_card_belongs_to_the_calculation(place, people_keys, monkeypatch, pb_db):
    """EVI-2, EVI-3, EVI-5: the AI calls of "why" are in "calculate" and in the total."""
    card, why_calls = _crowd_card(place, "why")
    store, access, real = MemoryStore(), MemoryAccess(), turn.TurnDeps
    made = []

    def deps_with_hooks(**kw):
        made.append(real(**kw, evidence=TurnEvidence(), conversations=store, access=access))
        return made[0]

    with monkeypatch.context() as mp:
        mp.setattr(turn, "TurnDeps", deps_with_hooks)
        obs = people_ask(place, people_keys, monkeypatch, card, variant="default", label="evidence_why",
                         why_calls=why_calls)
    assert obs.card.status == "ok", obs.card
    doc = EvidenceReply(**store.records()[0].evidence, turn_id="t", question="q", state="shown")
    step, = [s for g in doc.groups for s in g.steps if s.kind == "calculate"]
    assert step.ai is True and step.model and step.cost_text == doc.total_cost_text == "Unknown"


# ================================================================ personal data, real engine
def _no_times(value):
    """Without the times: a time of 137 ms is not the hidden number. A time in the stored form is a key with "time" or
    "ms" in its name."""
    if isinstance(value, dict):
        return {k: _no_times(v) for k, v in value.items() if not ("time" in k or k == "ms" or k.endswith("_ms"))}
    return [_no_times(v) for v in value] if isinstance(value, list) else value
def people_evidence(place, people_keys, monkeypatch, pb_db, sq, variant, label):
    """One turn of tests/test_items_personal_db (real Cube, real steps) with the evidence recorded."""
    store, access, real = MemoryStore(), MemoryAccess(), turn.TurnDeps
    made = []

    def deps_with_hooks(**kw):
        made.append(real(**kw, evidence=TurnEvidence(), conversations=store, access=access))
        return made[0]

    with monkeypatch.context() as mp:
        mp.setattr(turn, "TurnDeps", deps_with_hooks)
        obs = people_ask(place, people_keys, monkeypatch, sq, variant=variant, label=label)
    assert obs.card.status == "ok", obs.card
    token = b0_auth.mint_test_token(private_key=people_keys.priv, tenant_id=obs.tenant, user_id="user_1",
                                    roles=["role_all"], audience=ui.AUD, issuer=ui.ISS)
    res = get(made[0], pb_db, people_keys, obs.response.turn_id, token)
    assert res.status_code == 200, (res.status_code, res.json())
    doc = res.json()
    assert doc["state"] == "shown" and everything(doc)
    return obs, json.dumps([_no_times(doc), _no_times(store.records()[0].evidence)], ensure_ascii=False)


@ONE
def test_a_small_group_number_is_in_no_evidence(place, people_keys, monkeypatch, pb_db):
    """EVI-10, PRV: "fewer than N" in the answer; the real number is nowhere in the evidence."""
    card, _ = _crowd_card(place, "split")
    obs, text = people_evidence(place, people_keys, monkeypatch, pb_db, card, "client_size", "evidence_small")
    assert f"fewer than {BIG_SIZE}" in obs.response.model_dump_json()
    assert _crowd_number({"evidence": text}) == {}


@ONE
def test_a_masked_name_is_in_no_evidence(place, people_keys, monkeypatch, pb_db):
    """EVI-10, PRV."""
    card = _data(_ir(place, dims=[place.m("name")]))
    obs, text = people_evidence(place, people_keys, monkeypatch, pb_db, card, "default", "evidence_mask")
    assert "•••" in json.dumps(obs.response.model_dump(mode="json"), ensure_ascii=False)
    assert [m for m in _markers(place.p) if m in text] == []
