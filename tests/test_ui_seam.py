"""SEAM-B (spec block EF, section 4): shared contracts, settings, codes and empty hooks of the new UI."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from phase_b import config
from phase_b.contracts.ir import Filter, TimeRange
from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse
from phase_b.contracts.run import TableSpec, VisualData, VisualSpec
from phase_b.contracts.s1_ext import DefaultFilter, Role, TenantExt, ViewExt
from phase_b.db import connect
from phase_b.s1 import loader
from phase_b.s1.errors import LoaderRefusal
from tests import ui_common as ui
from tests.fixtures import helpers as h

CARD_NEW = {"headline": None, "scope_line": None, "scope_chips": [], "message": None, "notes": [], "definitions": [],
            "stale_text": None, "clarify_expires_at": None, "fixed_period": False, "warnings": [], "benchmark": None,
            "notices": [], "rules": [], "level": None}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


@pytest.fixture(scope="module")
def world(pb_db, fixture_alpha):
    return ui.make_world(fixture_alpha, pb_db)


class Recorder:
    """One fake for Progress, EvidenceRecorder, ConversationStore and Access."""

    def __init__(self, base=(), fail=()):
        self.events, self.steps, self.built, self.saved, self.asked, self.access = [], [], [], [], [], []
        self.base, self.fail = list(base), set(fail)

    def _maybe_fail(self, name):
        if name in self.fail:
            raise RuntimeError("hook failed")

    def emit(self, turn_id, event):
        self._maybe_fail("emit")
        self.events.append((turn_id, event))

    def step(self, turn_id, card, kind, ms, facts):
        self._maybe_fail("step")
        self.steps.append((turn_id, card, kind, ms, facts))

    def build(self, turn_id, response, calls):
        self._maybe_fail("build")
        self.built.append((turn_id, response, calls))
        return {"made": turn_id}

    def save(self, ctx, record):
        self._maybe_fail("save")
        self.saved.append(record)

    def read_turn(self, ctx, turn_id):
        return None

    def base_turns(self, ctx, conversation_id):
        self.asked.append(conversation_id)
        return self.base

    def record(self, ctx, response, runs_by_card, planned=None):
        self._maybe_fail("record")
        self.access.append((response, runs_by_card, planned))
        return {"areas": ["a"]}

    def allowed(self, ctx, record):
        return True


def hooks(rec):
    return {"progress": rec, "evidence": rec, "conversations": rec, "access": rec}


def _plain(resp: TurnResponse) -> dict:
    """The response without the ids and times of this one run."""
    doc = resp.model_dump(mode="json")
    text = json.dumps(doc).replace(doc["turn_id"], "T").replace(doc["trace_id"], "R")
    doc = json.loads(text)
    doc["metrics"].pop("latency_ms")
    doc["metrics"].pop("per_step_ms")
    return doc


def _run(world, pb_db, keys, rec=None, plans=None, session_id=None, **kw):
    script = ui.plan_script(ui.sq(1, plans=plans or [world.ir()]))
    deps = ui.make_deps(world, pb_db, keys.pub, script, **(hooks(rec) if rec else {}), **kw)
    return ui.ask(deps, ui.token(world, keys), session_id=session_id), deps


# ================================================================ the turn and its hooks
def test_default_hooks_change_nothing_and_unused_fields_are_empty(world, pb_db, keys):
    """SEAM-B: the no-op defaults give the same response as recording fakes. Step 11 fills the fields of the turn and
    the words of the card; every other new field is empty."""
    plain, deps = _run(world, pb_db, keys)
    hooked, _ = _run(world, pb_db, keys, Recorder())
    assert _plain(plain) == _plain(hooked)
    assert plain.conversation_id == plain.turn_id and plain.created_at == ui.NOW
    card = plain.answers[0]
    filled = {"headline", "scope_line", "scope_chips", "notes", "definitions"}
    assert card.status == "ok" and card.headline
    assert {k: card.model_dump()[k] for k in CARD_NEW if k not in filled} \
        == {k: v for k, v in CARD_NEW.items() if k not in filled}
    assert "progress_error" not in [e[2] for e in deps.trace.events]


def test_each_hook_is_called_at_its_place(world, pb_db, keys):
    """SEAM-B: progress, evidence, access and conversation store with a recording fake."""
    rec = Recorder()
    resp, deps = _run(world, pb_db, keys, rec, session_id="chat_1")
    assert [e["type"] for _, e in rec.events] == ["accepted", "interpreted", "records", "chart", "checking",
                                                  "checked"]
    assert {t for t, _ in rec.events} == {resp.turn_id}
    events = {e["type"]: e for _, e in rec.events}
    assert events["accepted"]["conversation_id"] == "chat_1"
    assert events["chart"]["card"] == "sq_1" and events["chart"]["visual"] == resp.answers[0].charts[0]
    assert events["checked"]["passed"] is True
    assert "The total is shown." not in repr([e for _, e in rec.events if e["type"] != "interpreted"])

    assert [(c, k) for _, c, k, _, _ in rec.steps] == [
        (None, "search"), (None, "interpret"), ("sq_1", "scope"), ("sq_1", "calculate"), ("sq_1", "chart"),
        ("sq_1", "write"), ("sq_1", "check")]
    assert all(isinstance(ms, int) and facts["ctx"].tenant_id == world.tenant for *_, ms, facts in rec.steps)
    (turn_id, built, calls), = rec.built
    assert turn_id == resp.turn_id and built == resp
    assert [(c.step, c.card) for c in calls] == [("plan", None)]

    record, = rec.saved
    assert (record.turn_id, record.conversation_id, record.question) == (resp.turn_id, "chat_1", ui.QUESTION)
    assert record.created_at == ui.NOW
    assert record.response == resp.model_dump(mode="json")            # with values, as the user got it
    assert record.response["answers"][0]["charts"][0]["data"] is not None
    assert record.evidence == {"made": resp.turn_id} and record.access == {"areas": ["a"]}
    assert record.plans["sq_1"]["base"]["view"] == world.view
    assert record.plans["sq_1"]["rerun"]["query_plans"][0]["measures"] == [world.measure]
    assert rec.access[0][2]["sq_1"].sub_question_id == "sq_1"
    assert rec.asked == ["chat_1"]                                     # no session turn: the stored turns are asked
    assert deps.session.saved[0][1].answers[0].charts[0].data is None  # S4 still gets no values


def test_a_hook_that_raises_never_fails_the_turn(world, pb_db, keys):
    """SEAM-B."""
    resp, _ = _run(world, pb_db, keys, Recorder(fail={"emit", "step", "build"}))
    assert resp.answers[0].status == "ok" and resp.answers[0].narrative_notice is None


@pytest.mark.parametrize("what", ["save", "record"])
def test_a_turn_that_cannot_be_stored_says_so_once(world, pb_db, keys, what):
    """CNV-11: the notice of today."""
    from phase_b.flow import turn

    resp, _ = _run(world, pb_db, keys, Recorder(fail={what}))
    assert resp.answers[0].narrative_notice == turn.NOTICE_NOT_SAVED


def test_a_clarify_reply_is_stored_with_the_chosen_label(world, pb_db, keys):
    """CNV-1, CNV-2."""
    from phase_b.contracts.plan import ClarifyOption
    from phase_b.flow.b5_clarify import ClarifyAnswer

    rec = Recorder()
    ask = ui.sq(1, route="clarify", clarify_question="Which one?",
                clarify_options=[ClarifyOption(label="first one", ir_patch=world.ir().model_dump(mode="json")),
                                 ClarifyOption(label="second one", ir_patch=world.ir().model_dump(mode="json"))])
    deps = ui.make_deps(world, pb_db, keys.pub, ui.plan_script(ask), **hooks(rec))
    tok = ui.token(world, keys)
    card = ui.ask(deps, tok, session_id="chat_2").answers[0]
    assert card.status == "clarify" and rec.saved[-1].question == ui.QUESTION
    ui.resume(deps, tok, card.clarify_state_id, ClarifyAnswer(option_index=0), session_id="chat_2")
    assert rec.saved[-1].question == "first one" and rec.saved[-1].conversation_id == "chat_2"


def test_stored_base_turns_are_used_when_no_session_turn_exists(world, pb_db, keys):
    """CNV-12: the call site; what the store returns is the base of the planner."""
    base = [{"turn_id": "old", "saved_at": "2000-01-01T00:00:00+00:00", "model_version": 0, "policy_hash": "x",
             "cards": [{"sub_question_id": "sq_1", "route": "data", "status": "ok", "label": "old_label_xyz",
                        "base": None, "irs": [world.ir().model_dump(mode="json")], "runs": []}]}]
    seen = []

    from phase_b.llm.fake_adapter import RecordedLLM

    class Prompts(RecordedLLM):
        async def run(self, **kw):
            seen.append(kw["user_prompt"])
            return await super().run(**kw)

    from dataclasses import replace
    script = ui.plan_script(ui.sq(1, plans=[world.ir()]))
    deps = ui.make_deps(world, pb_db, keys.pub, script, **hooks(Recorder(base=base)))
    ui.ask(replace(deps, llm=Prompts(script)), ui.token(world, keys), session_id="chat_old")
    assert "old_label_xyz" in seen[0]


# ================================================================ rerun (5.4)
def test_rerun_keeps_the_planned_time_and_not_the_defaults_of_b6(pb_db, fixture_alpha, keys):
    """5.4: stored values replace the given ones; default time and default filters are not taken."""
    def mutate(doc):
        h.views(doc)[0]["ext"]["default_filters"] = [
            {"filter": {"member": "segments_a.tier", "op": "is_not_null"}, "overridable": False}]

    world = ui.make_world(fixture_alpha, pb_db, mutate)
    from tests.step3b_common import ref

    value = ref(fixture_alpha, "SELECT region_code FROM wh_a.events_a WHERE region_code IS NOT NULL LIMIT 1")[0][0]
    from phase_b.index.s2 import StubLiveLookup
    planned = world.ir(time=None, filters=[Filter(member=world.text_dim, op="eq", values=[value.lower()])])
    rec = Recorder()
    deps = ui.make_deps(world, pb_db, keys.pub, ui.plan_script(ui.sq(1, plans=[planned])), **hooks(rec))
    deps.live_for = lambda ctx, gctx: StubLiveLookup({world.text_dim: [value]})
    resp = ui.ask(deps, ui.token(world, keys))
    assert resp.answers[0].status == "ok", resp.answers[0]
    rerun = rec.saved[-1].plans["sq_1"]["rerun"]["query_plans"][0]
    assert rerun["time"] is None
    assert [(f["member"], f["values"]) for f in rerun["filters"]] == [(world.text_dim, [value])]
    base = rec.saved[-1].plans["sq_1"]["base"]
    assert base["time"] is not None                                   # base has fixed dates, rerun has not


# ================================================================ contracts
OLD_RESPONSE = {
    "turn_id": "t", "trace_id": "r", "turn_summary": None, "overflow_clauses": [], "locale": None,
    "answers": [{"sub_question_id": "sq_1", "question_span": "q", "route": "data", "status": "ok",
                 "narrative": "n", "narrative_notice": None, "how_made": None, "verdict_target_id": "t:sq_1",
                 "charts": [{"kind": "bar_h", "run_ids": ["r1"], "title": "t", "subtitle": "s", "measure": "m",
                             "priority": 1, "data": {"columns": ["a"], "rows": [[1]]}}],
                 "tables": [{"run_id": "r1", "title": "t", "columns": ["a"], "truncated": False,
                             "grand_total": None}]}],
    "metrics": {"llm_calls": 1, "tool_calls": 0, "tokens_in": 1, "tokens_out": 1, "cost_usd": 0.1,
                "warehouse_statements": 1, "cache_hits": 0, "latency_ms": 1, "per_step_ms": {}}}


def test_old_payloads_load(world):
    """D-1, UI-14: stored turns and answers without the new fields still load."""
    resp = TurnResponse.model_validate(OLD_RESPONSE)
    card = resp.answers[0]
    assert card.charts[0].alternatives == [] and card.charts[0].data.text is None and card.tables[0].grand_total_text is None
    assert {k: card.model_dump()[k] for k in CARD_NEW} == CARD_NEW


def test_new_shapes_validate():
    """5.1.2, 4.2, CHT."""
    from phase_b.contracts.ui import Cell, TurnRecord

    spec = dict(run_ids=[], title="t", subtitle="s", measure="m", priority=1)
    for kind in ("treemap", "heatmap", "scatter"):
        VisualSpec(kind=kind, **spec)
    one = VisualSpec(kind="line", **spec)
    both = VisualSpec(kind="bar_h", alternatives=[one], note="n", axis_ticks={"value": [{"value": 1.0, "text": "1"}]},
                      **spec)
    with pytest.raises(ValueError):
        VisualSpec(kind="line", alternatives=[both], **spec)           # an alternative has none
    VisualData(columns=["a", "b"], rows=[["x", 1]], text=[["x", "1"]], tone=[[None, "better"]], share_text=["5 %"],
               series_total_text={"b": "1"})
    TableSpec(run_id="r", title="t", columns=["a"], truncated=False, grand_total=None, grand_total_text={"a": "1"})
    AnswerCard(sub_question_id="s", question_span="q", route="data", status="ok", narrative=None,
               narrative_notice=None, how_made=None, verdict_target_id="s", headline="h", scope_line="l",
               scope_chips=["c"], message="m", notes=["n"], definitions=[{"name": "a", "text": "b"}],
               stale_text="old", clarify_expires_at=datetime.now(timezone.utc), fixed_period=True,
               warnings=[{"severity": "warning", "title": "t", "text": "x"}],
               benchmark={"status": "no_match", "name": None, "tone": None, "words": None, "target_text": None,
                          "difference_text": None, "change_text": None, "rows": []},
               notices=[{"title": "t", "period_text": "p", "text": "x"}], rules=["r"],
               level={"label": "l", "down": {"label": "d", "question": "q"}, "values": []})
    TurnMetrics(llm_calls=0, tool_calls=0, tokens_in=None, tokens_out=None, cost_usd=None, warehouse_statements=0,
                cache_hits=0, latency_ms=0, per_step_ms={})
    Cell(text="1", value=None, tone=None)
    record = TurnRecord(turn_id="t", conversation_id="c", question="q", created_at=datetime.now(timezone.utc),
                        response={}, evidence=None, plans={}, access={})
    assert record.evidence is None


def test_stored_values_never_reach_s4():
    """CNV-4: the new fields that carry values are removed with `data`."""
    from phase_b.flow import turn

    resp = TurnResponse.model_validate(OLD_RESPONSE)
    card = resp.answers[0]
    chart = card.charts[0].model_copy(update={"axis_ticks": {"value": []}, "alternatives": [card.charts[0]]})
    table = card.tables[0].model_copy(update={"grand_total_text": {"a": "secret_total"}})
    resp.answers[0] = card.model_copy(update={"charts": [chart], "tables": [table], "headline": "secret_head"})
    out = turn._without_values(resp).answers[0]
    assert out.charts[0].alternatives == [] and out.charts[0].axis_ticks is None and out.charts[0].data is None
    assert out.tables[0].grand_total_text is None and out.headline is None


def test_llm_calls_of_a_card_carry_the_card():
    """SEAM-B: LlmCall.card, null for turn calls."""
    from phase_b.llm import recording
    from phase_b.llm.usage import UsageLog

    class Llm:
        async def run(self, **kw):
            return SimpleNamespace(input_tokens=1, output_tokens=1, reported_cost_usd=0.0, llm_model="m")

    log = UsageLog()
    token = recording.TURN_LOG.set(log)
    try:
        asyncio.run(recording.recorded(Llm(), "plan").run())
        asyncio.run(recording.recorded(Llm(), "narrate", card="sq_2").run())
    finally:
        recording.TURN_LOG.reset(token)
    assert [(c.step, c.card) for c in log.calls()] == [("plan", None), ("narrate", "sq_2")]


# ================================================================ model settings (PAGE-1 to PAGE-7)
def _checked(mutate):
    doc = h.read_doc(h.FIXTURES_DIR / "alpha" / "model.yaml")
    mutate(doc)
    m = loader._Model(doc)
    loader._refuse_inconsistent(m)
    return m


def _page(**page):
    return lambda doc: h.views(doc)[0]["ext"].update(page=page)


def test_a_model_without_page_settings_loads():
    """PAGE-1 to PAGE-7: all are optional."""
    m = _checked(lambda d: None)
    assert m.tenant.display_name is None and m.views[0].ext.page is None
    assert [r.can_open_onboarding for r in m.tenant.roles] == [False] * len(m.tenant.roles)
    assert ViewExt(default_time_dim="a.b").page is None
    assert Role(name="r").can_open_onboarding is False and "display_name" in TenantExt.model_fields


def test_page_settings_load():
    """PAGE-1, PAGE-2, PAGE-3, PAGE-4, PAGE-5, PAGE-6, PAGE-7."""
    def mutate(doc):
        _page(main_measure="events_a.measure_a", ranking_dimension="events_a.region_code",
              split_dimension="segments_a.tier", filter_dimension="segments_a.seg_name")(doc)
        h.tenant(doc)["display_name"] = "Client A"
        h.tenant(doc)["roles"][0]["can_open_onboarding"] = True
        h.views(doc)[0]["ext"]["default_kpis"] = ["events_a.measure_a"]

    m = _checked(mutate)
    assert m.tenant.display_name == "Client A" and m.tenant.roles[0].can_open_onboarding
    assert m.views[0].ext.page.main_measure == "events_a.measure_a"


@pytest.mark.parametrize("page", [
    pytest.param({"main_measure": "events_a.nothing"}, id="PAGE-2-unknown"),
    pytest.param({"main_measure": "events_a.region_code"}, id="PAGE-2-kind"),
    pytest.param({"ranking_dimension": "events_a.measure_a"}, id="PAGE-3-kind"),
    pytest.param({"split_dimension": "events_a.date_a"}, id="PAGE-4-kind"),
    pytest.param({"filter_dimension": "events_a.nothing"}, id="PAGE-5-unknown")])
def test_a_page_member_that_is_not_there_is_refused(page):
    """PAGE-2 to PAGE-5."""
    with pytest.raises(LoaderRefusal) as exc:
        _checked(_page(**page))
    assert exc.value.code == "member_not_found"


@pytest.mark.parametrize("key", ["ranking_dimension", "split_dimension", "filter_dimension"])
def test_a_page_dimension_with_personal_data_is_refused(key):
    """PAGE-3, PAGE-4, PAGE-5."""
    def mutate(doc):
        h.ext_data(h.field(doc, "events_a", "region_code"))["dimension"]["pii"] = "hide"
        _page(**{key: "events_a.region_code"})(doc)

    with pytest.raises(LoaderRefusal) as exc:
        _checked(mutate)
    assert exc.value.code == "personal_data_not_allowed_here"


def test_settings_limits_and_codes():
    """UI-10, UI-15."""
    from phase_b.trace.vocabulary import ALL_CODES

    want = dict(history_page_size=20, turn_page_size=10, max_blocks_per_board=12, max_boards=50, max_watch_rules=20,
                heatmap_max_columns=31, heatmap_max_rows=12, scatter_min_points=3, search_max_chars=200,
                board_title_max_chars=50, verdict_note_max_chars=500)
    assert {k: getattr(config.LIMITS, k) for k in want} == want
    assert hasattr(config, "ONBOARDING_URL")
    assert {"unauthorized", "no_access", "verdict_refused", "invalid_clarify_state", "not_found", "conflict",
            "invalid_request", "limit_reached", "server_misconfigured", "no_published_model", "internal_error",
            "not_pinnable", "personal_data_not_allowed_here"} <= ALL_CODES


# ================================================================ server parts
def test_verdict_body_takes_wrong_and_clear_and_the_answer_is_as_today(world, pb_db, keys):
    """ASK-114, 5.1.2: the body accepts them; `clear` deletes the own row, and with no row nothing changes."""
    from phase_b.api.app import VerdictBody

    for verdict in ("wrong", "clear"):
        VerdictBody(turn_id="t", verdict_target_id="t:sq_1", verdict=verdict)
    client = ui.served(pb_db, keys.pub, object())
    res = client.post("/verdict", json={"turn_id": "t", "verdict_target_id": "t:sq_1", "verdict": "clear"},
                      headers={"Authorization": "Bearer " + ui.token(world, keys)})
    assert (res.status_code, res.json()) == (200, {"ok": True})


def test_ask_passes_the_reply_through_for_viewer(world, pb_db, keys, monkeypatch):
    """UI-11: the call site; the stub changes nothing, also for a stored (dict) answer."""
    from phase_b.flow import viewer

    assert viewer.for_viewer(OLD_RESPONSE, None) is OLD_RESPONSE
    seen = []
    monkeypatch.setattr(viewer, "for_viewer", lambda response, user: seen.append(user.user_id) or response)
    deps = ui.make_deps(world, pb_db, keys.pub, ui.plan_script(ui.sq(1, plans=[world.ir()])))
    res = ui.served(pb_db, keys.pub, deps).post("/ask", json={"question": ui.QUESTION},
                                                headers={"Authorization": "Bearer " + ui.token(world, keys)})
    assert res.status_code == 200 and seen == ["user_1"]


def test_user_scope_sets_tenant_and_user(pb_db):
    """UI-12."""
    from phase_b.db.user_scope import user_scope

    sql = "SELECT current_setting('app.tenant_id', true), current_setting('app.user_id', true)"
    with connect.connect_app(pb_db) as conn:
        with user_scope(conn, "ten", "usr"):
            assert conn.execute(sql).fetchone() == ("ten", "usr")
        with pytest.raises(ValueError):
            with user_scope(conn, "ten", ""):
                pass


def test_stubs_do_nothing():
    """SEAM-B: the real classes exist and do nothing."""
    from phase_b.db.conversations import DbConversationStore
    from phase_b.flow.access import ModelAccess
    from phase_b.flow.evidence import TurnEvidence
    from phase_b.flow.progress import StreamProgress
    from phase_b.flow import steps

    for cls, protocol in [(DbConversationStore, steps.ConversationStore), (ModelAccess, steps.Access),
                          (TurnEvidence, steps.EvidenceRecorder), (StreamProgress, steps.Progress)]:
        assert all(hasattr(cls, m) for m in vars(protocol) if not m.startswith("_"))
    # step 14 filled these two classes (tests/test_ui_conversations_store.py); without a record nothing is shown
    assert isinstance(DbConversationStore(None, ModelAccess()), steps.ConversationStore)
    assert isinstance(ModelAccess(), steps.Access) and ModelAccess().allowed(None, {}) is False
    assert TurnEvidence().step("t", None, "search", 1, {}) is None and TurnEvidence().build("t", None, ()) == {}
    assert StreamProgress().emit("t", {}) is None


def test_serve_wires_the_real_classes(pb_db):
    """SEAM-B."""
    from phase_b.api import serve
    from phase_b.db.conversations import DbConversationStore
    from phase_b.flow.access import ModelAccess
    from phase_b.flow.evidence import TurnEvidence
    from phase_b.flow.progress import StreamProgress

    engine = SimpleNamespace(dialect="postgres", _gateway=None)
    deps = serve.build_turn_deps(dbname=pb_db, public_key="k", engine=engine, llm=object(), embed_fn=lambda t: [])
    assert (type(deps.progress), type(deps.evidence), type(deps.conversations), type(deps.access)) == (
        StreamProgress, TurnEvidence, DbConversationStore, ModelAccess)


def test_the_web_app_serves_the_api_and_the_built_files(pb_db, keys, tmp_path):
    """BLD-5, BLD-9."""
    from fastapi.testclient import TestClient

    from phase_b.api import web

    (tmp_path / "index.html").write_text("<p>hello</p>", encoding="utf-8")
    api = ui.served(pb_db, keys.pub, object()).app
    client = TestClient(web.create_web_app(api, dist=tmp_path))
    assert client.post("/api/verdict", json={}).status_code == 401
    page = client.get("/")
    assert page.text == "<p>hello</p>" and "default-src 'self'" in page.headers["content-security-policy"]
    assert TestClient(web.create_web_app(api, dist=tmp_path / "none")).get("/").status_code == 404


def test_the_committed_schema_is_the_one_of_the_contracts():
    """BLD-6."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    try:
        import export_ui_schema
    finally:
        sys.path.pop(0)
    committed = json.loads(export_ui_schema.OUT.read_text(encoding="utf-8"))
    assert committed == export_ui_schema.schema()
    names = set(committed["components"]["schemas"])
    assert {"TurnResponse", "AnswerCard", "MeReply", "EvidenceReply", "ConversationList", "BlockResult"} <= names


