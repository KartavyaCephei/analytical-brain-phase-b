"""C3 interface acceptance tests. Synthetic in-memory engine; no warehouse calls.

Run only by the coordinator. The existing session-level test lock still applies.
Infrastructure and B0-B7 are stubbed; run_turn, card fan-out, run shaping,
visual/narration/check wiring and persistence boundaries remain real.
"""
from __future__ import annotations

import asyncio
import dataclasses
import inspect
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Mapping, get_type_hints

import pytest

from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import CrossFactCombine, PlannedSubQuestion, PlanOutput
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun
from phase_b.flow.b7_validate import ValidateResult
from phase_b.flow import b10_shape, steps, turn


NOW = datetime(2025, 3, 15, tzinfo=timezone.utc)
SENTINELS = ("SENTINEL_ROW_9", 987654.321)
MEASURE = "events_a.measure_b"
DIM = "events_a.region_code"


def ir(measure=MEASURE):
    return IRv1(view="view_a", measures=[measure], time=TimeRange(kind="all_time"))


def question(sid="sq_1", count=1, combine=None):
    return PlannedSubQuestion(
        sub_question_id=sid, question_span="Synthetic total", route="data",
        query_plans=[ir() for _ in range(count)], purposes=["headline_kpi"] * count,
        combine=combine)


def run_model():
    return QueryRun(run_id="sq_1_r0", sub_question_id="sq_1", purpose="headline_kpi",
                    ir=ir(), sql=None, params=None, statements=0, rows_meta=None,
                    shape=None, status="ok")


def test_shaped_run_moves_without_changing_its_frozen_thirteen_fields():
    cls = steps.ShapedRun
    assert b10_shape.ShapedRun is cls
    assert cls.__module__ == "phase_b.flow.steps"
    assert [f.name for f in dataclasses.fields(cls)] == [
        "run", "rows", "subtitle", "measure_label", "unit", "dimension_label",
        "display_formats", "asked_for", "suggestions", "message", "narrate", "notices", "aux_runs",
        "no_data_buckets", "columns", "measure_labels"]     # the first thirteen are unchanged; Q13, NAM and CMP-3 append
    first = cls(run_model(), [], "", "measure_b", None, None)
    second = cls(run_model(), [], "", "measure_b", None, None)
    assert (first.asked_for, first.message, first.narrate) == (False, None, True)
    for name in ("display_formats", "suggestions", "notices", "aux_runs"):
        assert not getattr(first, name)
        assert getattr(first, name) is not getattr(second, name)
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.rows = []


@pytest.mark.parametrize("rows", [[SENTINELS], []])
def test_fake_shape_wraps_query_run_and_preserves_rows_by_column(rows):
    original = run_model()
    shaped = asyncio.run(steps.FakeShape().shape(None, None, original, rows, [DIM, MEASURE]))
    assert isinstance(shaped, steps.ShapedRun)
    assert isinstance(shaped.run, QueryRun)
    assert shaped.run.run_id == original.run_id
    assert shaped.run.rows_meta.row_count == len(rows)
    assert shaped.rows == [dict(zip([DIM, MEASURE], row)) for row in rows]
    assert original.shape is None


def test_protocols_fakes_and_new_signatures():
    cases = [
        (steps.ShapeStep, steps.FakeShape(), "shape", ["ctx", "gctx", "run", "rows", "columns", "resolved"], True),
        (steps.NarrateStep, steps.FakeNarrate(), "narrate", ["ctx", "card", "runs", "shaped", "question"], True),
        (steps.NumberCheckStep, steps.FakeNumberCheck(), "check", ["ctx", "narrative", "runs", "shaped", "question"], False),
        (steps.CardVisualsStep, steps.FakeCardVisuals(), "build", ["ctx", "card", "shaped"], False),
    ]
    for proto, fake, method, names, is_async in cases:
        assert isinstance(fake, proto)
        assert not isinstance(object(), proto)
        assert list(inspect.signature(getattr(fake, method)).parameters) == names
        assert list(inspect.signature(getattr(proto, method)).parameters) == ["self", *names]
        assert inspect.iscoroutinefunction(getattr(fake, method)) is is_async
        assert inspect.iscoroutinefunction(getattr(proto, method)) is is_async
        if "shaped" in names:
            assert get_type_hints(getattr(proto, method))["shaped"] == Mapping[str, steps.ShapedRun]
    # GatewayContext is imported only under TYPE_CHECKING in steps.py.
    for method in (steps.ShapeStep.shape, steps.FakeShape.shape):
        assert get_type_hints(method, localns={"GatewayContext": object})["return"] is steps.ShapedRun
    assert get_type_hints(steps.CardVisualsStep.build)["return"] is AnswerCard
    assert get_type_hints(turn.TurnDeps)["card_visuals"] is steps.CardVisualsStep

    class OldNarrate:
        async def narrate(self, ctx, card, runs):
            pass

    class OldCheck:
        def check(self, narrative, runs):
            return True

    # Runtime Protocol checks inspect member presence, not argument signatures.
    for old, method, args in [(OldNarrate(), "narrate", (None, None, [], {})),
                              (OldCheck(), "check", (None, None, [], {}))]:
        with pytest.raises(TypeError):
            inspect.signature(getattr(old, method)).bind(*args)


