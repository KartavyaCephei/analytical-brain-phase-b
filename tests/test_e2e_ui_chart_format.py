"""v1 e2e lane, item 2: chart axis and tooltip numbers use the tenant's LocaleConfig (Babel + compact_scales,
lakh / crore style). Pure display logic of ui_b/render.py; no database. Synthetic names only.

Labels: the reply carries no display label for the chart dimension or for a data column (VisualSpec has only
`title` = measure label + unit, and `dimension` = a member id). The UI must not invent one, so there is no label
test here; see the lane report ("missing field")."""
from __future__ import annotations

import json

from phase_b.contracts.run import VisualData, VisualSpec
from phase_b.contracts.s1_ext import LocaleConfig
from ui_b import render

LAKH = LocaleConfig(babel_locale="en_IN", decimal_places=0,
                    compact_scales=[(1e3, "K"), (1e5, "L"), (1e7, "Cr")])
DIM, MEAS = "view_a.region_code", "view_a.measure_a"


def _spec(rows, kind="bar_h"):
    return VisualSpec(kind=kind, run_ids=["r1"], title="Measure A (units)", subtitle="", measure=MEAS,
                      dimension=DIM, priority=1, data=VisualData(columns=[DIM, MEAS], rows=rows))


ROWS = [["north", 12345678.0], ["south", 2500000.0], ["east", 150000.0]]


def test_axis_ticks_use_the_tenant_scales_not_million():
    plan = render.chart_plan(_spec(ROWS), LAKH)
    texts = [t for _, t in plan.axis_ticks]
    assert texts and any("Cr" in t for t in texts)
    assert not any(t.endswith(" M") or t.endswith(" B") for t in texts)


def test_axis_ticks_are_ascending_values_with_a_zero_start():
    ticks = render.chart_plan(_spec(ROWS), LAKH).axis_ticks
    values = [v for v, _ in ticks]
    assert values == sorted(values) and values[0] == 0 and values[-1] >= 12345678.0


def test_tooltip_numbers_use_the_lakh_grouping():
    plan = render.chart_plan(_spec(ROWS), LAKH)
    assert plan.tooltip[MEAS] == ["1,23,45,678", "25,00,000", "1,50,000"]


def test_tooltip_keeps_text_values_and_null_label():
    plan = render.chart_plan(_spec([["north", None], ["south", 5.0]]), LAKH)
    assert plan.tooltip[MEAS] == [LAKH.null_display_label, "5"]


def test_without_a_locale_there_are_no_ticks_and_plain_tooltips():
    plan = render.chart_plan(_spec(ROWS), None)
    assert plan.axis_ticks is None
    assert plan.tooltip[MEAS] == ["12345678.0", "2500000.0", "150000.0"]


def test_the_chart_json_has_the_tick_labels_and_the_tooltip_text():
    plan = render.chart_plan(_spec(ROWS), LAKH)
    chart = render.altair_chart(plan)
    blob = json.dumps(chart.to_dict())
    assert "Cr" in blob and "1,23,45,678" in blob
    assert MEAS not in json.dumps(chart.to_dict().get("encoding", {}).get("y", {}).get("axis", {}).get("title", ""))


def test_chart_without_data_has_no_plan():
    spec = _spec(ROWS).model_copy(update={"data": None})
    assert render.chart_plan(spec, LAKH) is None
