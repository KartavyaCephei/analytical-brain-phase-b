"""v1.1 follow-ups. Measure effective IR, dates, executed cards, SQL totals and prompt isolation.

Use the shared 4c synthetic warehouse harness and recorded LLM. Only this module is collected.
B4 output: follow_up={"edits": [...]} for a continuation, ordinary plans for a new question. The edit shapes are in
docs/plans/v11-follow-up-brief.md.
"""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from phase_b.api.app import create_app
from phase_b.contracts.ir import Filter, TimeRange
from phase_b.contracts.s1_ext import DefaultFilter
from phase_b.db import connect
from phase_b.flow import b6_resolve, turn
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.llm.fake_adapter import RecordedLLM
from tests.test_step4c_turn_e2e import script, sq

pytest_plugins = ("tests.test_step4c_turn_e2e",)

# Two minutes apart and on opposite sides of a month boundary in UTC.
FEB = datetime(2025, 2, 28, 23, 59, tzinfo=timezone.utc)
MAR = FEB + timedelta(minutes=2)


class PromptRecorder(RecordedLLM):
    def __init__(self, reply):
        super().__init__(reply)
        self.prompts = []

    async def run(self, **kw):
        self.prompts.append(kw["user_prompt"])
        return await super().run(**kw)


class Conversation:
    def __init__(self, hx):
        self.hx = hx
        self.session_id = str(uuid4())
        self.now = MAR
        self.deps = hx.deps(now=self.now)
        self.deps = replace(
            self.deps, now=lambda: self.now,
            session=SessionStoreImpl(self.deps.store_connect, now=lambda: self.now),
        )
        self.auth = hx.token(tz="UTC")
        self.ranges = []
        original = hx.shape.shape

        async def capture(*args, **kwargs):
            resolved = kwargs["resolved"] if "resolved" in kwargs else args[-1]
            self.ranges.append((resolved.time.start, resolved.time.end))
            return await original(*args, **kwargs)

        hx.mp.setattr(hx.shape, "shape", capture)

    def reply(self, response):
        self.llm = PromptRecorder(response)
        self.deps = replace(self.deps, llm=self.llm)

    def ask(self, question, response):
        self.reply(response)
        return asyncio.run(turn.run_turn(self.auth, question, self.session_id, deps=self.deps))

    def start(self, *irs, label="first question"):
        answer = self.ask(label, script(*(sq(i, plans=[ir], span=f"{label} {i}")
                                         for i, ir in enumerate(irs, 1))))
        assert [c.status for c in answer.answers] == ["ok"] * len(irs)
        return answer

    def edit(self, question, *edits):
        return self.ask(question, edit_script(*edits))

    def stored(self):
        with self.deps.store_connect() as conn, connect.tenant_scope(conn, self.hx.world.tenant):
            return conn.execute(
                "SELECT payload FROM phase_b.session_turns WHERE tenant_id=%s AND session_id=%s "
                "ORDER BY created_at,turn_id", (self.hx.world.tenant, self.session_id)
            ).fetchall()

    def replace_saved(self, payload):
        with self.deps.store_connect() as conn, connect.tenant_scope(conn, self.hx.world.tenant):
            result = conn.execute(
                "UPDATE phase_b.session_turns SET payload=%s WHERE tenant_id=%s AND session_id=%s",
                (Jsonb(payload), self.hx.world.tenant, self.session_id))
            assert result.rowcount == 1


def edit_script(*edits):
    return {"tool_calls": [], "output": {"sub_questions": [], "overflow_clauses": [],
                                         "follow_up": {"edits": list(edits)}}}


def group(member):
    return {"op": "set_grouping", "dimensions": [member]}


def last_table(hx, *members):
    """The rows of the LAST run, columns picked by member id (a conversation has several runs of one card id)."""
    _, rows, cols = hx.shape.calls[-1]
    at = [cols.index(m) for m in members]
    return [tuple(r[i] for i in at) for r in rows]


def successful(answer):
    assert [c.status for c in answer.answers] == ["ok"]