def test_fake_visuals_returns_identical_card():
    card = turn._card("sq_1", "Synthetic total", "data", "ok")
    assert steps.FakeCardVisuals().build(None, card, {}) is card


@dataclasses.dataclass
class Resolved:
    ir: IRv1
    today: object = NOW.date()


class Recorder:
    def __init__(self):
        self.saved = []
        self.spans = []
        self.events = []
        self.visuals = []
        self.narrations = []
        self.checks = []
        self.barrier = None

    def save_turn(self, *args, **kwargs):
        self.saved.append((args, kwargs))

    def span(self, *args, **kwargs):
        self.spans.append((args, kwargs))

    def build(self, ctx, card, shaped):
        self.events.append((ctx.user.user_id, card.sub_question_id, "visuals"))
        # A harmless card change proves the returned card reaches narration and the response.
        built = card.model_copy(update={"follow_ups": ["Visuals built"]})
        self.visuals.append((ctx.user.user_id, built, shaped))
        return built

    async def narrate(self, ctx, card, runs, shaped, question=""):
        self.events.append((ctx.user.user_id, card.sub_question_id, "narrate"))
        self.narrations.append((ctx.user.user_id, card, runs, shaped))
        if self.barrier is not None:
            if len(self.narrations) == 2:
                self.barrier.set()
            await asyncio.wait_for(self.barrier.wait(), timeout=5)
        return steps.Narration(text="Verified")

    def check(self, ctx, narrative, runs, shaped, question=""):
        assert ctx.user.user_id                 # Q1: the turn's LoadedContext (tenant locale) reaches the check
        self.checks.append((narrative, runs, shaped))
        return True


@pytest.fixture
def harness(monkeypatch):
    rec = Recorder()
    plans = {"user_a": PlanOutput(sub_questions=[question()])}
    rows = {"user_a": [SENTINELS]}
    statuses = {}
    validation = {}

    async def verify(deps, token):
        return SimpleNamespace(user_id=token, tenant_id="tenant_synthetic", policy_hash="policy_synthetic")

    async def load(deps, user, session_id):
        return SimpleNamespace(user=user, tenant_id=user.tenant_id, model_version=1, manifest=None,
                               data_problems=[])

    async def plan(t, text, timings, **kwargs):
        return SimpleNamespace(status="ok", plan=plans[t.ctx.user.user_id], llm=None), None

    async def validate(t, sq, clarify_base):
        return ValidateResult(validation.get(sq.sub_question_id, "ok"), "deferred_feature")

    def no_connection():
        raise AssertionError("C3 tests must not open a database connection")

    async def db(deps, fn, *args, **kwargs):
        # Only these stubbed infrastructure functions may enter the database seam.
        assert fn in (turn._resolve_all, turn._detect, turn.turn_counter.count)
        return fn(None, *args, **kwargs)

    class Engine:
        async def run(self, query, user, gctx, **kwargs):
            await asyncio.sleep(0)
            status = statuses.get(query.measures[0], "ok")
            return SimpleNamespace(status=status, sql=None, params=None, from_cache=False,
                                   error_code=None, notes=[], rows=rows[user.user_id] if status == "ok" else [],
                                   columns=[DIM, MEASURE], truncated=False,   # EngineResult field (B2)
                                   row_units={})

    monkeypatch.setattr(turn, "_verify", verify)
    monkeypatch.setattr(turn, "_load", load)
    monkeypatch.setattr(turn, "_plan", plan)
    monkeypatch.setattr(turn, "_validate", validate)
    monkeypatch.setattr(turn, "_db", db)
    monkeypatch.setattr(turn, "gateway_context", lambda ctx, tid: SimpleNamespace(turn_id=tid))
    monkeypatch.setattr(turn.policy, "get_model", lambda manifest: None)         # the fake context has no model
    monkeypatch.setattr(turn.dates, "split", lambda info, user, sq: sq)
    monkeypatch.setattr(turn.b6_resolve, "resolve_ir", lambda query, ctx, **kw: Resolved(query))
    monkeypatch.setattr(turn, "_resolve_all", lambda conn, live, ctx, queries: [[] for _ in queries])
    monkeypatch.setattr(turn, "_detect", lambda conn, live, ctx, sq, resolved: (resolved.ir, None, None))
    monkeypatch.setattr(turn.turn_counter, "count", lambda conn, tenant, tid: 0)
    deps = turn.TurnDeps(
        public_key="synthetic", store_connect=no_connection, engine=Engine(), llm=None, embed_fn=None,
        live_for=lambda ctx, gctx: None, distinct_for=lambda ctx, gctx: None,
        shape=steps.FakeShape(), card_visuals=rec, narrate=rec, number_check=rec,
        answer=steps.FakeAnswer(), session=rec, trace=rec, now=lambda: NOW)

    async def run(user="user_a"):
        return await turn.run_turn(user, "Synthetic total", None, deps=deps)

    return SimpleNamespace(rec=rec, plans=plans, rows=rows, statuses=statuses, validation=validation,
                           deps=deps, run=run)


