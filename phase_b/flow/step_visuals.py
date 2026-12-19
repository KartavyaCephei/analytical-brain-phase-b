"""Step 4d, CardVisualsStep adapter (spec 10). Thin, sync, code only: no LLM, no warehouse, no I/O.
It hands the card's shaped runs (in run order) to visuals.build_card_visuals and returns a copy of
the card with kpi_cards, charts, tables and overflow_tables filled. Rows are never logged."""
from __future__ import annotations

from typing import Mapping

from phase_b.contracts.response import AnswerCard
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b7_validate import Dispatch
from phase_b.flow.steps import ShapedRun
from phase_b.flow.visuals import build_card_visuals


def _dispatch_of(runs: list[ShapedRun]) -> Dispatch | None:
    """The card does not carry the cross-view dispatch. turn.py builds ONE combined run for a cross-view
    card; cases 1 and 3 give a one-row scalar with engine derived_metrics, case 2 gives rows and no
    merge is possible with one run. So a lone scalar run with derived_metrics is treated as case 1
    (value card plus one card per derived op); anything else gets no dispatch."""
    if len(runs) == 1 and runs[0].run.shape == "scalar" and runs[0].run.derived_metrics:
        return Dispatch(case=1)
    return None


class DefaultCardVisualsStep:
    """Implements CardVisualsStep."""

    def build(self, ctx: LoadedContext, card: AnswerCard, shaped: Mapping[str, ShapedRun]) -> AnswerCard:
        runs = list(shaped.values())
        vis = build_card_visuals(runs, dispatch=_dispatch_of(runs))
        return card.model_copy(update={"kpi_cards": vis.kpi_cards, "charts": vis.charts,
                                       "tables": vis.tables, "overflow_tables": vis.overflow_tables})
