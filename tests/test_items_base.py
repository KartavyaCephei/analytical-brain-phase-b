"""Onboarding items, block C, base commit (spec section 0.2): the hooks in shared files. Synthetic fixtures, a
recorded LLM, no live model."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from phase_b import config
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import FollowUpEdit
from phase_b.engine import capabilities as cap
from phase_b.flow import b6_resolve, b7_gates, followup, routes, turn
from phase_b.flow import b7_validate as b7
from phase_b.index import policy
from phase_b.s1.loader import load
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures import world4b_validate as w
from tests.fixtures.companies import load_company, tenant_of, warehouse
from tests.test_items_gates import _alt, _blocking, _date_doc, _default_date
from tests.test_v11_followup import Conversation

pytest_plugins = ("tests.test_step4c_turn_e2e",)


@pytest.fixture
def audit(monkeypatch):
    """The audit rows of B7, without a database. Only for the tests that ask for it."""
    rows: list = []
    monkeypatch.setattr(b7.connect, "tenant_scope", lambda *a: nullcontext())
    monkeypatch.setattr(b7.security_audit, "write_event", lambda *a: rows.append(a))
    return rows


def _fake_turn(doc: dict, role: str):
    async def db(fn, *args, **kwargs):
        return fn(None, *args, **kwargs)

    async def span(*args, **kwargs):
        pass

    return SimpleNamespace(ctx=w.ctx_of(doc, role), turn_id="turn_base", question="how much", spans=("how much",),
                           now=None, db=db, span=span)


def _data_sq():
    x = w.W["alpha"]
    return w.card(plans=[IRv1(view=x.view, measures=[x.measure])])


# ================================================================ SRP-01
def test_split_returns_the_card_unchanged():
    """SRP-01."""
    from phase_b.flow import dates
    sq = _data_sq()
    user = w.ctx_of(w.doc_of("alpha"), w.W["alpha"].all_rows_role).user
    assert dates.split(policy.get_model(w.doc_of("alpha")), user, sq) is sq


@pytest.mark.parametrize("hidden", [False, True], ids=["allowed_plan", "hidden_measure"])
def test_a_refusal_of_split_comes_after_the_policy_check(hidden, audit, monkeypatch):
    """SRP-01: the refusal is shown only when the B7 check on the given plan passes; B6 does not run."""
    from phase_b.flow import dates
    text = "Those two cannot be calculated together."
    monkeypatch.setattr(dates, "split", lambda info, user, sq: b7_gates.Refused("declared_date_not_supported", text))
    monkeypatch.setattr(b6_resolve, "resolve_ir", lambda *a, **k: pytest.fail("B6 ran"))
    x = w.W["alpha"]
    doc = w.doc_of("alpha")
    role = _blocking(doc, x.measure) if hidden else x.all_rows_role
    card, runs = asyncio.run(turn._card_pipeline(_fake_turn(doc, role), _data_sq()))
    assert runs == []
    if hidden:
        assert card.status == "policy_denied" and len(audit) == 1
    else:
        assert (card.status, card.not_covered_reason, card.not_covered_detail, card.narrative_notice) == \
            ("not_covered", "deferred_feature", "deferred_feature:declared_date_not_supported", text)
        assert audit == []


# ================================================================ SRP-02
def _explain(*members: str):
    return w.card(route="explain", explain_members=list(members))


def test_a_term_id_is_not_checked_against_members(audit):
    """SRP-02: no audit row; until the explain of terms exists, the text of an unknown member."""
    x = w.W["alpha"]
    doc = w.doc_of("alpha")
    t = _fake_turn(doc, x.all_rows_role)
    card, _ = asyncio.run(turn._card_pipeline(t, _explain("term:x")))
    assert (card.status, card.not_covered_reason, card.narrative) == \
        ("not_covered", "no_matching_member", routes.NO_DEFINITION_TEXT)
    info = policy.get_model(doc)
    assert not b7.restricted(SimpleNamespace(sub_questions=[_explain("term:x")]), info, t.ctx.user)
    assert "term:x" not in policy.allowed_members(info, t.ctx.user)
    assert audit == []


def test_a_hidden_member_next_to_a_term_is_still_audited(audit):
    """SRP-02: only the term is left out of the check and of the audit row."""
    x = w.W["alpha"]
    doc = w.doc_of("alpha")
    ctx = w.ctx_of(doc, _blocking(doc, x.measure))
    r = b7.validate(None, ctx, _explain("term:x", x.measure), turn_id="turn_base")
    assert r.status == "policy_denied" and len(audit) == 1
    assert "term:x" not in str(audit[0])


# ================================================================ SRP-03
@pytest.mark.parametrize("built, time_dim, saved, start", [
    (False, "declared", "declared", None),
    (True, "declared", None, None),
    (True, "other", "other", None),
    (True, "declared", None, date(2025, 3, 1)),
], ids=["not_built", "declared_date", "asked_date", "dated_period"])
def test_the_base_drops_the_declared_date_once_it_is_built(built, time_dim, saved, start, monkeypatch):
    """SRP-03."""
    x = w.W["alpha"]
    doc = _date_doc("alpha")
    monkeypatch.setitem(cap.DECLARATIONS, "measure.date", None if built else cap.DATE_NOT_SUPPORTED)
    names = {"declared": _alt("alpha"), "other": _default_date("alpha"), None: None}
    ir = IRv1(view=x.view, measures=[x.measure], time=TimeRange(kind="all_time", time_dim=names[time_dim]))
    end = date(2025, 4, 1) if start else None
    resolved = SimpleNamespace(ir=ir, time=SimpleNamespace(start=start, end=end, source="ir"))
    base = followup.base_of(resolved, w.ctx_of(doc, x.all_rows_role))
    assert base["time"]["time_dim"] == names[saved]
    if start:
        assert (base["time"]["start"], base["time"]["end"]) == ("2025-03-01", "2025-04-01")


# ================================================================ LEV-02
def test_level_down_takes_no_field_and_is_refused_for_now():
    """LEV-02."""
    edit = FollowUpEdit(op="level_down")
    with pytest.raises(ValidationError):
        FollowUpEdit(op="level_down", member="x")
    x = w.W["alpha"]
    with pytest.raises(followup.EditRefused):
        followup.apply_edits(IRv1(view=x.view, measures=[x.measure]), [edit])


# ================================================================ LEV-01
def test_a_message_of_the_follow_up_makes_one_card_without_a_query(hx, monkeypatch):
    """LEV-01: route acknowledge, status ok, the text as the narrative; sub_question gets the context."""
    c = Conversation(hx)
    c.start(hx.ir())
    seen = []

    def stub(question, follow_up, turns, ctx=None):
        seen.append(ctx)
        return followup.Message("There is nothing to do.")

    monkeypatch.setattr(followup, "sub_question", stub)
    answer = c.edit("one level down", {"op": "level_down"})
    assert [(a.route, a.status, a.narrative) for a in answer.answers] == \
        [("acknowledge", "ok", "There is nothing to do.")]
    assert answer.metrics.warehouse_statements == 0
    assert seen and seen[0].user is not None


def test_level_down_asks_for_the_full_question_for_now(hx):
    """LEV-02: the refused edit through a whole turn; no statement."""
    c = Conversation(hx)
    c.start(hx.ir())
    answer = c.edit("one level down", {"op": "level_down"})
    assert [(a.status, a.clarify_question) for a in answer.answers] == [("clarify", followup.Q_FULL)]
    assert answer.metrics.warehouse_statements == 0


# ================================================================ LEV-40, LEV-41
def test_the_loader_of_the_companies_takes_the_items_model():
    """LEV-40: default model.yaml without records; with items, model_items.yaml and the records beside it."""
    plain = load_company("subscription", None)
    items = load_company("subscription", None, items=True)
    assert "calculated_rules" not in str(plain.model) and plain.records == {}
    assert plain.model != items.model
    assert [r["kind"] for r in items.records["DataProblem"]] == ["duplicate_fee", "late_fee", "blank_value"]
    assert load_company("bank", None, items=True).records == {}            # no file beside the bank


def test_the_bank_has_an_area_with_a_date_for_its_locations(pb_db):
    """LEV-41, LEV-40: both bank models load and publish."""
    items = load_company("bank", None, items=True).model
    view = next(v for v in h.views(items) if v["name"] == "arrears")
    assert view["datasets"] == ["bank_locations"]
    assert view["measures"] == ["bank_locations.overdue_amount_total"]
    assert view["dimensions"] == ["bank_locations.region", "bank_locations.state", "bank_locations.city"]
    assert view["ext"]["default_time_dim"] == "bank_locations.snapshot_date"
    assert view["time_dimensions"] == ["bank_locations.snapshot_date"]
    with warehouse("bank", config.ADMIN_DSN) as dsn:
        rows = ReadOnlyRunner(dsn, budget=500)
        assert load(items, rows).blockers == []
        for model in (load_company("bank", None).model, items):
            pub = w4.publish_doc(SimpleNamespace(dsn=dsn), pb_db, model, tenant=tenant_of("bank"))
            assert {i["status"] for i in pub.manifest["_load_report"]} == {"ok"}
        import psycopg
        with psycopg.connect(dsn, autocommit=True) as conn:
            found = conn.execute("SELECT snapshot_date::text, COUNT(*) FROM wh_bank.bank_locations GROUP BY 1")
            assert found.fetchall() == [("2025-03-31", 4)]