def assert_delivery(rec, expected):
    assert len(rec.narrations) == len(rec.checks) == len(rec.visuals) == len(expected)
    for user, card, runs, shaped in rec.narrations:
        assert shaped.keys() == expected[user].keys()
        assert {rid: s.rows for rid, s in shaped.items()} == expected[user]
        assert all(isinstance(s, steps.ShapedRun) for s in shaped.values())
        assert all(isinstance(r, QueryRun) for r in runs)
        assert all(next(r for r in runs if r.run_id == rid) == s.run for rid, s in shaped.items())
        assert card.follow_ups == ["Visuals built"]
        assert sum(mapping is shaped for _, _, mapping in rec.checks) == 1
        assert sum(mapping is shaped for _, _, mapping in rec.visuals) == 1


def test_rows_reach_narrate_and_check_but_never_session_or_trace(harness):
    h = harness
    response = asyncio.run(h.run())
    assert response.answers[0].status == "ok"
    assert_delivery(h.rec, {"user_a": {"sq_1_r0": [dict(zip([DIM, MEASURE], SENTINELS))]}})
    assert len(h.rec.saved) == 1 and h.rec.spans
    recorded = repr((h.rec.saved, h.rec.spans))
    for value in SENTINELS:
        assert str(value) not in recorded
    assert response.answers[0].follow_ups == ["Visuals built"]


def test_concurrent_turns_with_identical_run_ids_keep_rows_isolated(harness):
    h = harness
    h.plans["user_b"] = h.plans["user_a"]
    h.rows["user_b"] = [("SENTINEL_ROW_OTHER", 123456.789)]

    async def both():
        h.rec.barrier = asyncio.Event()
        return await asyncio.wait_for(asyncio.gather(h.run(), h.run("user_b")), timeout=10)

    responses = asyncio.run(both())
    assert all(r.answers[0].status == "ok" for r in responses)
    assert len({r.turn_id for r in responses}) == 2
    assert_delivery(h.rec, {u: {"sq_1_r0": [dict(zip([DIM, MEASURE], rs[0]))]}
                            for u, rs in h.rows.items()})
    assert h.rec.narrations[0][3] is not h.rec.narrations[1][3]
    assert len(h.rec.saved) == 2
    for row in h.rows.values():
        for value in row[0]:
            assert str(value) not in repr((h.rec.saved, h.rec.spans))


