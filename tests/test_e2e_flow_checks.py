"""v1 e2e lane, item 1 (unit part): the per-turn flow checks of scripts/e2e_checks.py. No LLM, no database.
They check the flow only (status, narrative or notice, how_made, metrics, no rows); never the numbers."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phase_b.contracts.response import AnswerCard, HowMade, TurnMetrics, TurnResponse
from phase_b.contracts.run import VisualData, VisualSpec
from scripts import e2e_checks as ck

HOW = HowMade(definitions={}, filters_applied=[], date_ranges=[], compare_mode=None, null_handling=[],
              share_scope=None, rank_mode=None, grain_rollup=None, missing_key_policy=None, rls_applied=False,
              data_as_of={}, freshness_gap=None, stale=False, model_version=1, engine="cube")


def card(status="ok", route="data", narrative="text", notice=None, how=HOW, **kw):
    return AnswerCard(sub_question_id="sq_1", question_span="s", route=route, status=status,
                      narrative=narrative, narrative_notice=notice, how_made=how,
                      verdict_target_id="t:sq_1", **kw)


def resp(*cards, **m):
    base = dict(llm_calls=2, tool_calls=1, tokens_in=100, tokens_out=40, cost_usd=0.01,
                warehouse_statements=1, cache_hits=0, latency_ms=900, per_step_ms={"b4": 400, "cards": 500})
    return TurnResponse(turn_id="t", trace_id="tr", turn_summary=None, answers=list(cards),
                        metrics=TurnMetrics(**{**base, **m}))


def test_a_good_turn_has_no_problems():
    assert ck.check_turn(resp(card())) == []


def test_an_error_card_is_a_problem():
    assert any("error" in p for p in ck.check_turn(resp(card(status="error", narrative=None, how=None))))


def test_an_ok_card_needs_a_narrative_or_a_notice():
    assert ck.check_turn(resp(card(narrative=None, notice="withheld"))) == []
    assert any("narrative" in p for p in ck.check_turn(resp(card(narrative=None))))


def test_a_data_card_needs_how_made_but_a_clarify_card_does_not():
    assert any("how_made" in p for p in ck.check_turn(resp(card(how=None))))
    assert ck.check_turn(resp(card(status="clarify", route="clarify", narrative=None, how=None),
                              warehouse_statements=0)) == []


def test_metrics_must_be_recorded():
    assert any("tokens" in p for p in ck.check_turn(resp(card(), tokens_in=0, tokens_out=0)))
    assert any("cost" in p for p in ck.check_turn(resp(card(), cost_usd=0.0)))
    assert any("statements" in p for p in ck.check_turn(resp(card(), warehouse_statements=0)))
    assert any("per_step_ms" in p for p in ck.check_turn(resp(card(), per_step_ms={})))


def test_a_refused_turn_needs_no_statements():
    r = resp(card(status="policy_denied", route="data", narrative=None, how=None), warehouse_statements=0)
    assert ck.check_turn(r) == []


def _with_values(rows):
    spec = VisualSpec(kind="bar_h", run_ids=["r"], title="T", subtitle="", measure="v.m", dimension="v.d",
                      priority=1, data=VisualData(columns=["v.d", "v.m"], rows=rows))
    return resp(card(charts=[spec]))


def test_rows_in_a_stored_blob_are_found():
    r = _with_values([["north", 1234567.5]])
    assert ck.check_no_rows(r, ['{"rows": [[1]]}'])
    assert ck.check_no_rows(r, ['{"x": "1234567.5"}'])
    assert ck.check_no_rows(r, ['{"x": "no data here"}']) == []


# ---- hidden vs unknown: the two outcomes must be the same in form (apart from the echoed word) ----
from phase_b.contracts.plan import ClarifyOption  # noqa: E402


def _clarify(q, opts):
    return card(status="clarify", route="clarify", narrative=None, how=None, clarify_question=q,
                clarify_options=[ClarifyOption(label=o, ir_patch={}) for o in opts])


def test_form_of_hides_the_echoed_word_and_the_option_order():
    a = resp(_clarify("There is no measure called measure_a. Which one?", ["y", "x"]), warehouse_statements=0)
    b = resp(_clarify("There is no measure called measure_zzz. Which one?", ["x", "y"]), warehouse_statements=0)
    assert ck.form_of(a, "measure_a") == ck.form_of(b, "measure_zzz")


def test_form_of_sees_a_different_status_wording_or_option():
    base = resp(_clarify("There is no measure called measure_a. Which one?", ["x"]), warehouse_statements=0)
    other_status = resp(card(status="not_covered", route="not_covered", narrative=None, how=None),
                        warehouse_statements=0)
    other_words = resp(_clarify("That measure is hidden. Which one?", ["x"]), warehouse_statements=0)
    other_option = resp(_clarify("There is no measure called measure_a. Which one?", ["x", "z"]),
                        warehouse_statements=0)
    for r in (other_status, other_words, other_option):
        assert ck.form_of(r, "measure_a") != ck.form_of(base, "measure_a")


def test_differences_between_the_two_run_sets_are_listed():
    f1 = ck.form_of(resp(_clarify("q", ["x"]), warehouse_statements=0), "m")
    f2 = ck.form_of(resp(_clarify("other", ["x"]), warehouse_statements=0), "m")
    assert ck.form_differences([f1, f1], [f1]) == []
    assert ck.form_differences([f1], [f2])
