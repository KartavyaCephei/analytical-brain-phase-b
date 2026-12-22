"""Both ways to write numbers in a card text (v1.1 spec 7.5), side by side, for the owner to choose.

    uv run python scripts/compare_text_methods.py                             # says what a run does; calls no LLM
    uv run python scripts/compare_text_methods.py --run-llm [--out FILE.md]   # costs money

Each case is a question on one of the made-up companies (tests/fixtures/companies). Its result is computed here from
the rows of the company, so no database and no Cube is needed. For each case the real writer and the real check run once
per style. The report has both texts, the tokens, the cost and the failed checks. No LLM call is made after
LIMITS.compare_text_max_cost_usd is spent; the last call can go over it.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phase_b import config  # noqa: E402
from phase_b.config import LIMITS  # noqa: E402
from phase_b.contracts.ir import Compare, IRv1, Rank, TimeRange  # noqa: E402
from phase_b.contracts.response import AnswerCard  # noqa: E402
from phase_b.contracts.run import QueryRun, RowsMeta  # noqa: E402
from phase_b.flow import b12_narrate  # noqa: E402
from phase_b.flow.b10_shape import TIME_KEY, baseline_col, period_text  # noqa: E402
from phase_b.flow.naming import describe_columns, display_name, fixed_unit  # noqa: E402
from phase_b.flow.step_narrate import B12Narrate  # noqa: E402
from phase_b.flow.steps import ShapedRun  # noqa: E402
from phase_b.index import policy  # noqa: E402
from phase_b.llm.cost import CountingLLM  # noqa: E402
from tests.fixtures.companies import data_of, load_company  # noqa: E402

STYLES = ("free", "markers")
YEAR_2025 = (date(2025, 1, 1), date(2026, 1, 1))


@dataclass
class Case:
    name: str
    company: str
    question: str
    ctx: SimpleNamespace
    card: AnswerCard
    runs: list[QueryRun]
    shaped: dict[str, ShapedRun]


def _case(name: str, company: str, question: str, *, view: str, measure: str, rows: list[dict], dims=(),
          period: tuple[date, date] | None = None, before: tuple[date, date] | None = None, **ir) -> Case:
    loaded = load_company(company, None)
    info = policy.get_model(loaded.model)
    time = TimeRange(kind="absolute", start=period[0], end=period[1]) if period else None
    if before:
        ir["compare"] = Compare(kind="arbitrary_periods", period_a=time,
                                period_b=TimeRange(kind="absolute", start=before[0], end=before[1]))
    query = IRv1(view=view, measures=[measure], dimensions=list(dims), time=time, **ir)
    run = QueryRun(run_id=f"{name}_r0", sub_question_id=name, purpose="breakdown", ir=query, sql=None, params=None, statements=1,
                   rows_meta=RowsMeta(row_count=len(rows), truncated=False, grand_total=None), shape=None, status="ok")
    sr = ShapedRun(run=run, rows=rows, subtitle=period_text(period), measure_label=display_name(info, measure),
                   unit=fixed_unit(info, measure), dimension_label=display_name(info, dims[0]) if dims else None,
                   columns=describe_columns(info, run, list(rows[0]), [query]))
    card = AnswerCard(sub_question_id=name, question_span=question, route="data", status="ok", narrative=None,
                      narrative_notice=None, how_made=None, verdict_target_id=run.run_id)
    return Case(name, company, question, SimpleNamespace(manifest=loaded.model, user=loaded.users["all"]), card, [run],
                {run.run_id: sr})


def _sums(pairs) -> dict:
    """key -> sum of its values; a key without any value stays None, as in SQL."""
    out = {}
    for key, value in pairs:
        out[key] = out.get(key) if value is None else (out.get(key) or 0) + value
    return out


def _largest_first(sums: dict) -> list[tuple]:
    return sorted(sums.items(), key=lambda kv: (kv[1] is None, -(kv[1] or 0), str(kv[0])))


def cases() -> list[Case]:
    return [*_hospital(), *_shop(), *_subscription(), *_bank(), *_multi_country()]


def _hospital() -> list[Case]:
    data = data_of("hospital")
    ward = {ref: name for ref, name, _ in data.WARDS}
    visits = _sums((ward.get(v[1]), 1) for v in data.rows()["attendances"])
    dim, m = "wards.ward_name", "attendances.visit_count"
    return [_case("hospital_wards", "hospital", "How many visits did each ward have?", view=_view("hospital", m),
                  measure=m, dims=[dim], period=YEAR_2025, rows=[{dim: k, m: v} for k, v in _largest_first(visits)])]


def _shop() -> list[Case]:
    rows = data_of("shop").rows()
    category = {sku: code for sku, _, code in rows["products"]}
    placed = {o[0]: o[2] for o in rows["orders"]}
    lines = [(placed[l[1]], category[l[2]], l[4], l[5]) for l in rows["order_lines"]]
    dim, sales, rate = "products.category_code", "order_lines.sales_value", "order_lines.refund_rate"
    march, february = (date(2025, 3, 1), date(2025, 4, 1)), (date(2025, 2, 1), date(2025, 3, 1))

    def by_category(span, column=2):
        return _sums((l[1], l[column]) for l in lines if span[0] <= l[0] < span[1])

    now, then = by_category(march), by_category(february)
    months = _sums((l[0].replace(day=1), l[2]) for l in lines)
    year_sales, refunded = by_category(YEAR_2025), by_category(YEAR_2025, 3)
    return [
        _case("shop_compare", "shop", "How did gross sales per category change from February to March 2025?", view="sales",
              measure=sales, dims=[dim], period=march, before=february,
              rows=[{dim: k, sales: v, baseline_col(sales): then.get(k, Decimal(0))} for k, v in _largest_first(now)]),
        _case("shop_trend", "shop", "Show gross sales per month from February to May 2025", view="sales", measure=sales,
              period=(date(2025, 2, 1), date(2025, 6, 1)), time_grain="month",
              rows=[{TIME_KEY: k.isoformat(), sales: v} for k, v in sorted(months.items())]),
        _case("shop_explain", "shop", "Explain the refund rate of each category in 2025 in detail", view="sales",
              measure=rate, dims=[dim], period=YEAR_2025,
              rows=[{dim: k, rate: v} for k, v in _largest_first({k: refunded[k] / v for k, v in year_sales.items()})])]


def _subscription() -> list[Case]:
    fees = _sums((a[2], None if a[5] is None else Decimal(a[5])) for a in data_of("subscription").rows()["agreements"])
    dim, m = "agreements.plan_name", "agreements.fee_total"
    return [_case("subscription_plans", "subscription", "What do we earn per plan?", view="memberships", measure=m, dims=[dim],
                  rows=[{dim: k, m: v} for k, v in _largest_first(fees)])]


def _bank() -> list[Case]:
    data = data_of("bank")
    rows, branch = data.rows(), {code: label for code, label, _ in data.BRANCHES}
    balance = _sums((branch.get(p[2]), p[3]) for p in rows["daily_position"] if p[1] == data.LAST_DAY)
    lent = _sums((branch.get(l[1]), l[3]) for l in rows["loan_book"])
    dim, deposits, loans = "branch_office.branch_label", "daily_position.balance_total", "loan_book.principal_total"
    return [
        _case("bank_branches", "bank", "What is the deposit balance of each branch?", view="deposits", measure=deposits,
              dims=[dim], period=(data.FIRST_DAY, date(2025, 3, 21)), rows=[{dim: k, deposits: v} for k, v in _largest_first(balance)]),
        _case("bank_top_loans", "bank", "Which 2 branches lent the most?", view="lending", measure=loans, dims=[dim],
              rank=Rank(by=loans, n=2), rows=[{dim: k, loans: v} for k, v in _largest_first(lent)[:2]])]


def _multi_country() -> list[Case]:
    """One amount per currency: no total, share or rank over them."""
    value = _sums((e[5], e[6]) for e in data_of("multi_country").rows()["trade_entries"])
    dim, m = "trade_entries.currency_code", "trade_entries.trade_value"
    return [_case("multi_currency", "multi_country", "What did we trade in each currency?", view=_view("multi_country", m),
                  measure=m, dims=[dim], period=YEAR_2025, rows=[{dim: k, m: v} for k, v in _largest_first(value)])]


def _view(company: str, member: str) -> str:
    return policy.get_model(load_company(company, None).model).member_views[member][0]


# ================================================================ the paid run
class _Spent(Exception):
    """The cost limit is reached."""


class _CappedLLM:
    """Counts the whole run. No CountingLLM itself: then the writer would count on it, not each text for itself."""
    def __init__(self, llm) -> None:
        self._total = CountingLLM(llm)

    @property
    def cost_usd(self) -> float:
        return self._total.cost_usd

    async def run(self, **kw):
        if self.cost_usd >= LIMITS.compare_text_max_cost_usd:
            raise _Spent
        return await self._total.run(**kw)


class _FailedChecks(logging.Handler):
    """What b12 logs: codes only."""
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.seen: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.seen.append(record.getMessage())


async def _compare(llm: _CappedLLM) -> list[str]:
    out, totals = [], defaultdict(lambda: [0, 0, 0.0, 0])
    try:
        for case in cases():
            out.append(f"\n## {case.name}\n\nQuestion: {case.question}")
            for style in STYLES:
                failed = _FailedChecks()
                b12_narrate.log.addHandler(failed)
                try:
                    n = await B12Narrate(llm, number_style=style).narrate(case.ctx, case.card, case.runs, case.shaped, case.question)
                finally:
                    b12_narrate.log.removeHandler(failed)
                out.append(f"\n### {style}\n\n{n.text or f'(no text: {n.notice})'}\n\n"
                           f"- tokens in {n.tokens_in}, out {n.tokens_out}; LLM calls {n.llm_calls}; {n.cost_usd:.4f} USD\n"
                           f"- failed checks: {'; '.join(failed.seen) or 'none'}")
                totals[style] = [a + b for a, b in zip(totals[style], (n.tokens_in, n.tokens_out, n.cost_usd, len(failed.seen)))]
    except _Spent:
        out.append("\nThe run stopped at the cost limit.")
    out.append("\n## Sum\n\n| style | tokens in | tokens out | USD | failed checks |\n|---|---|---|---|---|")
    out += [f"| {style} | {t[0]} | {t[1]} | {t[2]:.4f} | {t[3]} |" for style, t in totals.items()]
    return out


def _real_llm():
    from phase_b.llm.sdk_test_adapter import ClaudeAgentSdkTestAdapter
    return ClaudeAgentSdkTestAdapter()


def main(argv: list[str] | None = None, make_llm=_real_llm) -> int:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--run-llm", action="store_true", help="call the LLM (costs money)")
    args.add_argument("--out", type=Path, default=ROOT / "logs" / "compare_text_methods.md")
    opts = args.parse_args(argv)
    print(f"{len(cases())} cases, {len(STYLES)} styles, 1 or 2 calls each, model {config.MODEL_B12_NARRATE}. "
          f"Cost limit: {LIMITS.compare_text_max_cost_usd} USD.")
    if not opts.run_llm:
        print("No LLM was called. Add --run-llm to make the paid run.")
        return 2
    llm = _CappedLLM(make_llm())
    lines = asyncio.run(_compare(llm))
    opts.out.parent.mkdir(parents=True, exist_ok=True)
    opts.out.write_text("\n".join(["# Texts of both number styles", *lines, ""]), encoding="utf-8")
    print(f"Spent {llm.cost_usd:.4f} USD. Report: {opts.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