@pytest.mark.parametrize("status", ["ok", "partial", "empty", "policy_denied", "not_covered", "error"])
def test_visuals_once_before_narrate_only_for_data_bearing_statuses(harness, status):
    h = harness
    if status == "partial":
        sq = question(count=2)
        sq = sq.model_copy(update={"query_plans": [ir(), ir("events_a.measure_c")]})
        h.plans["user_a"] = PlanOutput(sub_questions=[sq])
        h.statuses["events_a.measure_c"] = "error"
    elif status in ("policy_denied", "not_covered"):
        h.validation["sq_1"] = status
    else:
        h.statuses[MEASURE] = status
    response = asyncio.run(h.run())
    assert response.answers[0].status == status
    if status in ("ok", "partial", "empty"):
        assert h.rec.events == [("user_a", "sq_1", "visuals"), ("user_a", "sq_1", "narrate")]
        expected_rows = [] if status == "empty" else [dict(zip([DIM, MEASURE], SENTINELS))]
        assert_delivery(h.rec, {"user_a": {"sq_1_r0": expected_rows}})
    else:
        assert h.rec.events == h.rec.visuals == h.rec.narrations == h.rec.checks == []


@pytest.mark.parametrize("case", [1, 2, 3])
def test_crossview_rows_and_derived_values_reach_all_consumers(harness, monkeypatch, case):
    h = harness
    sq = question(count=2, combine=CrossFactCombine(side_indices=[0, 1], ops=["diff"]))
    sq = sq.model_copy(update={"query_plans": [ir(), ir("events_b.measure_c")]})
    h.plans["user_a"] = PlanOutput(sub_questions=[sq])
    derived, labels = {"diff": 12.0}, {"pct_diff": "new (baseline was 0)"}

    async def cross(*args, **kwargs):
        return SimpleNamespace(status="ok", sql=None, params=None, statements=1, error_code=None, units={},
                               notes=[], case=case, rows=[SENTINELS], columns=[DIM, MEASURE],
                               side_totals={0: {MEASURE: 20.0}, 1: {"events_b.measure_c": 8.0}},
                               derived_metrics=derived, derived_labels=labels,
                               side_status={0: "ok", 1: "ok"}, offered_alternative=None)

    monkeypatch.setattr(turn, "run_crossview", cross)
    response = asyncio.run(h.run())
    assert response.answers[0].status == "ok"
    expected = [dict(zip([DIM, MEASURE], SENTINELS))] if case == 2 else [
        {MEASURE: 20.0, "events_b.measure_c": 8.0}]
    assert_delivery(h.rec, {"user_a": {"sq_1_r0": expected}})
    run = h.rec.narrations[0][2][0]
    # one key helper (owner, 19 Dec 2026): engine op keys become derived_key(op, measure of the run)
    from phase_b.flow.b10_shape import derived_key
    assert run.derived_metrics == {derived_key("diff", MEASURE): 12.0}
    assert run.derived_labels == {derived_key("pct_diff", MEASURE): "new (baseline was 0)"}
    assert h.rec.narrations[0][3][run.run_id].run == run


def test_multiple_cards_get_separate_run_maps(harness):
    h = harness
    h.plans["user_a"] = PlanOutput(sub_questions=[question(), question("sq_2")])
    response = asyncio.run(h.run())
    assert [c.status for c in response.answers] == ["ok", "ok"]
    assert len(h.rec.visuals) == len(h.rec.narrations) == len(h.rec.checks) == 2
    for _, card, runs, shaped in h.rec.narrations:
        assert set(shaped) == {f"{card.sub_question_id}_r0"}
        assert len(runs) == 1
        assert sum(mapping is shaped for _, _, mapping in h.rec.checks) == 1
        assert sum(mapping is shaped for _, _, mapping in h.rec.visuals) == 1
        assert [event for event in h.rec.events if event[1] == card.sub_question_id] == [
            ("user_a", card.sub_question_id, "visuals"), ("user_a", card.sub_question_id, "narrate")]
    assert h.rec.narrations[0][3] is not h.rec.narrations[1][3]


def test_no_match_empty_card_still_builds_visuals(harness, monkeypatch):
    h = harness
    monkeypatch.setattr(turn, "_apply_values", lambda query, values: turn._Values(query, kind="empty"))
    response = asyncio.run(h.run())
    assert response.answers[0].status == "empty"
    assert len(h.rec.visuals) == 1
    assert h.rec.visuals[0][2] == {}
    assert response.answers[0].follow_ups == ["Visuals built"]
    # Empty cards need no LLM call; if the interface is invoked, visuals must precede it.
    assert h.rec.events[0] == ("user_a", "sq_1", "visuals")



