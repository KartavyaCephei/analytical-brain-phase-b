"""The fixed made-up cases of the engine check (spec 4b.5, ECK-2) on F-beta: a stored plan, a date, and the rows that
hand-written SQL gives on the fixture database. view_b has the default filter "channel_b is not null". Synthetic only."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from phase_b.contracts.ir import Compare, Filter, IRv1, TimeRange
from phase_b.contracts.plan import CrossFactCombine, PlannedSubQuestion
from tests.step3b_common import ref

AS_OF = date(2025, 3, 31)
MD, MG, MH, CH = "flows_b.measure_d", "ledger_b.measure_g", "snap_b.measure_h", "flows_b.channel_b"
Q2 = TimeRange(kind="absolute", start=date(2024, 4, 1), end=date(2024, 7, 1))
FROM = "FROM wh_b.flows_b WHERE channel_b IS NOT NULL AND "
IN_Q2 = "date_b >= '2024-04-01' AND date_b < '2024-07-01'"
IN_Q1 = "date_b >= '2024-01-01' AND date_b < '2024-04-01'"


def _ir(view="view_b", measure=MD, **kw) -> IRv1:
    return IRv1(**{"view": view, "measures": [measure], "time": Q2, **kw})


def _plan(*irs, **kw) -> dict:
    return PlannedSubQuestion(sub_question_id="sq_1", question_span="engine check", route="data",
                              query_plans=list(irs), purposes=["headline_kpi"] * len(irs),
                              **kw).model_dump(mode="json")


def _rows(dsn, sql) -> list[list]:
    return [[float(x) if isinstance(x, Decimal) else x for x in r] for r in ref(dsn, sql)]


def specs() -> dict[str, tuple[dict, str]]:
    """name -> (stored plan, reference SQL whose rows are the expected rows)."""
    by_channel = _ir(dimensions=[CH])
    chan_1 = _ir(filters=[Filter(member=CH, op="eq", values=["chan_1"])])
    return {
        "total_of_a_closed_period": (_plan(_ir()), f"SELECT SUM(amount_b) {FROM}{IN_Q2}"),
        "total_with_a_filter": (_plan(chan_1), f"SELECT SUM(amount_b) {FROM}{IN_Q2} AND channel_b = 'chan_1'"),
        "breakdown": (_plan(by_channel), f"SELECT channel_b, SUM(amount_b) {FROM}{IN_Q2} GROUP BY 1 ORDER BY 1"),
        "ratio": (_plan(_ir(measure="flows_b.ratio_b")),
                  f"SELECT SUM(amount_b) / NULLIF(SUM(units_b), 0) {FROM}{IN_Q2}"),
        "stock_at_the_last_day": (
            _plan(_ir("view_d", MH, time=TimeRange(kind="absolute", start=date(2024, 1, 1), end=date(2025, 1, 1)))),
            "SELECT SUM(balance_b) FROM wh_b.snap_b WHERE snap_date = (SELECT MAX(snap_date) FROM wh_b.snap_b "
            "WHERE snap_date < '2025-01-01')"),
        "comparison_with_the_period_before": (
            _plan(_ir(compare=Compare(kind="previous_period", ops=["diff"]))),
            f"SELECT c, p, c - p FROM (SELECT (SELECT SUM(amount_b) {FROM}{IN_Q2}) c, "
            f"(SELECT SUM(amount_b) {FROM}{IN_Q1}) p) x"),
        "numbers_of_two_areas": (
            _plan(_ir(), _ir("view_c", MG), combine=CrossFactCombine(side_indices=[0, 1])),
            f"SELECT (SELECT SUM(amount_b) {FROM}{IN_Q2}), (SELECT SUM(value_c) FROM wh_b.ledger_b "
            "WHERE date_c >= '2024-04-01' AND date_c < '2024-07-01')"),
    }


def cases(dsn: str) -> list:
    from phase_b.offline.engine_check import EngineCase
    return [EngineCase(name=name, plan=plan, as_of=AS_OF, expected_rows=_rows(dsn, sql))
            for name, (plan, sql) in specs().items()]
