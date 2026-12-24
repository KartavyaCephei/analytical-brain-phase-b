"""LEV-29, decision of the lead: a list of several measures shows one total card for EACH measure. The rules of today
say when a total is allowed. The value is the total of the engine, never a row. Pure code; synthetic names."""
from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest

from phase_b.config import LIMITS
from phase_b.contracts.ir import Having
from phase_b.contracts.response import AnswerCard
from phase_b.flow import step_visuals
from phase_b.flow.naming import ColumnInfo
from phase_b.flow.visuals import is_total_card
from tests.fixtures import world4d_visuals as w

SHAPES = ["category_breakdown", "ranking", "share_of_total"]


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


@pytest.fixture(autouse=True)
def all_visible(monkeypatch):
    monkeypatch.setattr(step_visuals, "visible_members", lambda ctx, members: set(members))


def _list(name, kind, k, *, n=3, totals=None, truncated=False, compare=None, **ir_changes):
    """A shaped list of `kind` with `k` measures; the total of measure j is 1000 + j (no row holds it)."""
    measures = w.W[name].measures[:k]
    sr = w.shaped(name, "r0", kind, n=n, truncated=truncated, compare=compare)
    dim = w.W[name].dims[0]
    rows = [{dim: f"v{i}", **{m: float(10 * j + i) for j, m in enumerate(measures)}} for i in range(n)]
    ir = sr.run.ir.model_copy(update={"measures": list(measures), **ir_changes})
    total = {m: 1000 + j for j, m in enumerate(measures)} if totals is None else totals
    meta = sr.run.rows_meta.model_copy(update={"grand_total": total})
    columns = [ColumnInfo(m, m, f"Label of {m}", w.W[name].unit, "measure", None, None) for m in measures]
    return dataclasses.replace(sr, run=sr.run.model_copy(update={"ir": ir, "rows_meta": meta}), rows=rows, columns=columns,
                               measure_labels={m: f"Label of {m}" for m in measures})


def _card(sr) -> AnswerCard:
    card = AnswerCard(sub_question_id="sq_4d", question_span="span", route="data", status="ok", narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id="r0")
    ctx = SimpleNamespace(manifest="m", user=SimpleNamespace(user_id="u"))
    return step_visuals.DefaultCardVisualsStep().build(ctx, card, {sr.run.run_id: sr})


def _totals(card) -> dict:
    return {k.measure: k.data.rows for k in card.kpi_cards if is_total_card(k)}


def _case3(sr):
    """The cut list of case 3, with the values of the real step."""
    vis = w.build([sr], dispatch=SimpleNamespace(case=3))
    values = step_visuals._Values(SimpleNamespace(manifest="m", user=None), {sr.run.run_id: sr}, 500)
    return [(k, values.kpi(k)) for k in vis.kpi_cards if is_total_card(k)]


@pytest.mark.parametrize("kind", SHAPES)
def test_each_measure_has_its_own_total_card(name, kind):
    measures = w.W[name].measures[:3]
    card = _card(_list(name, kind, 3))
    assert _totals(card) == {m: [[1000 + j]] for j, m in enumerate(measures)}
    for k in [k for k in card.kpi_cards if is_total_card(k)]:
        assert k.title.startswith(f"Label of {k.measure}") and w.W[name].unit in k.title, k.title
        assert k.data.columns == [k.measure]


@pytest.mark.parametrize("missing", [0, 1], ids=["first", "second"])
@pytest.mark.parametrize("how", ["absent", "none"])
def test_a_measure_without_a_total_gets_no_card_and_the_others_do(name, missing, how):
    measures = w.W[name].measures[:3]
    totals = {m: 1000 + j for j, m in enumerate(measures)}
    if how == "absent":
        del totals[measures[missing]]
    else:
        totals[measures[missing]] = None
    expected = {m: [[v]] for m, v in totals.items() if v is not None}
    assert _totals(_card(_list(name, "category_breakdown", 3, totals=totals))) == expected


@pytest.mark.parametrize("change", ["one_row", "having", "comparison"])
def test_no_total_card_where_today_has_none(name, change):
    kw = {"one_row": {"n": 1}, "comparison": {"compare": w.cmp_prev()},
          "having": {"having": [Having(measure=w.W[name].measures[0], op="gt", values=[0])]}}[change]
    assert _totals(_card(_list(name, "category_breakdown", 2, **kw))) == {}


def test_a_cut_list_of_case3_has_a_card_for_each_measure_with_a_total(name):
    a, b, c = w.W[name].measures[:3]
    got = _case3(_list(name, "ranking", 3, truncated=True, totals={b: 7, c: None}))
    assert [(k.measure, data.rows) for k, data in got] == [(b, [[7]])]
    got = _case3(_list(name, "ranking", 2, truncated=True))
    assert [(k.measure, data.rows) for k, data in got] == [(a, [[1000]]), (b, [[1001]])]


def test_total_cards_over_the_limit_go_to_the_overflow_table(name):
    k = LIMITS.max_kpi_cards_per_card + 2
    measures = w.W[name].measures[:k]
    card = _card(_list(name, "category_breakdown", k))
    assert list(_totals(card)) == measures[:LIMITS.max_kpi_cards_per_card]
    (table,) = [t for t in [*card.tables, *card.overflow_tables] if t.run_id == "r0"]
    assert table.grand_total == {m: 1000 + j for j, m in enumerate(measures)}


def test_a_measure_the_user_may_not_see_has_no_value_on_its_total_card(name, monkeypatch):
    a, b = w.W[name].measures[:2]
    monkeypatch.setattr(step_visuals, "visible_members", lambda ctx, members: set(members) - {b})
    assert _totals(_card(_list(name, "category_breakdown", 2))) == {a: [[1000]], b: []}