# ---- owner decisions 19 Dec 2026: B6 ResolvedIR reaches shape; a NULL cross-view side is labelled
def test_shape_protocol_resolved_is_the_b6_resolved_ir():
    from phase_b.flow.b6_resolve import ResolvedIR
    hints = get_type_hints(steps.ShapeStep.shape, localns={"GatewayContext": object})
    assert hints["resolved"] == (ResolvedIR | None)
    assert inspect.signature(steps.ShapeStep.shape).parameters["resolved"].default is None


class ResolvedSpy(steps.FakeShape):
    def __init__(self):
        self.seen = []

    async def shape(self, ctx, gctx, run, rows, columns, resolved=None):
        self.seen.append((run.run_id, resolved))
        return await super().shape(ctx, gctx, run, rows, columns, resolved)


def test_turn_passes_each_runs_own_b6_resolved_to_shape(harness, monkeypatch):
    h = harness
    sq = question(count=2)
    sq = sq.model_copy(update={"query_plans": [ir(), ir("events_a.measure_c")]})
    h.plans["user_a"] = PlanOutput(sub_questions=[sq])
    made = {}

    def resolve(query, ctx, **kw):
        made[query.measures[0]] = Resolved(query)
        return made[query.measures[0]]

    monkeypatch.setattr(turn.b6_resolve, "resolve_ir", resolve)
    spy = ResolvedSpy()
    h.deps.shape = spy
    asyncio.run(h.run())
    seen = dict(spy.seen)
    # the B6 facts of each plan (its own object's fields), with the final IR (finding 4)
    assert seen["sq_1_r0"] == made[MEASURE] and seen["sq_1_r0"].today is made[MEASURE].today
    assert seen["sq_1_r1"] == made["events_a.measure_c"]


@pytest.mark.parametrize("case", [1, 3])
def test_crossview_side_resolved_and_null_side_labelled_baseline_missing(harness, monkeypatch, case):
    h = harness
    sq = question(count=2, combine=CrossFactCombine(side_indices=[0, 1], ops=["diff", "pct_diff"]))
    sq = sq.model_copy(update={"query_plans": [ir(), ir("events_b.measure_c")]})
    h.plans["user_a"] = PlanOutput(sub_questions=[sq])
    made = []

    def resolve(query, ctx, **kw):
        made.append(Resolved(query))
        return made[-1]

    async def cross(*args, **kwargs):
        return SimpleNamespace(status="ok", sql=None, params=None, statements=2, error_code=None, units={},
                               notes=[], case=case, rows=[], columns=[],
                               side_totals={0: {MEASURE: 20.0}, 1: {"events_b.measure_c": None}},
                               derived_metrics={"diff": None, "pct_diff": None},
                               derived_labels={"pct_diff": "kept label"},
                               side_status={0: "ok", 1: "ok"}, offered_alternative=None)

    monkeypatch.setattr(turn.b6_resolve, "resolve_ir", resolve)
    monkeypatch.setattr(turn, "run_crossview", cross)
    spy = ResolvedSpy()
    h.deps.shape = spy
    response = asyncio.run(h.run())
    assert response.answers[0].status == "ok"
    assert spy.seen == [("sq_1_r0", made[0])]
    run = h.rec.narrations[0][2][0]
    from phase_b.flow.b10_shape import derived_key
    dk, pk = derived_key("diff", MEASURE), derived_key("pct_diff", MEASURE)
    assert run.derived_metrics == {dk: None, pk: None}
    # a None value without an engine label gets the owner's label; an engine label is kept
    assert run.derived_labels == {dk: turn.LABEL_BASELINE_MISSING, pk: "kept label"}
    assert turn.LABEL_BASELINE_MISSING == "baseline missing"
    assert h.rec.narrations[0][3]["sq_1_r0"].run == run


# ---- opus review of turn.py (19 Dec 2026): findings 1-4, 6
M_C, M_D = "events_a.measure_c", "events_b.measure_d"


def _three_plans_cross_on_1_2(h, monkeypatch, case=1):
    sq = question(count=3, combine=CrossFactCombine(side_indices=[1, 2], ops=["diff"]))
    sq = sq.model_copy(update={"query_plans": [ir(), ir(M_C), ir(M_D)]})
    h.plans["user_a"] = PlanOutput(sub_questions=[sq])

    async def cross(*args, **kwargs):
        return SimpleNamespace(status="ok", sql=None, params=None, statements=2, error_code=None, units={},
                               notes=[], case=case, rows=[], columns=[],
                               side_totals={1: {M_C: 20.0}, 2: {M_D: 8.0}},
                               derived_metrics={"diff": 12.0}, derived_labels={},
                               side_status={1: "ok", 2: "ok"}, offered_alternative=None)

    monkeypatch.setattr(turn, "run_crossview", cross)


