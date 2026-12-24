"""UI-1 with PRV-4 and PRV-16: the ready texts of the visuals of a block (standard view or pinned view) never show a
value that is hidden (a small group of people) or the name behind a masked value. Warehouse and models of
tests/test_ui_home.py (model alpha, invented people); hand-written counts: code_20 has 12 people in the last 30 days,
code_22 has 2 (under the smallest group of 5)."""
from __future__ import annotations

import json
import re

import pytest

from tests import ui_common as ui
from tests.test_ui_home import (PEOPLE, REGION, A, cube, keys, people, publish, ranked_by_masked, site)  # noqa: F401
from tests.test_ui_views import Views, plan

COPY = "events_a.market_copy"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


def rows_by_region(data) -> dict[str, tuple]:
    """region -> (raw people, their ready text)."""
    at, value = data.columns.index(REGION), data.columns.index(PEOPLE)
    assert data.text is not None, "no ready text"
    return {row[at]: (row[value], text[value]) for row, text in zip(data.rows, data.text)}


def test_a_hidden_count_stays_hidden_in_the_texts_of_a_block(site):       # noqa: F811
    block = site(people(True), "block_people").run("std:view_a:ranking", 30)
    for data in (block.chart.data, block.table.data):
        found = rows_by_region(data)
        assert found["code_20"] == (12, "12")                                              # control: a shown value
        assert found["code_22"] == (None, "(no value)"), found["code_22"]


def mask(masked: bool):
    """A copy of the region code as a dimension of the area (masked: a personal column); the page keeps the region."""
    def mutate(doc):
        ranked_by_masked(masked)(doc)
        doc_views = doc["nonportable_extensions"][0]["data"]["views"]
        doc_views[0]["ext"]["page"]["ranking_dimension"] = REGION
    return mutate


@pytest.mark.parametrize("masked", [False, True])          # False is the control
def test_a_masked_value_stays_masked_in_the_texts_of_a_pinned_view(cube, keys, masked):      # noqa: F811
    world = publish(cube, mask(masked))
    v = Views(world, cube, keys, plan(world, dimensions=[COPY], measures=[A]))
    assert v.turn.answers[0].status == "ok", v.turn.answers[0]
    block = v.run(v.pin("charts"))
    data = block.chart.data
    assert data.text is not None, "no ready text"
    shown = json.dumps([data.text, block.chart.axis_ticks and list(block.chart.axis_ticks), data.series_total_text])
    assert bool(re.search(r"code_\d", shown)) is not masked, shown
    assert [row[data.columns.index(COPY)] for row in data.rows] == [row[data.columns.index(COPY)] for row in data.text]