def clarify_only(answer):
    assert [c.status for c in answer.answers] == ["clarify"]
    assert answer.metrics.warehouse_statements == 0
    return answer.answers[0]


def test_change_grouping_preserves_ir_and_reconciles_to_sql(hx):
    c = Conversation(hx)
    c.start(hx.ir())
    before = hx.shape.calls[-1][0].ir
    dim = hx.text_dim()
    successful(c.edit("same by group", group(dim)))
    after = hx.shape.calls[-1][0].ir
    assert after == before.model_copy(update={"dimensions": [dim]})
    assert dict(last_table(hx, dim, hx.world.w.measure)) == dict(hx.by_dim(hx.world.ref.amt))


def previous_month(hx):
    return hx.ir(time=TimeRange(kind="relative", anchor="completed", unit="month", n=1))


def date_pair(c):
    return tuple(str(d)[:10] for d in c.ranges[-1])


@pytest.mark.parametrize("phrase,operation,expected", [
    ("same by group", "group", ("2025-01-01", "2025-02-01")),
    ("the month before", "month_before", ("2024-12-01", "2025-01-01")),
    ("last month", "last_month", ("2025-02-01", "2025-03-01")),
])
def test_relative_period_anchor_across_month_boundary(hx, phrase, operation, expected):
    c = Conversation(hx)
    c.now = FEB
    first = c.ask("last month", script(sq(1, plans=[previous_month(hx)])))
    assert first.answers[0].status in {"ok", "empty"}
    assert date_pair(c) == ("2025-01-01", "2025-02-01")
    c.now = MAR
    edit = {"group": group(hx.text_dim()),
            "month_before": {"op": "period_before", "unit": "month", "n": 1},      # before the discussed period
            "last_month": {"op": "set_period", "time": previous_month(hx).time.model_dump(mode="json")},  # from today
            }[operation]
    answer = c.edit(phrase, edit)
    assert answer.answers[0].status in {"ok", "empty"}
    assert date_pair(c) == expected


def test_remove_user_filter_keeps_default_and_role_scope(bx, monkeypatch):
    c = Conversation(bx)
    dim = bx.text_dim()
    default = Filter(member=dim, op="is_not_null", values=[])
    ext_of = b6_resolve._view_ext

    def with_default(ctx, view):
        ext = ext_of(ctx, view)
        return ext.model_copy(update={"default_filters": [
            *ext.default_filters, DefaultFilter(filter=default, overridable=False)]})

    monkeypatch.setattr(b6_resolve, "_view_ext", with_default)
    expected = dict(bx.by_dim(bx.world.ref.amt))
    chosen = next(k for k in expected if k is not None)
    user_filter = Filter(member=dim, op="eq", values=[chosen])
    c.start(bx.ir(dims=[dim], filters=[user_filter]))
    successful(c.edit("remove my group filter", {"op": "remove_filter", "member": dim}))
    applied = bx.shape.calls[-1][0].ir.filters
    assert user_filter not in applied and default in applied
    assert dict(last_table(bx, dim, bx.world.w.measure)) == expected


def test_two_cards_clarify_then_run_only_selected(hx):
    c = Conversation(hx)
    c.start(hx.ir(), hx.ir(measure=hx.world.w.measure_2))
    card = clarify_only(c.edit("same by group", group(hx.text_dim())))
    assert len(card.clarify_options) == 2
    before = len(hx.shape.calls)
    answer = asyncio.run(turn.resume_turn(c.auth, card.clarify_state_id,
                         turn.ClarifyAnswer(option_label=card.clarify_options[1].label),
                         deps=c.deps, session_id=c.session_id))
    successful(answer)
    assert len(hx.shape.calls) == before + 1
    ir = hx.shape.calls[-1][0].ir
    assert ir.measures == [hx.world.w.measure_2] and ir.dimensions == [hx.text_dim()]


def test_new_subject_starts_clean(hx):
    c = Conversation(hx)
    c.start(hx.ir(dims=[hx.text_dim()]))
    fresh = hx.ir(measure=hx.world.w.measure_2)
    successful(c.ask("new question about the other measure", script(sq(1, plans=[fresh]))))
    assert hx.shape.calls[-1][0].ir.dimensions == []
    assert hx.shape.calls[-1][0].ir.measures == fresh.measures