def test_f1_cross_run_id_uses_its_first_side_index_so_ids_never_clash(harness, monkeypatch):
    h = harness
    _three_plans_cross_on_1_2(h, monkeypatch)
    response = asyncio.run(h.run())
    assert response.answers[0].status == "ok"
    runs, shaped = h.rec.narrations[0][2], h.rec.narrations[0][3]
    assert sorted(r.run_id for r in runs) == ["sq_1_r0", "sq_1_r1"]
    assert shaped["sq_1_r0"].rows == [dict(zip([DIM, MEASURE], SENTINELS))]
    assert shaped["sq_1_r1"].rows == [{M_C: 20.0, M_D: 8.0}]
    from phase_b.flow.b10_shape import derived_key
    assert next(r for r in runs if r.run_id == "sq_1_r1").derived_metrics == {derived_key("diff", M_C): 12.0}


class ErrorShape(steps.FakeShape):
    """Shape marks one run as error (as B10 does for a share without a denominator)."""
    async def shape(self, ctx, gctx, run, rows, columns, resolved=None):
        out = await super().shape(ctx, gctx, run, rows, columns, resolved)
        if run.ir.measures[0] == M_C:
            out = dataclasses.replace(out, run=out.run.model_copy(update={"status": "error"}))
        return out


def test_f2_a_run_that_shape_marks_error_never_reaches_visuals_narrate_or_check(harness):
    h = harness
    sq = question(count=2).model_copy(update={"query_plans": [ir(), ir(M_C)]})
    h.plans["user_a"] = PlanOutput(sub_questions=[sq])
    h.deps.shape = ErrorShape()
    response = asyncio.run(h.run())
    assert response.answers[0].status == "partial"
    assert_delivery(h.rec, {"user_a": {"sq_1_r0": [dict(zip([DIM, MEASURE], SENTINELS))]}})
    assert [r.status for r in h.rec.narrations[0][2]] == ["ok", "error"]


class BrokenVisuals:
    def build(self, ctx, card, shaped):
        raise RuntimeError("visuals bug")


class MeddlingVisuals:
    def build(self, ctx, card, shaped):
        return card.model_copy(update={"status": "error", "narrative": "x", "verdict_target_id": "other",
                                       "follow_ups": ["Visuals built"]})


def test_f3_a_visuals_failure_degrades_the_card_not_its_status_or_runs(harness):
    h = harness
    h.deps.card_visuals = BrokenVisuals()
    response = asyncio.run(h.run())
    card = response.answers[0]
    assert card.status == "ok"
    assert card.kpi_cards == card.charts == card.tables == card.overflow_tables == []
    assert len(h.rec.narrations) == 1 and len(h.rec.checks) == 1        # narrate still runs
    saved_runs = h.rec.saved[0][1]["runs_by_card"]["sq_1"]
    assert [r.run_id for r in saved_runs] == ["sq_1_r0"]                  # runs are kept
    steps_seen = [kw.get("step") for _, kw in h.rec.spans]
    assert "visuals_error" in steps_seen and "card_error" not in steps_seen


def test_f3_visuals_can_change_only_the_visual_fields(harness):
    h = harness
    h.deps.card_visuals = MeddlingVisuals()
    response = asyncio.run(h.run())
    card = response.answers[0]
    assert card.status == "ok" and card.verdict_target_id == "sq_1_r0"
    assert card.narrative == "Verified"


def test_f4_shape_gets_resolved_holding_the_final_ir(harness, monkeypatch):
    h = harness
    final = ir().model_copy(update={"limit": 5})
    monkeypatch.setattr(turn, "_detect", lambda conn, live, ctx, sq, resolved: (final, None, None))
    spy = ResolvedSpy()
    h.deps.shape = spy
    asyncio.run(h.run())
    (_, resolved), = spy.seen
    assert resolved.ir == final


