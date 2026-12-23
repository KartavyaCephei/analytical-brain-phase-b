"""Step 4f, B14: verdict ids, summary, HowMade disclosures 1-7, SQL (brief docs/briefs/dev3-step-4f.md).
Visuals, tables and overflow come from 4d's card-visuals step and are not built here."""
from __future__ import annotations

import pytest

from phase_b.flow import b14_answer
from phase_b.flow.steps import FakeNumberCheck, Narration
from tests.fixtures.world4b_validate import W
from tests.fixtures.world4f import build, card, make_ctx, run

N = b14_answer.NOTE


def _how(resp, i=0):
    return resp.answers[i].how_made


def _notes(how) -> list[str]:
    return b14_answer.disclosures(how)


def _one(fx, ctx, labels=None, status="ok", **kw):
    r = run(fx, labels=labels, status=status)
    return build(b14_answer.AnswerBuilder(), ctx, [card(status=status)], {"sq_1": [r]}, **kw)


def test_verdict_ids_are_turn_id_and_sub_question_id(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    cs = [card("sq_1"), card("sq_2")]
    resp = build(b14_answer.AnswerBuilder(), ctx, cs, {"sq_1": [run(fx)], "sq_2": [run(fx, "sq_2", "r2")]})
    assert [a.verdict_target_id for a in resp.answers] == ["t1:sq_1", "t1:sq_2"]
    assert [a.sub_question_id for a in resp.answers] == ["sq_1", "sq_2"]


def test_turn_summary_only_when_verified(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    cs = [card("sq_1"), card("sq_2")]
    rb = {"sq_1": [run(fx)], "sq_2": [run(fx, "sq_2", "r2")]}

    async def summ(ctx, cards, runs_by_card, shaped):
        return "Summary text.", Narration(text="x", llm_calls=1, tokens_in=10, tokens_out=4, cost_usd=0.5)

    class Bad:
        def check(self, ctx, narrative, runs, shaped, question=""):
            return False
    ok = build(b14_answer.AnswerBuilder(summarize=summ, number_check=FakeNumberCheck()), ctx, cs, rb)
    bad = build(b14_answer.AnswerBuilder(summarize=summ, number_check=Bad()), ctx, cs, rb)
    assert ok.turn_summary == "Summary text." and bad.turn_summary is None
    assert (ok.metrics.llm_calls, ok.metrics.tokens_in, ok.metrics.tokens_out, ok.metrics.cost_usd) == (2, 10, 4, 0.5)
    assert bad.metrics.llm_calls == 2          # the call was made and paid for, even if the text was withheld
    assert build(b14_answer.AnswerBuilder(summarize=summ, number_check=FakeNumberCheck()), ctx,
                 cs[:1], {"sq_1": rb["sq_1"]}).turn_summary is None        # one card: no summary


def test_how_made_has_the_fixed_parts(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    how = _how(_one(fx, ctx))
    assert how.null_handling and how.model_version == ctx.model_version and how.engine
    assert how.sql == [] or how.sql == ["SELECT 1"]


def test_sql_is_given_to_every_role(fx, pb_db):
    """Owner, 23 Dec 2026 (EVI-8): `can_view_sql` hides nothing."""
    allowed = _how(_one(fx, make_ctx(fx, pb_db, role=W[fx.name].all_rows_role)))
    # the grants role of the fixture has no can_view_sql
    other = "role_a" if fx.name == "alpha" else None
    assert allowed.sql == ["SELECT 1"]
    if other:
        assert _how(_one(fx, make_ctx(fx, pb_db, role=other))).sql == ["SELECT 1"]


def test_accepted_repeated_grain_rows_are_disclosed_with_n(fx, pb_db, monkeypatch):
    """The loader only accepts a declared N equal to the measured one (0 on the fixtures), so the stored N is
    patched at the one place B14 reads it."""
    ctx = make_ctx(fx, pb_db)
    without = _notes(_how(_one(fx, ctx)))
    monkeypatch.setattr(b14_answer, "_repeated_rows", lambda info, ds: 7)
    with_n = _notes(_how(_one(fx, ctx)))
    assert any("includes 7 rows that share a grain key with another row, kept as stored" in t for t in with_n)
    assert not any("share a grain key" in t for t in without)


def test_a_dropped_filter_value_is_named_and_hidden_looks_the_same(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    t = _notes(_how(_one(fx, ctx, {f"{N}filter_dropped": "Zone 9"})))
    assert "Zone 9 was not found and was left out" in t
    assert not any(w in " ".join(t).lower() for w in ("denied", "hidden", "permission", "policy"))
    assert not any("filter" in x.lower() and "dropped" in x.lower() for x in _notes(_how(_one(fx, ctx))))


@pytest.mark.parametrize("code,text", [
    ("remainder", "remainder"), ("latest_snapshot", "<local 2024-12-31>"), ("duplicate_chart", "duplicate"),
    ("default_time_range", "default"), ("default_filters", "default")])
def test_other_disclosures_present_when_given_and_absent_when_not(fx, pb_db, code, text):
    ctx = make_ctx(fx, pb_db)
    val = {"remainder": "the sum of the dropped rows", "latest_snapshot": "2024-12-31",
           "duplicate_chart": "one", "default_time_range": "last 12 months",
           "default_filters": "status is active"}[code]
    if text.startswith("<local"):
        from phase_b.flow import fmt
        text = fmt.localize_dates("2024-12-31", b14_answer.policy.get_model(ctx.manifest).tenant.locale).lower()
    assert any(text in t.lower() for t in _notes(_how(_one(fx, ctx, {f"{N}{code}": val}))))
    assert _notes(_how(_one(fx, ctx))) == []


def test_mixed_policy_view_refusal_says_the_view_includes_data_you_cannot_access(fx, pb_db, monkeypatch):
    ctx = make_ctx(fx, pb_db)
    monkeypatch.setattr(b14_answer, "_datasets_of", lambda info, view: ["ds_1", "ds_2"])
    monkeypatch.setattr(b14_answer, "_governed", lambda info, ds: ds == "ds_1")
    resp = _one(fx, ctx, status="policy_denied")
    assert "this view includes data you do not have access to" in _notes(_how(resp))
    monkeypatch.setattr(b14_answer, "_governed", lambda info, ds: True)       # all governed: no mixed text
    assert not any("this view includes" in t for t in _notes(_how(_one(fx, ctx, status="policy_denied"))))


def test_the_turn_keeps_six_charts_and_demotes_the_rest_to_overflow_tables(fx, pb_db):
    from phase_b.contracts.run import VisualSpec
    ctx = make_ctx(fx, pb_db)

    def charts(sq, pr):
        return [VisualSpec(kind="bar_h", run_ids=[f"{sq}_r{i}"], title=f"t{i}", subtitle="s",
                           measure="m", dimension=f"d{i}", priority=pr) for i in range(3)]
    cs = [card(f"sq_{i}", charts=charts(f"sq_{i}", 1)) for i in (1, 2, 3)]
    resp = build(b14_answer.AnswerBuilder(), ctx, cs, {f"sq_{i}": [run(fx, f"sq_{i}", f"r{i}")] for i in (1, 2, 3)})
    assert sum(len(a.charts) for a in resp.answers) == 6
    assert sum(len(a.overflow_tables) for a in resp.answers) == 3 and len(resp.answers[2].overflow_tables) == 3


def test_a_second_card_that_did_not_run_does_not_trigger_the_summary(fx, pb_db):
    ctx = make_ctx(fx, pb_db)
    called = []

    async def summ(ctx, cards, runs_by_card, shaped):
        called.append(1)
        return "S", Narration(text="S", llm_calls=1)
    cs = [card("sq_1"), card("sq_2", status="policy_denied")]
    resp = build(b14_answer.AnswerBuilder(summarize=summ), ctx, cs,
                 {"sq_1": [run(fx)], "sq_2": [run(fx, "sq_2", "r2", status="policy_denied")]})
    assert not called and resp.turn_summary is None and resp.metrics.llm_calls == 1


def test_a_demoted_grouped_chart_keeps_its_series_column(fx, pb_db):
    from phase_b.contracts.run import VisualSpec
    ctx = make_ctx(fx, pb_db)
    v = VisualSpec(kind="bar_grouped", run_ids=["r1", "r2"], title="t", subtitle="s", measure="m",
                   dimension="d", series=["a", "b"], priority=1)
    resp = build(b14_answer.AnswerBuilder(max_charts=0), ctx, [card(charts=[v])], {"sq_1": [run(fx)]})
    ot = resp.answers[0].overflow_tables
    assert [t.run_id for t in ot] == ["r1", "r2"] and ot[0].columns == ["d", "a", "b", "m"]
