"""Step 4f: the shared disclosure constants, the producers of the notes, the default-KPI pack for broad questions
and the LLM view of session turns (no SQL or parameters). Synthetic names only."""
from __future__ import annotations

import json

from phase_b.flow import b4_extras, disclosures as D, notes
from phase_b.flow.b14_answer import AnswerBuilder
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.world4b_validate import W
from tests.fixtures.world4f import build, card, make_ctx, run


def test_constants_are_one_module_and_never_leak_the_key_prefix_to_users(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    r = run(fx, labels={f"{D.NOTE}filter_dropped": "Zone 9", f"{D.NOTE}default_filters": W[fx.name].dim})
    how = build(AnswerBuilder(), ctx, [card()], {"sq_1": [r]}).answers[0].how_made
    assert any(k.startswith(D.DISCLOSURE) for k in how.definitions)           # stored under the key ...
    assert D.shown(how) == ["Zone 9 was not found and was left out", "Default filters applied: "
                            + W[fx.name].dim.split(".")[-1].replace("_", " ").capitalize()]
    pub = D.public_definitions(how)                                           # ... but users never see the key
    assert not any(k.startswith(D.DISCLOSURE) for k in pub) and all(D.DISCLOSURE not in str(v) for v in pub.values())


def test_the_dropped_value_is_the_users_own_text_cleaned():
    assert notes.user_text("  Zone\n9\t ") == "Zone 9"
    assert len(notes.user_text("x" * 500)) <= 80
    assert notes.user_text("\x00\x07") == ""


def test_snapshot_note_reads_the_engine_note_date():
    assert notes.snapshot_note(["snap_b.measure_h: latest snapshot 2024-12-31", "other"]) == \
        {f"{D.NOTE}latest_snapshot": "2024-12-31"}
    assert notes.snapshot_note(["x"]) == {}


def test_default_notes_from_the_b6_applied_list():
    n = notes.default_notes(["default_time_range", "default_filter:ds_a.status", "default_filter:ds_a.kind"],
                            "2026-01-01 to 2026-12-19")
    assert n == {f"{D.NOTE}default_time_range": "2026-01-01 to 2026-12-19",
                 f"{D.NOTE}default_filters": "ds_a.status, ds_a.kind"}
    assert notes.default_notes(["all_time_default"], "all time") == {f"{D.NOTE}all_time_default": "all time"}
    assert notes.default_notes([], "x") == {}


def test_with_notes_adds_labels_and_keeps_the_runs_own_labels(fx):
    r = run(fx, labels={"k": "own"})
    out = notes.with_notes(r, {f"{D.NOTE}remainder": "x", "k": "other"})
    assert out.derived_labels == {"k": "own", f"{D.NOTE}remainder": "x"}


def test_remainder_row_of_a_share_is_disclosed_from_the_ir(fx, pb_db):
    from phase_b.contracts.ir import Share
    from tests.fixtures.world4b_validate import W
    from tests.fixtures.world4f import ir
    ctx = make_ctx(fx, pb_db)
    w = W[fx.name]
    r = run(fx, ir=ir(fx, dimensions=[w.dim], share=Share(measure=w.measure, by=w.dim, remainder_row=True)))
    how = build(AnswerBuilder(), ctx, [card()], {"sq_1": [r]}).answers[0].how_made
    assert "The remainder row is the sum of the dropped rows" in D.shown(how)
    assert "The remainder row is the sum of the dropped rows" not in D.shown(
        build(AnswerBuilder(), ctx, [card()], {"sq_1": [run(fx)]}).answers[0].how_made)


# ---------- broad question: the default KPI pack of the default view (spec 14.4 row 3)
def _kpi_doc(fx):
    def mutate(doc):
        h.views(doc)[0]["ext"]["default_kpis"] = [w4.measure_id(fx)]
    return mutate


def test_broad_question_gets_the_default_kpis_of_the_default_view(fx, pb_db):
    ctx = make_ctx(fx, pb_db, mutate=_kpi_doc(fx))
    pack = b4_extras.default_kpi_pack(ctx)
    assert pack == {"view": h.views(ctx.manifest)[0]["name"], "kpis": [w4.measure_id(fx)]}


def test_a_blocked_default_kpi_is_not_offered(fx, pb_db):
    def mutate(doc):
        _kpi_doc(fx)(doc)
        w4.m_role_blk(doc, fx)
    assert b4_extras.default_kpi_pack(make_ctx(fx, pb_db, role=w4.ROLE_BLK, mutate=mutate)) is None


def test_no_default_kpis_means_no_pack(fx, pb_db):
    def clear(doc):
        h.views(doc)[0]["ext"]["default_kpis"] = []
    assert b4_extras.default_kpi_pack(make_ctx(fx, pb_db, mutate=clear)) is None


def test_the_llm_sees_no_sql_or_parameters_of_earlier_turns():
    turns = [{"turn_id": "t1", "saved_at": "x", "cards": [{"sub_question_id": "sq_1", "route": "data",
              "status": "ok", "label": "span", "irs": [{"view": "v"}],
              "runs": [{"run_id": "r1", "sql": "SELECT secret", "params": ["p1"]}]}]}]
    out = b4_extras.turns_for_llm(turns)
    assert "SELECT" not in json.dumps(out) and "p1" not in json.dumps(out)
    assert out[0]["cards"][0]["irs"] == [{"view": "v"}] and out[0]["cards"][0]["run_ids"] == ["r1"]
    assert "sql" in turns[0]["cards"][0]["runs"][0]          # the stored payload is unchanged