@pytest.mark.parametrize("null_side,label", [(1, "baseline missing"), (0, "value missing")])
def test_f6_null_side_label_names_the_side_that_is_null(harness, monkeypatch, null_side, label):
    h = harness
    sq = question(count=2, combine=CrossFactCombine(side_indices=[0, 1], ops=["diff"],
                                                     baseline_side_index=1))
    sq = sq.model_copy(update={"query_plans": [ir(), ir(M_D)]})
    h.plans["user_a"] = PlanOutput(sub_questions=[sq])
    totals = {0: {MEASURE: 20.0}, 1: {M_D: 8.0}}
    totals[null_side] = {k: None for k in totals[null_side]}

    async def cross(*args, **kwargs):
        return SimpleNamespace(status="ok", sql=None, params=None, statements=2, error_code=None, units={},
                               notes=[], case=3, rows=[], columns=[], side_totals=totals,
                               derived_metrics={"diff": None}, derived_labels={},
                               side_status={0: "ok", 1: "ok"}, offered_alternative=None)

    monkeypatch.setattr(turn, "run_crossview", cross)
    asyncio.run(h.run())
    from phase_b.flow.b10_shape import derived_key
    assert h.rec.narrations[0][2][0].derived_labels == {derived_key("diff", MEASURE): label}


class MessageShape(steps.FakeShape):
    async def shape(self, ctx, gctx, run, rows, columns, resolved=None):
        out = await super().shape(ctx, gctx, run, rows, columns, resolved)
        return dataclasses.replace(out, message="No data in this time range.") if not rows else out


def test_r6_an_empty_card_shows_the_shape_message_as_its_notice(harness):
    """Spec 7.6 / 10 (empty: a note + suggestions, no LLM): the B10 message reaches the card."""
    h = harness
    h.statuses[MEASURE] = "empty"
    h.deps.shape = MessageShape()
    card = asyncio.run(h.run()).answers[0]
    assert card.status == "empty"
    assert card.narrative_notice == "No data in this time range."


# ---- spec 16 amendment 12: the values channel reaches the live response only, never S4 or traces
def test_a12_values_reach_the_response_but_s4_and_traces_get_none(harness, monkeypatch):
    from phase_b.flow import step_visuals
    h = harness
    monkeypatch.setattr(step_visuals, "visible_members", lambda ctx, members: set(members))
    h.deps.card_visuals = step_visuals.DefaultCardVisualsStep()
    response = asyncio.run(h.run())
    card = response.answers[0]
    assert card.kpi_cards and card.kpi_cards[0].data.rows == [[SENTINELS[1]]]
    (args, kwargs), = h.rec.saved
    stored = kwargs["response"]
    assert all(v.data is None for c in stored.answers for v in (*c.kpi_cards, *c.charts))
    assert all(t.data is None for c in stored.answers for t in (*c.tables, *c.overflow_tables))
    recorded = repr((h.rec.saved, h.rec.spans))
    for value in SENTINELS:
        assert str(value) not in recorded



# ---- one derived key (owner, 19 Dec 2026): a cross-view card shows its derived KPI cards
def test_dk_crossview_derived_values_reach_the_real_visuals_as_kpi_cards(harness, monkeypatch):
    from phase_b.flow import step_visuals
    from phase_b.flow.b10_shape import derived_key
    h = harness
    monkeypatch.setattr(step_visuals, "visible_members", lambda ctx, members: set(members))
    h.deps.card_visuals = step_visuals.DefaultCardVisualsStep()
    sq = question(count=2, combine=CrossFactCombine(side_indices=[0, 1], ops=["diff", "pct_diff"]))
    sq = sq.model_copy(update={"query_plans": [ir(), ir(M_D)]})
    h.plans["user_a"] = PlanOutput(sub_questions=[sq])

    async def cross(*args, **kwargs):
        return SimpleNamespace(status="ok", sql=None, params=None, statements=2, error_code=None, units={},
                               notes=[], case=1, rows=[], columns=[],
                               side_totals={0: {MEASURE: 20.0}, 1: {M_D: 8.0}},
                               derived_metrics={"diff": 12.0, "pct_diff": 1.5}, derived_labels={},
                               side_status={0: "ok", 1: "ok"}, offered_alternative=None)

    monkeypatch.setattr(turn, "run_crossview", cross)
    card = asyncio.run(h.run()).answers[0]
    by_series = {tuple(k.series): k for k in card.kpi_cards}
    for op, value in (("diff", 12.0), ("pct_diff", 1.5)):
        kpi = by_series[(derived_key(op, MEASURE),)]
        assert kpi.data.rows == [[value]]
