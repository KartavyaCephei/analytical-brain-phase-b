"""B14 answer envelope (spec 8.6, plan Step 4f). Implements flow.steps.AnswerStep.

What it does:
- puts the verdict id `<turn_id>:<sub_question_id>` on every card;
- fills HowMade of each card that ran a query: definitions, filters, dates, RLS, data_as_of, model version, SQL (for
  every user, owner 23 Dec 2026; placeholders only, never the parameters), and the plain-words DISCLOSURES (owner decisions, brief 4f):
    1 repeated grain rows (amendment 8), 2 a dropped filter value, 3 the remainder row, 4 the snapshot date,
    5 a dropped duplicate chart, 6 a view that mixes governed and ungoverned tables (amendment 10),
    7 a default time range / default filters;
- enforces `max_charts_per_turn` (the demoted charts go to the card's `overflow_tables`, spec 10 priority order);
- adds the turn summary only when 2 or more cards ran and the number check passes.

Kinds 2-5 and 7 are facts of the pipeline, not of the model: the steps that know them write
`QueryRun.derived_labels["note:<code>"] = <detail>`. The response contract has no field for these notes, so they
are shown in `HowMade.definitions` under the key `disclosure:<code>` (open question to the manager, see report).
Unknown and hidden values give the same text: the pipeline passes only the value, never the reason.
No rows are handled here (4d's card-visuals step builds visuals and tables)."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Mapping

import sqlglot
from sqlglot import exp

from phase_b.config import LIMITS
from phase_b.contracts.response import AnswerCard, HowMade, TurnMetrics, TurnResponse
from phase_b.contracts.run import QueryRun, TableSpec
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow import card_view, fmt, notes
from phase_b.flow.naming import display_name
from phase_b.flow.steps import Narration, NumberCheckStep, ShapedRun
from phase_b.flow import problems
from phase_b.index import policy

from phase_b.flow.disclosures import DISCLOSURE, HIDDEN_DEFAULT_FILTER, GRAIN_TEXT, MIXED_TEXT, NOTE, TEXTS as _TEXTS, shown as disclosures

__all__ = ["AnswerBuilder", "disclosures", "NOTE"]
log = logging.getLogger("phase_b.b14")


# thin indirections (tests patch them)
def _datasets_of(info, view: str) -> list[str]:
    return list(info.views[view].datasets)


def _governed(info, ds: str) -> bool:
    return info.governed(ds)


def _repeated_rows(info, ds: str) -> int | None:
    e = info._m.ds_ext.get(ds)
    return e.accepted_repeated_grain_rows if e is not None else None


def _visible_in_view(ctx: LoadedContext, view: str, member: str) -> bool:
    return view in policy.member_views(ctx.manifest, ctx.user).get(member, [])


def _notes_of(runs: list[QueryRun], ctx: LoadedContext) -> list[str]:
    info = policy.get_model(ctx.manifest)
    out: list[str] = []
    for r in runs:
        view = r.ir.view if r.ir is not None else None
        for k, v in r.derived_labels.items():
            if k.startswith(NOTE) and k[len(NOTE):] in _TEXTS:
                if k == f"{NOTE}default_filters" and view and not all(
                        _visible_in_view(ctx, view, m.strip()) for m in v.split(",")):
                    v_text = None            # a default filter on a member the user cannot see: fixed words only
                elif k == f"{NOTE}default_filters":
                    v_text = ", ".join(display_name(info, m.strip()) if info.field(m.strip()) else m.strip()
                                       for m in v.split(","))
                else:
                    v_text = v
                t = HIDDEN_DEFAULT_FILTER if v_text is None else _TEXTS[k[len(NOTE):]].format(v=v_text)
                if t not in out:
                    out.append(t)
    return out


def _filters_text(ctx: LoadedContext, irs: list) -> list[str]:
    """The filters of the card. A filter on a member the user cannot see (a tenant default filter) is not named."""
    info = policy.get_model(ctx.manifest)
    out: list[str] = []
    for i in irs:
        for f in [*i.filters, *(i.compare.filter_left + i.compare.filter_right if i.compare else ())]:
            if not _visible_in_view(ctx, i.view, f.member):
                t = HIDDEN_DEFAULT_FILTER
            else:
                name = display_name(info, f.member)
                t = f"{name} {f.op} {f.values}" if getattr(f, "values", None) is not None else f"{name} {f.op}"
            if t not in out:
                out.append(t)
        for h in i.having:
            t = f"{display_name(info, h.measure)} {h.op} {h.values}"
            if t not in out:
                out.append(t)
    return out


def _time_text(time) -> str:
    """A time range as text, without the id of its time member."""
    return str(time.model_copy(update={"time_dim": None}))


def _counts_rows(info, measure: str) -> bool:
    """HON-40: COUNT(*), COUNT(1), COUNT(column), COUNT(DISTINCT column)."""
    try:
        tree = sqlglot.parse_one(info.field(measure)["expression"]["sql"], read=info._m.dialect)
    except sqlglot.errors.SqlglotError:
        return False
    if not isinstance(tree, exp.Count):
        return False
    what = tree.this
    if isinstance(what, exp.Distinct):
        return len(what.expressions) == 1 and isinstance(what.expressions[0], exp.Column)
    return isinstance(what, (exp.Star, exp.Column)) or (isinstance(what, exp.Literal) and what.this == "1")


def _measure_notes(info, irs: list) -> list[str]:
    """HON-30, HON-40: the business rules of each used measure, and the meaning of one row for a count."""
    out: list[str] = []
    measures = [m for i in irs for m in [*i.measures, *([i.rank.by] if i.rank and "." in str(i.rank.by) else [])]]
    for mid in dict.fromkeys(measures):
        if not info.is_metric(mid):
            continue
        ext = info.metric_ext(mid)
        out += [f"{card_view.RULE_PREFIX}{display_name(info, mid)}: {rule}" for rule in (ext.rules if ext else [])]
        dataset = info._m.ds_ext.get(info.dataset_of(mid))
        if dataset is not None and dataset.row_meaning and _counts_rows(info, mid):
            out.append(f"Meaning of one row for {display_name(info, mid)}: {dataset.row_meaning}")
    return out


def _how_made(ctx: LoadedContext, card: AnswerCard, runs: list[QueryRun], now: datetime,
              shaped: Mapping[str, ShapedRun] | None = None) -> HowMade | None:
    own = [r for r in runs if r.ir is not None]
    if not own:
        return None
    # every IR of the card: each run's own, plus the further sides of a combine card (carried on the cross run)
    irs = [r.ir for r in own] + [i for r in own for i in notes.side_irs(r.derived_labels)]
    info = policy.get_model(ctx.manifest)
    views = list(dict.fromkeys(i.view for i in irs))
    datasets = [ds for v in views if v in info.views for ds in _datasets_of(info, v)]
    defs: dict[str, str] = {}
    for i in irs:
        for mid in [*i.measures, *([i.rank.by] if i.rank and "." in i.rank.by else [])]:   # a measure that only ranks
            f = info.field(mid) or {}
            defs.setdefault(mid, f.get("description") or display_name(info, mid))
    loc = info.tenant.locale
    texts = _notes_of(runs, ctx)
    if any(r.status in ("ok", "partial") for r in own):
        for i in irs:
            if i.share is not None and i.share.remainder_row:
                additive = info.metric_ext(i.share.measure).additivity == "additive"
                text = _TEXTS["remainder" if additive else "remainder_not_added"]
                if text not in texts:
                    texts.append(text)
    for text in _measure_notes(info, irs):
        if text not in texts:
            texts.append(text)
    for ds in dict.fromkeys(datasets):
        n = _repeated_rows(info, ds)
        if n:
            texts.append(GRAIN_TEXT.format(n=fmt.number(n, loc)))
    if card.status == "policy_denied":
        gov = {_governed(info, ds) for ds in datasets}
        if len(gov) == 2:
            texts.append(MIXED_TEXT)
    for k, t in enumerate(texts):
        defs[f"{DISCLOSURE}{k + 1}"] = fmt.localize_dates(t, loc)
    first = irs[0]
    as_of = {r.ir.view: r.data_as_of for r in own}
    as_of.update({i.view: None for i in irs if i.view not in as_of})          # a side with no own timestamp
    stale_after = timedelta(hours=info.tenant.stale_after_hours)
    stale = any(d is not None and now - d > stale_after for d in (r.data_as_of for r in own if r.stale_from is None))
    stale = stale or any(now > r.stale_from for r in own if r.stale_from is not None)      # HON-55: table limits
    dated = [r.data_as_of for r in own if r.stale_from is not None]
    if dated:       # a further side of a joined run has the date of the card
        as_of = {view: d or min(dated) for view, d in as_of.items()}
    ranges = [fmt.localize_dates(shaped[r.run_id].subtitle, loc) if shaped and r.run_id in shaped
              else _time_text(r.ir.time) for r in own if r.ir.time is not None]
    ranges += [_time_text(i.time) for i in irs[len(own):] if i.time is not None]
    return HowMade(
        definitions=defs,
        filters_applied=_filters_text(ctx, irs),
        date_ranges=ranges,
        compare_mode=first.compare.compare_mode if first.compare else None,
        null_handling=[f"Rows with no value are shown as '{info.tenant.locale.null_display_label}'."],
        share_scope=first.share.share_scope if first.share else None,
        rank_mode=first.rank.rank_mode if first.rank else None,
        grain_rollup=None, missing_key_policy=None,
        rls_applied=any(_governed(info, ds) for ds in datasets),
        data_as_of=as_of, freshness_gap=None, stale=stale, model_version=ctx.model_version, engine="cube",
        sql=[r.sql for r in own if r.sql])


def _cap_charts(cards: list[AnswerCard], cap: int) -> list[AnswerCard]:
    """Keep the `cap` best charts of the turn (lowest `priority` first, then card order, then chart order); the
    others become tables in their card's `overflow_tables`."""
    ranked = sorted(((c.priority, ci, ki) for ci, card in enumerate(cards) for ki, c in enumerate(card.charts)))
    drop = {(ci, ki) for _, ci, ki in ranked[cap:]}
    out = []
    for ci, card in enumerate(cards):
        if not any((ci, ki) in drop for ki in range(len(card.charts))):
            out.append(card)
            continue
        kept = [c for ki, c in enumerate(card.charts) if (ci, ki) not in drop]
        over = []
        for ki, c in enumerate(card.charts):
            if (ci, ki) not in drop:
                continue
            for n, rid in enumerate(c.run_ids or [""]):
                # The chart's values move with it. They are one frame, so only the first table holds them
                # (no copy per run id); its columns are the data's columns, so header and rows line up.
                d = c.data if n == 0 else None
                over.append(TableSpec(
                    run_id=rid, title=c.title,
                    columns=list(d.columns) if d is not None else [x for x in (c.dimension, *c.series, c.measure) if x],
                    truncated=d.truncated if d is not None else False, grand_total=None, data=d))
        out.append(card.model_copy(update={"charts": kept, "overflow_tables": [*card.overflow_tables, *over]}))
    return out