@pytest.mark.parametrize("stale", ["expired", "policy", "model", "legacy"])
def test_ineligible_history_never_reaches_planner_or_becomes_base(hx, stale):
    c = Conversation(hx)
    label, value = "prior_label_xyz", "prior_value_xyz"
    c.start(hx.ir(), label=label)
    payload = c.stored()[0][0]
    payload["cards"][0]["irs"][0]["filters"] = [
        Filter(member=hx.text_dim(), op="eq", values=[value]).model_dump(mode="json")]
    if stale == "expired":
        payload["saved_at"] = (c.now - timedelta(days=365)).isoformat()
    elif stale == "policy":
        payload["policy_hash"] = "obsolete"
    elif stale == "model":
        payload["model_version"] = hx.world.pub.version + 1
    else:
        payload = {k: payload[k] for k in ("turn_id", "saved_at", "cards")}
        payload["cards"] = [{k: card[k] for k in ("sub_question_id","route","status","label","irs","runs")}
                            for card in payload["cards"]]
    c.replace_saved(payload)
    # Start with a fresh, valid planner response so model-schema validation cannot mask a prompt leak.
    successful(c.ask("a new total", script(sq(1, plans=[hx.ir()]))))
    assert c.llm.prompts
    assert all(label not in p and value not in p for p in c.llm.prompts)
    # The successful probe is now the latest turn. Use a separate session containing only the stale turn.
    other = Conversation(hx)
    other.start(hx.ir())
    other.replace_saved(payload)
    clarify_only(other.edit("same by group", group(hx.text_dim())))


def test_invalid_edit_list_is_atomic(hx):
    c = Conversation(hx)
    c.start(hx.ir())
    before = len(hx.shape.calls)
    bad = c.edit("regroup and use an unknown measure", group(hx.text_dim()),
                 {"op": "set_measure", "measure": "unknown.member"})
    assert bad.answers[0].status in {"clarify", "error", "not_covered"}
    assert len(hx.shape.calls) == before
    successful(c.edit("use the other measure", {"op":"set_measure", "measure":hx.world.w.measure_2}))
    assert hx.shape.calls[-1][0].ir.dimensions == []


def test_no_prior_card_requests_full_question(hx):
    c = Conversation(hx)
    clarify_only(c.edit("same by group", group(hx.text_dim())))


def test_multi_query_card_requests_full_question(hx):
    c = Conversation(hx)
    successful(c.ask("two totals", script(sq(1, plans=[hx.ir(),hx.ir(measure=hx.world.w.measure_2)]))))
    card = clarify_only(c.edit("same by group", group(hx.text_dim())))
    assert card.clarify_question


def test_api_ask_followup_clarify_resume_followup(hx):
    c = Conversation(hx)
    c.reply(script(sq(1, plans=[hx.ir()]), sq(2, plans=[hx.ir(measure=hx.world.w.measure_2)])))
    app = create_app(dbname=hx.pb_db, public_key=hx.keys.pub, turn_deps=c.deps)
    with TestClient(app, headers={"Authorization": "Bearer " + c.auth}) as api:
        def post(path, **data):
            res = api.post(path, json={"session_id": c.session_id, **data})
            assert res.status_code == 200
            return res.json()["answers"]

        cards = post("/ask", question="both measures separately")
        assert [card["status"] for card in cards] == ["ok","ok"]
        c.llm.script = edit_script(group(hx.text_dim()))
        card, = post("/ask", question="same by group")
        assert card["status"] == "clarify" and len(card["clarify_options"]) == 2
        picked, = post("/clarify", clarify_state_id=card["clarify_state_id"],
                       option_label=card["clarify_options"][1]["label"])
        assert picked["status"] == "ok"
        c.llm.script = edit_script(group(hx.text_dim()))
        final, = post("/ask", question="same grouping again")
        assert final["status"] == "ok"
        assert hx.shape.calls[-1][0].ir.measures == [hx.world.w.measure_2]