# ================================================================ SQL for every user (EVI-8, EVI-10)
ROW_MARK, FILTER_MARK, ROLE = "ZZROWMARKER", "ZZHIDDENFILTER", "role_ui_limited"


def test_every_user_gets_sql_and_never_the_values_of_row_rights(pb_db, fixture_alpha, keys):
    """EVI-8, EVI-10 with the real engine: the values of row rights are placeholders in the SQL."""
    from phase_b.engine.cube.process import CubeProcess
    from phase_b.gateway.gateway import Gateway
    from tests.step3b_common import engine_for, ref

    value = ref(fixture_alpha, "SELECT region_code FROM wh_a.events_a WHERE region_code IS NOT NULL LIMIT 1")[0][0]

    def mutate(doc):
        h.tenant(doc)["roles"].append({"name": ROLE, "access_scope": "grants"})
        h.tenant(doc)["row_grants"].append({"role": ROLE, "dataset": {"parts": ["wh_a", "events_a"]},
                                            "column": "region_code", "op": "in", "value_source": "literal",
                                            "values": [value, ROW_MARK]})

    world = ui.make_world(fixture_alpha, pb_db, mutate, role=ROLE)
    proc = CubeProcess(fixture_alpha).start()
    seen, real = [], Gateway.run

    async def spy(gw, sql, params, c, **kw):
        seen.append((sql, params))
        return await real(gw, sql, params, c, **kw)

    try:
        eng, runner = engine_for(proc, fixture_alpha, pb_db)
        eng.register(world.tenant, world.version, world.manifest)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(Gateway, "run", spy)
            deps = ui.make_deps(world, pb_db, keys.pub, ui.plan_script(ui.sq(1, plans=[world.ir()])), engine=eng)
            resp = ui.ask(deps, ui.token(world, keys))
        runner.close()
    finally:
        proc.stop()
    card = resp.answers[0]
    assert card.status == "ok", card
    assert card.how_made.sql and "region_code" in card.how_made.sql[0]     # no can_view_sql on this role
    sent = repr([p for _, p in seen])
    assert ROW_MARK in sent                                               # the value did reach the warehouse
    text = resp.model_dump_json()
    assert ROW_MARK not in text


def test_a_hidden_default_filter_gives_no_sql_and_no_value(pb_db, fixture_alpha, keys):
    """EVI-10, EVI-11: today a default filter on a member that the user may not see refuses the card (B7)."""
    def mutate(doc):
        h.tenant(doc)["roles"].append({"name": ROLE, "access_scope": "all_rows",
                                       "column_blocks": ["segments_a.tier"]})
        h.views(doc)[0]["ext"]["default_filters"] = [
            {"filter": {"member": "segments_a.tier", "op": "neq", "values": [FILTER_MARK]}, "overridable": False}]

    world = ui.make_world(fixture_alpha, pb_db, mutate, role=ROLE)
    deps = ui.make_deps(world, pb_db, keys.pub, ui.plan_script(ui.sq(1, plans=[world.ir()])))
    resp = ui.ask(deps, ui.token(world, keys))
    assert resp.answers[0].status == "policy_denied" and resp.answers[0].how_made is None
    text = resp.model_dump_json()
    assert FILTER_MARK not in text and "tier" not in text