class AnswerBuilder:
    def __init__(self, *, summarize: Callable[..., Awaitable[tuple[str | None, Narration]]] | None = None,
                 number_check: NumberCheckStep | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 max_charts: int | None = None):
        self._summarize, self._check, self._now = summarize, number_check, now
        self._max = max_charts if max_charts is not None else LIMITS.max_charts_per_turn

    async def build(self, *, ctx: LoadedContext, turn_id: str, trace_id: str, cards: list[AnswerCard],
                    runs_by_card: dict[str, list[QueryRun]], overflow_clauses: list[str],
                    metrics: TurnMetrics, shaped: Mapping[str, ShapedRun] | None = None) -> TurnResponse:
        now = self._now()
        out = []
        for c in cards:
            runs = runs_by_card.get(c.sub_question_id, [])
            how = _how_made(ctx, c, runs, now, shaped) if ctx is not None else None
            update = {"verdict_target_id": f"{turn_id}:{c.sub_question_id}",
                      "how_made": how if how is not None else c.how_made}
            days = [r.data_as_of.date() for r in runs if r.stale_from is not None]
            if how is not None and how.stale and days and c.route == "data" and c.status in ("ok", "partial", "empty"):
                update["data_problems"] = problems.with_late_warning(ctx.manifest, c.data_problems, min(days))
            out.append(c.model_copy(update=update))
        out = _cap_charts(out, self._max)
        summary = None
        ran = [c for c in out if any(r.status in ("ok", "empty") for r in runs_by_card.get(c.sub_question_id, []))]
        if self._summarize is not None and len(ran) >= 2 and ctx is not None:
            try:
                text, usage = await self._summarize(ctx, out, runs_by_card, shaped or {})
            except Exception as e:      # noqa: BLE001 - the cards stay; the summary is lost
                log.warning("b14 turn summary failed: %s", type(e).__name__)
                text, usage = None, Narration(text=None)
            metrics = metrics.model_copy(update={          # the summary call is counted even if its text is withheld
                "llm_calls": metrics.llm_calls + usage.llm_calls, "tokens_in": metrics.tokens_in + usage.tokens_in,
                "tokens_out": metrics.tokens_out + usage.tokens_out, "cost_usd": metrics.cost_usd + usage.cost_usd})
            all_runs = [r for rs in runs_by_card.values() for r in rs]
            try:
                good = bool(text) and (self._check is None or await asyncio.to_thread(self._check.check, ctx, text, all_runs,
                                                                                      shaped or {}))
            except Exception as e:      # noqa: BLE001 - as above
                log.warning("b14 turn summary check failed: %s", type(e).__name__)
                good = False
            if good:
                summary = text
            elif text:
                log.warning("b14 turn summary dropped: failed the number check")
        # the fields of the screen, after the writer and the check: their input does not change
        out = [card_view.fill(ctx, c, runs_by_card.get(c.sub_question_id, []), shaped or {}) for c in out]
        return TurnResponse(turn_id=turn_id, trace_id=trace_id, turn_summary=summary, answers=out,
                            overflow_clauses=overflow_clauses, metrics=metrics,
                            locale=policy.get_model(ctx.manifest).tenant.locale if ctx is not None else None)
