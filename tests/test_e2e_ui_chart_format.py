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


# ---- labels from the reply: VisualSpec.dimension_label and VisualData.column_labels (v1-lang, 05cbea0) ----
# Until v1-lang is merged the contract lacks them; then the same names come from stand-in subclasses.
if "dimension_label" in VisualSpec.model_fields and "column_labels" in VisualData.model_fields:
    _LabelledSpec, _LabelledData = VisualSpec, VisualData
else:
    class _LabelledSpec(VisualSpec):
        dimension_label: str | None = None

    class _LabelledData(VisualData):
        column_labels: dict[str, str] | None = None


def _labelled(dim_label="Region", col_labels=None):
    data = _LabelledData(columns=[DIM, MEAS], rows=[["north", 1.0]], column_labels=col_labels)
    return _LabelledSpec(kind="bar_h", run_ids=["r1"], title="Measure A (units)", subtitle="", measure=MEAS,
                         dimension=DIM, priority=1, data=data, dimension_label=dim_label)


def _axis_titles(chart):
    enc = chart.to_dict()["layer"][0]["encoding"] if "layer" in chart.to_dict() else chart.to_dict()["encoding"]
    return {k: v.get("axis", {}).get("title") for k, v in enc.items() if isinstance(v, dict) and "axis" in v}


def test_the_category_axis_shows_the_dimension_label_when_the_reply_has_one():
    chart = render.altair_chart(render.chart_plan(_labelled("Region"), LAKH))
    assert "Region" in _axis_titles(chart).values()


def test_without_a_dimension_label_the_category_axis_has_no_title_and_never_the_column_id():
    chart = render.altair_chart(render.chart_plan(_spec(ROWS), LAKH))
    assert DIM not in json.dumps(chart.to_dict())


def test_series_names_use_column_labels_when_present():
    data = _LabelledData(columns=[DIM, "view_a.m1", "view_a.m2"], rows=[["north", 1.0, 2.0]],
                         column_labels={"view_a.m1": "Measure One", "view_a.m2": "Measure Two"})
    spec = _LabelledSpec(kind="bar_grouped", run_ids=["r1"], title="T", subtitle="", measure="view_a.m1",
                         dimension=DIM, priority=1, data=data, dimension_label="Region")
    blob = json.dumps(render.altair_chart(render.chart_plan(spec, LAKH)).to_dict())
    assert "Measure One" in blob and "Measure Two" in blob and "view_a.m1" not in blob


def test_the_data_frame_headers_in_tables_use_column_labels_when_present():
    data = _LabelledData(columns=[DIM, MEAS], rows=[["north", 1.0]], column_labels={MEAS: "Measure A"})
    frame, _ = render.table_frame(data, LAKH)
    assert list(frame.columns)[1] == "Measure A"
