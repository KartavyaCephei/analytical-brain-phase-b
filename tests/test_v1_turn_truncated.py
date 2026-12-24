"""B2 wiring in turn._single: an engine result cut at the row limit reaches B10 as truncated (owner, 21 Dec 2026)."""
import asyncio
from types import SimpleNamespace as NS

from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.engine.base import EngineResult
from phase_b.flow import disclosures, turn


class _Shape:
    async def shape(self, ctx, gctx, run, rows, columns, resolved):
        return NS(run=run, rows=rows, aux_runs=[])          # as ShapedRun without extra statements


def _turn(res):
    class _Engine:
        async def run(self, ir, user, gctx, today=None):
            return res
    return NS(deps=NS(engine=_Engine(), shape=_Shape()), ctx=NS(user=None), gctx=None)


def _sq():
    return PlannedSubQuestion.model_construct(sub_question_id="sq1", purposes=["headline_kpi"])


def _run(truncated):
    res = EngineResult([{"a": 1}, {"a": 2}, {"a": 3}], ["a"], "ok", None, "SELECT 1", truncated=truncated)
    run, _ = asyncio.run(turn._single(_turn(res), _sq(), 0, None, NS(today=None), []))
    return run


def test_cut_result_reaches_b10_as_truncated():
    meta = _run(True).rows_meta
    assert meta is not None and meta.truncated is True and meta.row_count == 3


def test_full_result_is_not_truncated():
    meta = _run(False).rows_meta
    assert meta is None or meta.truncated is False


def test_rows_truncated_sentence():
    assert disclosures.TEXTS["rows_truncated"].format(v="3") == "Only the first 3 rows are shown; the data has more"
