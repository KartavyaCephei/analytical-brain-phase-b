"""B10 shape (spec 7.2, 8.3-8.5, 10, 12): run shape, derived metrics, share, gap fill, partial
periods, grand totals, empty-result handling and cross-view derived metrics.

B10 computes nothing itself: single-run calculations go through `calc` (default: the module
phase_b.engine.calc; a test may inject a spy with the same four functions). Cross-view
card values come from the existing CrossViewResult, without another query or calculation. Every
statement goes through the injected engine source, which counts and refuses at the turn cap
(GatewayRefusal "statement_cap_exceeded"). B10 opens no connection and keeps no counter.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import CrossFactCombine
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.engine import calc as real_calc
from phase_b.engine.crossview import CrossViewResult, _op_kwargs
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b6_resolve import ResolvedIR, local_today
from phase_b.flow.b7_validate import Dispatch
from phase_b.gateway.turn_counter import CAP_CODE
from phase_b.gateway.guard import GatewayRefusal
from phase_b.index import policy

TIME_KEY = "bucket"                 # row key of the time bucket (engine output; calc.py names no key)
SHARE_DENOMINATOR_MISSING = "share_denominator_missing"     # owner: name (provisional)
CROSSVIEW_RESULT_MISSING = "crossview_result_missing"       # owner: name (provisional)


def derived_key(op: str, measure: str) -> str:
    """Key in QueryRun.derived_metrics (neither calc.py nor crossview.py names a run-level key)."""
    return f"{op}:{measure}"


def split_derived_key(key: str) -> tuple[str, str]:
    """Inverse of derived_key: (op, measure)."""
    op, _, measure = key.partition(":")
    return op, measure


def baseline_col(measure: str) -> str:
    """Row column of the compare baseline (engine output; calc.py names no column)."""
    return f"{measure}__baseline"


@dataclass(frozen=True)
class ShapedRun:
    """One run after B10: shaped rows plus the facts the visuals and B12 need."""
    run: QueryRun
    rows: list[dict]
    subtitle: str
    measure_label: str
    unit: str | None
    dimension_label: str | None
    display_formats: dict[str, str] = field(default_factory=dict)
    asked_for: bool = False
    suggestions: list[str] = field(default_factory=list)
    message: str | None = None
    narrate: bool = True
    notices: list[str] = field(default_factory=list)
    aux_runs: list[QueryRun] = field(default_factory=list)


@dataclass(frozen=True)
class CardResult:
    """Cross-view derived metrics of one card (spec 7A.3)."""
    derived_metrics: dict[str, float | None] = field(default_factory=dict)
    derived_labels: dict[str, str] = field(default_factory=dict)
    status: str = "ok"                       # ok | empty | not_covered | error | policy_denied
    error_code: str | None = None
    notices: list[str] = field(default_factory=list)
    aux_runs: list[QueryRun] = field(default_factory=list)


def _name_of(member_id: str) -> str:
    return member_id.split(".", 1)[-1]


def _end_inclusive(end: date) -> date:
    return end - timedelta(days=1)


def _range_text(start: date, end: date) -> str:
    return f"{start.isoformat()} to {_end_inclusive(end).isoformat()}"


class _Cap(Exception):
    """The source refused a statement at the turn cap."""


class _NoDenominator(Exception):
    """A share run has no usable denominator (total missing or NULL), no cap was hit."""


class Shaper:
    def __init__(self, ctx: LoadedContext, source, calc: Any = real_calc, *, index=None,
                 limits=LIMITS):
        self.ctx, self.source, self.calc = ctx, source, calc
        self.index, self.limits = index, limits
        self.info = policy.get_model(ctx.manifest)

    # ------------------------------------------------------------ statements
    def _statement(self, fn, *args, **kw):
        """Run one source statement. Raises _Cap when the gateway refuses at the cap."""
        try:
            return fn(*args, **kw)
        except GatewayRefusal as e:
            if e.code != CAP_CODE:
                raise
            raise _Cap from e

    def _aux(self, run: QueryRun, purpose: str, tag: str) -> QueryRun:
        return QueryRun(run_id=f"{run.run_id}_{tag}", sub_question_id=run.sub_question_id,
                        purpose=purpose, ir=run.ir, sql=None, params=None, statements=1,
                        rows_meta=None, shape=None, status="ok", data_as_of=run.data_as_of)

    # ------------------------------------------------------------ shape
    def shape(self, run: QueryRun, resolved: ResolvedIR, *, asked_for: bool = False) -> ShapedRun:
        ir = run.ir
        if run.status != "ok":
            return self._passthrough(run, resolved, asked_for)
        rows = self.source.rows(run)
        base = self._labels(ir)
        subtitle = self._subtitle(run, resolved)
        common = dict(subtitle=subtitle, asked_for=asked_for, **base)
        if not rows:
            return self._empty(run, ir, common)
        kind = self._shape_kind(ir)
        run = run.model_copy(update={"shape": kind})
        if run.rows_meta is None:
            run = run.model_copy(update={"rows_meta": RowsMeta(
                row_count=len(rows), truncated=False, grand_total=None)})
        notices: list[str] = []
        aux: list[QueryRun] = []
        meta = run.rows_meta
        try:
            meta, rows = self._totals_and_share(run, ir, rows, aux)
        except (_Cap, _NoDenominator) as e:
            code = CAP_CODE if isinstance(e, _Cap) else SHARE_DENOMINATOR_MISSING
            if isinstance(e, _Cap):
                notices.append(CAP_CODE)
            if ir.share is not None:         # a share is never shown without calc.share_top_n
                err = run.model_copy(update={"status": "error", "error_code": code})
                return ShapedRun(run=err, rows=rows, notices=notices, aux_runs=aux, **common)
        derived, labels = self._derived(ir, rows, kind)
        rows, meta = self._time_fixes(run, resolved, ir, rows, meta)
        run = run.model_copy(update={"rows_meta": meta, "derived_metrics": derived,
                                     "derived_labels": labels})
        return ShapedRun(run=run, rows=rows, notices=notices, aux_runs=aux, **common)

    def _passthrough(self, run: QueryRun, resolved: ResolvedIR, asked_for: bool) -> ShapedRun:
        """A run that is not ok (policy_denied, error, schema_drift, not_covered, empty) is
        returned unchanged: no statement, no lookup, no suggestion, no narration."""
        if run.ir is None:
            return ShapedRun(run=run, rows=[], subtitle="", measure_label="", unit=None,
                             dimension_label=None, asked_for=asked_for, narrate=False)
        return ShapedRun(run=run, rows=[], subtitle=self._subtitle(run, resolved),
                         asked_for=asked_for, narrate=False, **self._labels(run.ir))

    @staticmethod
    def _shape_kind(ir: IRv1) -> str:
        if ir.share is not None:
            return "share_of_total"
        if ir.rank is not None:
            return "ranking"
        if ir.time_grain is not None:
            return "time_series"
        if len(ir.dimensions) >= 2:
            return "multi_dim_matrix"
        return "category_breakdown" if ir.dimensions else "scalar"

    # ------------------------------------------------------------ totals and share
    def _totals_and_share(self, run, ir, rows, aux):
        """Fetch the grand total when needed (one counted statement) and apply share.
        Raises _Cap (statement refused at the cap) or _NoDenominator (share measure total
        missing or NULL, no cap hit)."""
        meta = run.rows_meta
        share = ir.share
        if share is None:
            if meta.grand_total is None and meta.truncated:
                total = self._statement(self.source.grand_total, run, scope="filtered")
                aux.append(self._aux(run, "grand_total", "gt"))
                meta = meta.model_copy(update={"grand_total": total})
            return meta, rows
        if share.share_scope == "unfiltered":
            total = self._statement(self.source.grand_total, run, scope="unfiltered")
            aux.append(self._aux(run, "grand_total", "gt"))
        elif (meta.grand_total or {}).get(share.measure) is not None:
            total = meta.grand_total
        else:                                  # missing or NULL on the run: fetch one total
            total = self._statement(self.source.grand_total, run, scope="filtered")
            aux.append(self._aux(run, "grand_total", "gt"))
            meta = meta.model_copy(update={"grand_total": total})
        denominator = (total or {}).get(share.measure)
        if denominator is None:
            raise _NoDenominator
        label = self.info.tenant.locale.remainder_label
        m, dim = share.measure, share.by
        ext = self.info.metric_ext(m)
        shares = self.calc.share_top_n(
            [(r[dim], r[m]) for r in rows], denominator, ir.rank.n if ir.rank else None,
            remainder_row=share.remainder_row, remainder_label=label,
            additive=ext is not None and ext.additivity == "additive", truncated=meta.truncated)
        # Calc returns the retained rows in input order, followed by any remainder.
        # Preserve other engine columns on retained rows; a remainder has no such columns.
        out = []
        for i, item in enumerate(shares):
            original = (rows[i] if not item.is_remainder and i < len(rows)
                        and rows[i][dim] == item.key else {})
            out.append({**original, dim: item.key, m: item.value, "share": item.share})
        return meta, out

    # ------------------------------------------------------------ derived metrics
    def _derive(self, ops, measure: str, current, baseline, metrics, labels) -> None:
        kwargs = _op_kwargs(self.info, measure, measure)
        for op in ops:
            d = self.calc.apply_op(op, current, baseline, **kwargs)
            key = derived_key(op, measure)
            metrics[key] = d.value
            if d.label is not None:
                labels[key] = d.label

    def _derived(self, ir: IRv1, rows: list[dict], kind: str):
        metrics: dict[str, float | None] = {}
        labels: dict[str, str] = {}
        if ir.compare is None or kind != "scalar" or not rows:
            return metrics, labels
        m = ir.measures[0]
        self._derive(ir.compare.ops, m, rows[0].get(m), rows[0].get(baseline_col(m)),
                     metrics, labels)
        return metrics, labels

    # ------------------------------------------------------------ gaps and partial periods
    def _time_fixes(self, run, resolved, ir, rows, meta):
        rng = resolved.time
        if ir.time_grain is None or rng.start is None or rng.end is None:
            return rows, meta
        m = ir.measures[0]
        ext = self.info.metric_ext(m)
        calendar = self.info.tenant.calendar
        calendar_kwargs = dict(week_start=calendar.week_start,
                               fiscal_year_start_month=calendar.fiscal_year_start_month)
        # Decode ISO row keys only. Calc owns bucket alignment, validation and filling.
        keyed_rows = [(date.fromisoformat(r[TIME_KEY]) if isinstance(r[TIME_KEY], str)
                       else r[TIME_KEY], r) for r in rows]
        gf = self.calc.gap_fill(
            [(key, r[m]) for key, r in keyed_rows], rng.start, rng.end, ir.time_grain,
            additivity=ext.additivity if ext is not None else "non_additive", **calendar_kwargs)
        as_of = self._as_of_date(run, resolved)
        partial = self.calc.partial_periods([key for key, _ in gf.rows], ir.time_grain, as_of,
                                            **calendar_kwargs)
        originals = {key.date() if isinstance(key, datetime) else key: r for key, r in keyed_rows}
        out = [{**originals.get(key, {}), TIME_KEY: key.isoformat(), m: value}
               for key, value in gf.rows]
        meta = meta.model_copy(update={"gap_filled_buckets": list(gf.filled),
                                       "partial_period_buckets": list(partial)})
        return out, meta

    @staticmethod
    def _as_of_date(run: QueryRun, resolved: ResolvedIR) -> date:
        """Tenant-local date for partial periods: data_as_of in the resolved tz, else today."""
        if run.data_as_of is None:
            return resolved.today
        inst = run.data_as_of
        if inst.tzinfo is None or inst.utcoffset() is None:
            inst = inst.replace(tzinfo=timezone.utc)
        return local_today(inst, resolved.tz)

    # ------------------------------------------------------------ labels and subtitle
    def _labels(self, ir: IRv1) -> dict:
        m = ir.measures[0]
        ext = self.info.metric_ext(m)
        formats = {}
        for d in ir.dimensions:
            dext = self.info.field_extension(d, "dimension")
            if dext is not None:
                formats[d] = dext.display_format
        return dict(measure_label=_name_of(m), unit=ext.unit if ext is not None else None,
                    dimension_label=_name_of(ir.dimensions[0]) if ir.dimensions else None,
                    display_formats=formats)

    @staticmethod
    def _subtitle(run: QueryRun, resolved: ResolvedIR) -> str:
        t = resolved.time
        parts = ["all time" if t.start is None or t.end is None else _range_text(t.start, t.end)]
        if t.source == "default_time_range":
            parts[0] += " (default time range)"
        c = resolved.compare
        if c is not None and c.previous is not None:
            parts.append(f"compared with {_range_text(*c.previous)} ({c.mode})")
        share = run.ir.share
        if share is not None:
            parts.append(f"share of {share.share_scope} total")
        if run.data_as_of is not None:
            parts.append(f"data as of {run.data_as_of.date().isoformat()}")
        return " | ".join(parts)

    # ------------------------------------------------------------ empty result
    def _empty(self, run: QueryRun, ir: IRv1, common: dict) -> ShapedRun:
        run = run.model_copy(update={"status": "empty", "shape": "empty"})
        notices: list[str] = []
        aux: list[QueryRun] = []
        suggestions: list[str] = []
        try:
            diag = self._statement(self.source.diagnose, run)
            aux.append(self._aux(run, "diagnostic", "dg"))
            suggestions = self._suggest(run, ir, diag.filter_index)
        except _Cap:
            notices.append(CAP_CODE)
        message = "No rows matched the question."
        if suggestions:
            message += " Close values: " + ", ".join(suggestions) + "."
        return ShapedRun(run=run, rows=[], message=message, narrate=False,
                         suggestions=suggestions, notices=notices, aux_runs=aux, **common)

    def _suggest(self, run: QueryRun, ir: IRv1, filter_index: int | None) -> list[str]:
        """Close values the user may see. Raises _Cap when the live lookup is refused."""
        if filter_index is None or not 0 <= filter_index < len(ir.filters):
            return []
        f = ir.filters[filter_index]
        dim = f.member
        if dim not in policy.allowed_members(self.ctx.manifest, self.ctx.user) or not f.values:
            return []
        term = str(f.values[0])
        limit = self.limits.catalog_max_results
        found = self._from_index(dim, term, limit)
        if not found:
            found = self.source.live_lookup  # counted statement, policy applied inside
            found = self._statement(found, dim, term, self.ctx.user)
        return list(found)[:limit]

    def _from_index(self, dim: str, term: str, limit: int) -> list[str]:
        if self.index is None:
            return []
        entries = self.index.close_values(
            dimension_id=dim, term=term, min_similarity=self.limits.suggestion_min_similarity,
            predicates=policy.value_predicates(self.ctx.manifest, self.ctx.user, dim),
            limit=limit)
        return [e.value for e in entries
                if policy.value_visible(e.tags, self.ctx.manifest, self.ctx.user, dim)]

    # ------------------------------------------------------------ cross-view card
    def shape_card(self, shaped_runs: list[ShapedRun], dispatch: Dispatch,
                   combine: CrossFactCombine, *,
                   crossview_result: CrossViewResult | None = None) -> CardResult:
        """Present the existing Case 1/3 result. The engine owns totals, ops and statements."""
        if any(s.run.status == "policy_denied" for s in shaped_runs):
            return CardResult(status="policy_denied")
        if dispatch.case not in (1, 3):
            return CardResult()
        if any(shaped_runs[i].run.status != "ok" for i in combine.side_indices):
            return CardResult()               # no statement, no derived metric
        if crossview_result is None:
            return CardResult(status="error", error_code=CROSSVIEW_RESULT_MISSING)
        result = crossview_result
        notices = list(result.notes)
        if result.error_code == CAP_CODE and CAP_CODE not in notices:
            notices.append(CAP_CODE)
        if result.status != "ok":
            return CardResult(status=result.status, error_code=result.error_code, notices=notices)
        statuses = [result.side_status.get(i) for i in combine.side_indices]
        if "policy_denied" in statuses:
            return CardResult(status="policy_denied", notices=notices)
        if any(status != "ok" for status in statuses):
            return CardResult(status="error", notices=notices)
        if dispatch.case == 3 and any(
            result.side_totals.get(i, {}).get(shaped_runs[i].run.ir.measures[0]) is None
            for i in combine.side_indices
        ):
            return CardResult(notices=notices)       # L1: no metric for a NULL side total
        return CardResult(derived_metrics=dict(result.derived_metrics),
                          derived_labels=dict(result.derived_labels), notices=notices)
