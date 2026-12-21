"""v1: the planner asks when a measure term is ambiguous (b4_ambiguity). Synthetic models only, no DB."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import PlanOutput, PlannedSubQuestion
from phase_b.contracts.user import UserContext
from phase_b.flow import b4_ambiguity as amb
from phase_b.index import policy

ROOT = Path(__file__).resolve().parent.parent


def _ds(name, measures):
    return {
        "name": name,
        "source": {"kind": "table", "identifier": ["wh", name]},
        "primary_key": ["row_id"],
        "fields": [
            {"name": "row_id", "expression": {"sql": "row_id"}, "datatype": "Integer"},
            {"name": "day", "expression": {"sql": "day"}, "datatype": "Date",
             "dimension": {"is_time": True},
             "nonportable_extensions": [{"vendor_name": "CEPHEI",
                                         "data": {"time_dimension": {"grain": "day"}}}]},
            {"name": "region", "expression": {"sql": "region"}, "datatype": "String",
             "dimension": {},
             "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"dimension": {}}}]},
        ],
        "metrics": [
            {"name": n, "expression": {"sql": f"SUM({n})"}, "datatype": "Decimal",
             "ai_context": {"synonyms": syn},
             "nonportable_extensions": [{"vendor_name": "CEPHEI",
                                         "data": {"unit": unit, "additivity": "additive"}}]}
            for n, syn, unit in measures],
        "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {
            "ident": {"parts": ["wh", name]}, "grain_keys": ["row_id"]}}],
    }


def _view(name, ds, measures):
    return {"name": name, "datasets": [ds], "measures": [f"{ds}.{m}" for m in measures],
            "dimensions": [f"{ds}.region"], "time_dimensions": [f"{ds}.day"],
            "ext": {"default_time_dim": f"{ds}.day"}}


def _doc(datasets, views):
    return {
        "version": "0.3.0.dev0", "name": "synthetic_terms", "datasets": datasets,
        "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {
            "tenant": {"locale": {"babel_locale": "en_US", "decimal_places": 2},
                       "calendar": {"type": "gregorian", "fiscal_year_start_month": 1,
                                    "fiscal_year_label": "end_year", "week_start": "mon",
                                    "timezone": "UTC"},
                       "warehouse_policy": {"loader_query_budget": 200, "loader_sampling": False},
                       "min_group_size": 1, "default_view": views[0]["name"],
                       "stale_after_hours": 48,
                       "roles": [{"name": "role_all", "access_scope": "all_rows"}],
                       "row_grants": []},
            "views": views}}],
    }


def two_view_model():
    return _doc(
        [_ds("north_rows", [("widget_value", ["widget sales"], "usd_a")]),
         _ds("south_rows", [("south_widget_value", ["south widget sales"], "usd_a")])],
        [_view("view_north", "north_rows", ["widget_value"]),
         _view("view_south", "south_rows", ["south_widget_value"])])


def one_view_model():
    return _doc(
        [_ds("rows_a", [("widget_base", ["widget"], "usd_a"),
                        ("red_widget_value", ["red widget value"], "usd_a"),
                        ("red_widget_volume", ["red widget count"], "count_a")])],
        [_view("view_one", "rows_a", ["widget_base", "red_widget_value", "red_widget_volume"])])


USER = UserContext(tenant_id="t", user_id="u", roles=["role_all"])


def _ir(view, measure, ds):
    return IRv1(view=view, measures=[measure], dimensions=[f"{ds}.region"],
                time=TimeRange(kind="relative", unit="month", n=1, anchor="to_date",
                               time_dim=f"{ds}.day"))


def _plan(irs):
    return PlanOutput(sub_questions=[PlannedSubQuestion(
        sub_question_id="q1", question_span="x", route="data", query_plans=irs,
        purposes=["headline_kpi"] * len(irs))])


def _ctx(doc):
    return SimpleNamespace(manifest=doc, user=USER)


Q_AMB = "What is the widget sales this month"


def test_ambiguous_across_views():
    doc = two_view_model()
    r = amb.detect(policy.get_model(doc), USER, Q_AMB)
    assert r.ambiguous
    assert set(r.views) == {"view_north", "view_south"}
    assert set(r.candidates) == {"north_rows.widget_value", "south_rows.south_widget_value"}


def test_apply_returns_clarify_with_valid_options():
    doc = two_view_model()
    ir = _ir("view_north", "north_rows.widget_value", "north_rows").model_copy(
        update={"dimensions": []})
    out = amb.apply(_plan([ir]), Q_AMB, _ctx(doc))
    sq = out.sub_questions[0]
    assert sq.route == "clarify" and sq.query_plans == [] and sq.purposes == []
    assert sq.clarify_question and len(sq.clarify_options) == 2
    irs = [IRv1.model_validate(o.ir_patch) for o in sq.clarify_options]
    by_view = {i.view: i for i in irs}
    assert by_view["view_south"].measures == ["south_rows.south_widget_value"]
    assert by_view["view_south"].time.time_dim == "south_rows.day"
    assert by_view["view_north"].measures == ["north_rows.widget_value"]
    assert len({o.label for o in sq.clarify_options}) == 2


def test_clear_question_not_ambiguous():
    doc = two_view_model()
    q = "What is the south widget sales this month"
    assert not amb.detect(policy.get_model(doc), USER, q).ambiguous
    plan = _plan([_ir("view_south", "south_rows.south_widget_value", "south_rows")])
    assert amb.apply(plan, q, _ctx(doc)) == plan


def test_one_view_two_units_asks():
    doc = one_view_model()
    r = amb.detect(policy.get_model(doc), USER, "show the red widget this month")
    assert r.ambiguous
    assert set(r.candidates) == {"rows_a.red_widget_value", "rows_a.red_widget_volume"}


def test_one_view_picking_word_not_ambiguous():
    doc = one_view_model()
    for q in ("show the red widget count this month", "show the red widget value this month"):
        assert not amb.detect(policy.get_model(doc), USER, q).ambiguous


def test_one_view_exact_holder_not_ambiguous():
    doc = one_view_model()
    assert not amb.detect(policy.get_model(doc), USER, "show the widget this month").ambiguous


def test_compare_plan_never_changed():
    doc = two_view_model()
    plan = _plan([_ir("view_north", "north_rows.widget_value", "north_rows"),
                  _ir("view_south", "south_rows.south_widget_value", "south_rows")])
    assert amb.apply(plan, Q_AMB, _ctx(doc)) == plan


def test_option_skipped_when_dimension_missing_gives_unchanged_plan():
    doc = two_view_model()
    ir = _ir("view_north", "north_rows.widget_value", "north_rows")
    ir = ir.model_copy(update={"dimensions": ["north_rows.region"]})
    # south view has no north member: only 1 option survives -> plan unchanged
    plan = _plan([ir])
    assert amb.apply(plan, Q_AMB, _ctx(doc)) == plan


def test_check_script_lists_shared_and_contained(tmp_path):
    import yaml
    f = tmp_path / "model.yaml"
    f.write_text(yaml.safe_dump(two_view_model()), encoding="utf-8")
    out = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_model_terms.py"), str(f)],
                         capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    lines = [l for l in out.stdout.splitlines() if l.startswith("contained")]
    assert any("widget sales" in l and "view_north" in l and "view_south" in l for l in lines)


# ---------- wiring: B4 plan() asks instead of guessing ----------
def _b4(question: str, planned_ir: IRv1):
    import asyncio
    from dataclasses import replace
    from phase_b.contracts.pack import ContextPack
    from phase_b.flow import b4_plan
    from phase_b.llm.fake_adapter import RecordedLLM
    from tests.test_step4a_b4_plan import _dummy_ctx, _dummy_tools, _script
    out = _plan([planned_ir]).model_dump(mode="json")
    ctx = replace(_dummy_ctx(), manifest=two_view_model(), user=USER,
                  allowed_views={"view_north", "view_south"})
    return asyncio.run(b4_plan.plan(question, ContextPack(), ctx, RecordedLLM(_script([], out)),
                                    _dummy_tools()))


def test_b4_plan_turns_ambiguous_single_view_plan_into_clarify():
    ir = _ir("view_north", "north_rows.widget_value", "north_rows").model_copy(update={"dimensions": []})
    r = _b4(Q_AMB, ir)
    assert r.status == "ok"
    sq = r.plan.sub_questions[0]
    assert sq.route == "clarify" and len(sq.clarify_options) == 2


def test_b4_plan_keeps_clear_question_plan():
    ir = _ir("view_south", "south_rows.south_widget_value", "south_rows").model_copy(update={"dimensions": []})
    r = _b4("What is the south widget sales this month", ir)
    assert r.status == "ok" and r.plan.sub_questions[0].route == "data"


def test_options_put_the_closest_phrases_first_before_the_cap():
    # 5 candidates over 2 views; the cap keeps max_planned_queries_per_card options: the exact holder first,
    # then the shorter containing phrases; the longest containing phrase is cut first
    doc = _doc(
        [_ds("north_rows", [("w_a", ["widget sales extra long name"], "usd_a"),
                            ("w_b", ["widget sales count"], "n_a"),
                            ("w_c", ["widget sales"], "usd_a")]),
         _ds("south_rows", [("s_a", ["south widget sales"], "usd_a"),
                            ("s_b", ["south widget sales size"], "m_a")])],
        [_view("view_north", "north_rows", ["w_a", "w_b", "w_c"]),
         _view("view_south", "south_rows", ["s_a", "s_b"])])
    ir = _ir("view_north", "north_rows.w_c", "north_rows").model_copy(update={"dimensions": []})
    sq = amb.apply(_plan([ir]), Q_AMB, _ctx(doc)).sub_questions[0]
    ms = [IRv1.model_validate(o.ir_patch).measures[0] for o in sq.clarify_options]
    assert ms[0] == "north_rows.w_c"
    assert "north_rows.w_a" not in ms and len(ms) == 4
