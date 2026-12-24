"""B10 shape (spec 7.2, 8.3-8.5, 10, 12): run shape, derived metrics, share, gap fill, partial
periods, grand totals and empty-result handling.

B10 computes nothing itself: single-run calculations go through `calc` (default: the module
phase_b.engine.calc; a test may inject a spy with the same four functions). Cross-view
card values are computed by 4c's run_crossview (engine) and reach the card on the QueryRun; B10 adds
none. ShapedRun lives in flow/steps.py (the 4c/4d interface). Every
statement goes through the injected engine source, which counts and refuses at the turn cap
(GatewayRefusal "statement_cap_exceeded"). B10 opens no connection and keeps no counter.
"""
from __future__ import annotations

import concurrent.futures
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1, Rank
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.engine import calc as real_calc
from phase_b.engine.bucket_position import bucket_calendar
from phase_b.engine.calculated_rules import complete_periods
from phase_b.engine.crossview import _op_kwargs
from phase_b.engine.hidden import Hidden, number
from phase_b.engine.ranking import _sorted_nulls_last, rank_rows
from phase_b.engine.unit_guard import GuardRefusal, needs_one_unit
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.b6_resolve import ResolvedIR, local_today
from phase_b.flow.disclosures import NOTE
from phase_b.flow.naming import (describe_columns, display_name, filters_text, fixed_unit, split_side, unique_names,
                                 with_period)
from phase_b.flow.steps import ShapedRun
from phase_b.gateway.turn_counter import CAP_CODE
from phase_b.gateway.guard import GatewayRefusal
from phase_b.index import policy

TIME_KEY = "bucket"                 # row key of the time bucket (engine output; calc.py names no key)
SHARE_DENOMINATOR_MISSING = "share_denominator_missing"     # owner: name (provisional)
RANK_PARTITION_UNSUPPORTED = "rank_partition_not_supported"  # owner: name (provisional)
RANK_BY_NOT_IN_ROWS = "rank_by_not_in_rows"                  # owner: name (provisional)
ROWS_TRUNCATED = "rows_truncated"                             # note code (B14 sentence: disclosures)
# empty-result messages (code-built, no LLM; owner decision 19 Dec 2026)
FILTERS_REMOVED_ALL_ROWS = "The filters removed all rows."
FILTERS_AND_RULE_REMOVED_ALL_ROWS = "The filters and the rule removed all rows."
NO_DATA_IN_TIME_RANGE = "No data in this time range."
NO_ROWS_MATCHED = "No rows matched the question."     # the diagnostic was refused or failed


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
class CardResult:
    """Cross-view derived metrics of one card (spec 7A.3)."""
    derived_metrics: dict[str, float | None] = field(default_factory=dict)
    derived_labels: dict[str, str] = field(default_factory=dict)
    status: str = "ok"                       # ok | empty | not_covered | error | policy_denied
    error_code: str | None = None
    notices: list[str] = field(default_factory=list)
    aux_runs: list[QueryRun] = field(default_factory=list)


def _end_inclusive(end: date) -> date:
    return end - timedelta(days=1)


def _range_text(start: date, end: date) -> str:
    return f"{start.isoformat()} to {_end_inclusive(end).isoformat()}"


def period_text(period: tuple[date, date] | None) -> str:
    """The text of a resolved period (end exclusive); None: no time range."""
    return "all time" if period is None else _range_text(*period)


def default_filters(ir: IRv1, resolved: ResolvedIR, info: policy.ModelInfo) -> list:
    """The filters of `ir` that are view default filters B6 added (ResolvedIR.applied "default_filter:<member>").
    A user filter on the same member is not a default unless it equals the manifest default."""
    locked = {df.filter.member: df.filter for df in info.views[ir.view].ext.default_filters
              if not df.overridable}
    out = []
    for f in ir.filters:
        if f"default_filter:{f.member}" not in resolved.applied:
            continue
        d = locked.get(f.member)
        if d is None or f == d:
            out.append(f)
    return out


def user_filters(ir: IRv1, resolved: ResolvedIR, info: policy.ModelInfo) -> list:
    """The filters the user asked for: the IR filters that are not B6 default filters."""
    defaults = default_filters(ir, resolved, info)
    return [f for f in ir.filters if f not in defaults]


class _Cap(Exception):
    """The source refused a statement at the turn cap."""


class _ShareUnsupported(Exception):
    """A share run whose rank B10 cannot apply honestly; carries the error code."""
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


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
        return self._with_columns(self._shaped(run, resolved, asked_for=asked_for), resolved)

    def _with_columns(self, out: ShapedRun, resolved: ResolvedIR) -> ShapedRun:
        """NAM-3: describe every row column and derived value; the two labels of the run come from them."""
        ir = out.run.ir
        if ir is None:
            return out
        keys = dict.fromkeys(k for row in out.rows for k in row) or dict.fromkeys([*ir.dimensions, *ir.measures])
        cols = describe_columns(self.info, out.run, [*(keys | dict.fromkeys(out.run.derived_metrics))],
                                [with_period(ir, resolved)])
        names = {c.key: c.name for c in cols}
        # the label of a comparison is for both sides, not for the current one
        return replace(out, columns=cols,
                       measure_label=out.measure_label if ir.compare else names.get(ir.measures[0], out.measure_label),
                       dimension_label=names.get(ir.dimensions[0], out.dimension_label) if ir.dimensions else None)

    def _shaped(self, run: QueryRun, resolved: ResolvedIR, *, asked_for: bool) -> ShapedRun:
        ir = run.ir
        # the engine gives status "empty" for zero rows: it gets the owner's diagnostic like an ok run without rows
        if run.status not in ("ok", "empty") or run.ir is None:
            return self._passthrough(run, resolved, asked_for)
        rows = self.source.rows(run)
        # read before a Top N cut: a hidden count that is left out is also the total minus the shown rows
        hidden = any(isinstance(v, Hidden) for r in rows for v in r.values())
        base = self._labels(ir)
        subtitle = self._subtitle(run, resolved)
        common = dict(subtitle=subtitle, asked_for=asked_for, **base)
        if not rows or self._all_null_scalar(ir, rows):
            return self._empty(run, ir, common, resolved)
        kind = self._shape_kind(ir)
        run = run.model_copy(update={"shape": kind})
        if run.rows_meta is None:
            run = run.model_copy(update={"rows_meta": RowsMeta(
                row_count=len(rows), truncated=False, grand_total=None)})
        # a cross-view run (columns "a:<measure>", or a rank by a derived op) also has a rank: crossview applied it
        if ir.rank is not None and "." in ir.rank.by and not any(split_side(k)[0] for k in rows[0]):
            if ir.rank.by not in rows[0]:
                failed = run.model_copy(update={"status": "error", "error_code": RANK_BY_NOT_IN_ROWS})
                return ShapedRun(run=failed, rows=[], narrate=False, **common)
            rows, meta = self._rank_cut(ir, rows, run.rows_meta)
            run = run.model_copy(update={"rows_meta": meta})
        elif ir.rank is not None:
            run = run.model_copy(update={"rows_meta": run.rows_meta.model_copy(update={
                "ties_extend_beyond_n": self._beyond_n(ir.rank, rows)})})
        notices: list[str] = []
        aux: list[QueryRun] = []
        meta = run.rows_meta
        try:
            meta, rows = self._totals_and_share(run, ir, rows, aux, hidden)
        except GuardRefusal as e:                # CUR-4: no part of the result is shown
            refused = run.model_copy(update={"status": "not_covered", "error_code": e.code})
            return ShapedRun(run=refused, rows=[], narrate=False, **common)
        except (_Cap, _NoDenominator, _ShareUnsupported) as e:
            code = (CAP_CODE if isinstance(e, _Cap) else e.code if isinstance(e, _ShareUnsupported)
                    else SHARE_DENOMINATOR_MISSING)
            if isinstance(e, _Cap):
                notices.append(CAP_CODE)
            if ir.share is not None:         # a share is never shown without calc.share_top_n
                err = run.model_copy(update={"status": "error", "error_code": code})
                return ShapedRun(run=err, rows=rows, notices=notices, aux_runs=aux, **common)
        derived, labels = self._derived(ir, rows, kind)
        if ir.time_grain is not None and resolved.compare is not None:
            rows, meta, no_data, codes = self._pair_fixes(run, resolved, ir, rows, meta)
            labels = {**labels, **{f"{NOTE}{code}": ir.time_grain for code in codes}}
        else:
            rows, meta, no_data = self._time_fixes(run, resolved, ir, rows, meta)
        if ir.having and (ir.share is not None or meta.grand_total is not None):         # FLT-3
            labels = {**labels, f"{NOTE}total_before_group_filter": ""}
        if meta.truncated:      # B2: a cut result is disclosed (B14 shows the note), never shown as complete
            labels = {**labels, f"{NOTE}{ROWS_TRUNCATED}": str(len(rows))}
        if any(isinstance(v, Hidden) for r in rows for v in r.values()):                  # PRV-18
            labels = {**labels, f"{NOTE}small_groups": str(self.info.personal.smallest_group)}
        if meta.ties_extend_beyond_n:
            labels = {**labels, f"{NOTE}rank_ties": str(ir.rank.n)}
        if ir.rank is not None and ir.time_grain is not None:
            labels = {**labels, f"{NOTE}rank_periods": ""}
        used = [ir.rank.by] if ir.rank else []
        used += [*(m for m, _ in ir.order_by), *(h.measure for h in ir.having)]
        if ir.compare and len(ir.measures) > 1 and kind != "scalar" and any("." not in x for x in used):
            labels = {**labels, f"{NOTE}change_of_first_measure": base["measure_labels"][ir.measures[0]]}
        run = run.model_copy(update={"rows_meta": meta, "derived_metrics": derived,
                                     "derived_labels": labels})
        return ShapedRun(run=run, rows=rows, notices=notices, aux_runs=aux,
                         no_data_buckets=tuple(no_data), **common)

    def _passthrough(self, run: QueryRun, resolved: ResolvedIR, asked_for: bool) -> ShapedRun:
        """A run that is not ok or empty (policy_denied, error, schema_drift, not_covered) is
        returned unchanged: no statement, no lookup, no suggestion, no narration."""
        if run.ir is None:
            return ShapedRun(run=run, rows=[], subtitle="", measure_label="", unit=None,
                             dimension_label=None, asked_for=asked_for, narrate=False)
        return ShapedRun(run=run, rows=[], subtitle=self._subtitle(run, resolved),
                         asked_for=asked_for, narrate=False, **self._labels(run.ir))

    @staticmethod
    def _all_null_scalar(ir: IRv1, rows: list[dict]) -> bool:
        """Owner Q7: an ungrouped aggregate always returns one row; when every measure in it is NULL it is empty.
        The totals of several sides ("a:<measure>", or a measure and its baseline): when every side is NULL."""
        if ir.dimensions or ir.time_grain is not None or len(rows) != 1:
            return False
        keys = [k for k in rows[0] if split_side(k)[0]] or [*ir.measures, *map(baseline_col, ir.measures)]
        return all(rows[0].get(k) is None for k in keys)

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
    def _totals_and_share(self, run, ir, rows, aux, hidden: bool):
        """Fetch the grand total when needed (one counted statement) and apply share.
        Raises _Cap (statement refused at the cap) or _NoDenominator (share measure total
        missing or NULL, no cap hit)."""
        meta = run.rows_meta
        share = ir.share
        if share is not None and ir.rank is not None and ir.rank.partition_by:
            raise _ShareUnsupported(RANK_PARTITION_UNSUPPORTED)   # before any statement
        if share is None:
            if meta.grand_total is None and meta.truncated:
                try:
                    total = self._statement(self.source.grand_total, run, scope="filtered")
                except GuardRefusal:
                    if needs_one_unit(ir):
                        raise
                    return meta, rows       # each row is valid alone (for example one per currency): no total
                aux.append(self._aux(run, "grand_total", "gt"))
                meta = meta.model_copy(update={"grand_total": self._known(total)})
            elif meta.grand_total is None and self._lists_a_total(ir, rows, hidden):
                meta = meta.model_copy(update={"grand_total": self._list_total(run, aux)})
            return meta, rows
        if share.share_scope == "unfiltered":
            total = self._statement(self.source.grand_total, run, scope="unfiltered")
            aux.append(self._aux(run, "grand_total", "gt"))
        elif (meta.grand_total or {}).get(share.measure) is not None:
            total = meta.grand_total
        else:                                  # missing or NULL on the run: fetch one total
            total = self._statement(self.source.grand_total, run, scope="filtered")
            aux.append(self._aux(run, "grand_total", "gt"))
            meta = meta.model_copy(update={"grand_total": self._known(total)})
        denominator = (total or {}).get(share.measure)
        if denominator is None:
            raise _NoDenominator
        label = self.info.tenant.locale.remainder_label
        m, dim = share.measure, share.by
        if hidden and meta.grand_total and not meta.truncated:      # LEV-29: a complete list with a hidden count
            meta = meta.model_copy(update={"grand_total": dict.fromkeys(meta.grand_total)})
        elif any(isinstance(r[m], Hidden) for r in rows) and meta.grand_total:      # total - shown rows = hidden count
            meta = meta.model_copy(update={"grand_total": {**meta.grand_total, m: None}})
        ext = self.info.metric_ext(m)
        shares = self.calc.share_top_n(
            [(r[dim], r[m]) for r in rows], denominator, meta.row_count if ir.rank else None,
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

    @staticmethod
    def _lists_a_total(ir: IRv1, rows: list[dict], hidden: bool) -> bool:
        """LEV-29 (owner, 24 Dec 2026): a complete breakdown or ranking of two rows or more has a total. Not a trend, a
        comparison, a group filter, a target table or a joined run (its sides have no one total query). A hidden count:
        total minus the shown rows would give it."""
        return (bool(ir.dimensions) and len(rows) > 1 and not hidden and ir.time_grain is None and ir.compare is None
                and not ir.having and ir.benchmark is None and not any(split_side(k)[0] for k in rows[0]))

    def _list_total(self, run: QueryRun, aux: list[QueryRun]) -> dict | None:
        """The total of a complete list, or None. The rows are shown anyway: a total that cannot be had is never an
        error. The aux run keeps the stable code of the reason for the trace."""
        made = self._aux(run, "grand_total", "gt")
        try:
            total = self._statement(self.source.grand_total, run, scope="filtered")
        except GuardRefusal as e:               # two currencies or units in the total: each row is valid alone
            aux.append(made.model_copy(update={"status": "not_covered", "error_code": e.code}))
            return None
        except _Cap:
            aux.append(made.model_copy(update={"status": "error", "error_code": CAP_CODE, "statements": 0}))
            return None
        except concurrent.futures.CancelledError:
            raise
        except Exception:       # noqa: BLE001 - LEV-29: the list stays without a total; traced as internal_error
            aux.append(made.model_copy(update={"status": "error", "error_code": "internal_error"}))
            return None
        if not total:                           # the statement failed
            code = getattr(self.source, "total_error", None) or "internal_error"
            aux.append(made.model_copy(update={"status": "error", "error_code": code}))
            return None
        aux.append(made)
        return self._known(total)

    @staticmethod
    def _known(total: dict) -> dict:
        """A total that is a hidden count is no number."""
        return {m: number(v) for m, v in total.items()}

    @staticmethod
    def _group_of(rank: Rank, row: dict) -> tuple:
        """The group of a row to rank in. A time dimension is in the rows as its bucket."""
        return tuple(row.get(m if m in row else TIME_KEY) for m in rank.partition_by)

    @classmethod
    def _beyond_n(cls, rank: Rank, rows: list[dict]) -> bool:
        """Ties gave a group more than N rows (B14 says so)."""
        return any(count > rank.n for count in Counter(cls._group_of(rank, r) for r in rows).values())

    @classmethod
    def _rank_cut(cls, ir: IRv1, rows: list[dict], meta: RowsMeta) -> tuple[list[dict], RowsMeta]:
        """Top N of one view (B3, MEA-7), with the rank mode of L10 (engine/ranking.py). One group follows the other, in
        the asked order, else by name or date. A measure that only ranks is removed. For a share the rows that are left
        out follow the kept ones (meta.row_count), because they make the remainder."""
        rank, order = ir.rank, dict(ir.order_by)
        table = [(r[rank.by], *cls._group_of(rank, r)) for r in rows]
        group_at = {m: at for at, m in enumerate(rank.partition_by, 1)}
        kept, _ = rank_rows(table, 0, rank, list(group_at.values()))
        for m in reversed([*(m for m in order if m in group_at), *(m for m in group_at if m not in order)]):
            kept = _sorted_nulls_last(table, kept, group_at[m], order.get(m) == "desc")
        out = sorted(set(range(len(rows))) - set(kept))
        shown = [rows[j] for j in kept]
        update = {"ties_extend_beyond_n": cls._beyond_n(rank, shown), "row_count": len(kept)}
        # The engine ordered by rank.by. A value left out proves that a result cut at the row cap holds the true top N.
        # A blank proves nothing: the database may put blanks first.
        if ir.share is None and any(table[j][0] is not None for j in out):
            update["truncated"] = False
        if ir.share is not None:
            shown += [rows[j] for j in out]
        if rank.by not in ir.measures:
            shown = [{k: v for k, v in r.items() if k != rank.by} for r in shown]
        return shown, meta.model_copy(update=update)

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
        for m in ir.measures:
            self._derive(ir.compare.ops, m, rows[0].get(m), rows[0].get(baseline_col(m)), metrics, labels)
        return metrics, labels

    # ------------------------------------------------------------ gaps and partial periods
    @staticmethod
    def _bucket_key(value):
        """Decode an ISO row key (a date or a Cube-style datetime string). A midnight value
        becomes a date; a key with a time of day stays a datetime so calc refuses it."""
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if isinstance(value, datetime) and value.time() == datetime.min.time():
            return value.date()
        return value

    def _time_fixes(self, run, resolved, ir, rows, meta):
        rng = resolved.time
        if ir.time_grain is None or ir.share is not None or rng.start is None or rng.end is None:
            return rows, meta, []   # a share run is not a time series (rows may lack the bucket)
        calendar = bucket_calendar(ir, self.info.tenant.calendar)
        if ir.rules:                # the periods that the rule leaves out have no number: never filled with 0 (RUL-11)
            whole = complete_periods(rng.start, rng.end, ir.time_grain, calendar, resolved.today)
            rng = rng if whole is None else replace(rng, start=whole[0], end=whole[1])
        calendar_kwargs = dict(week_start=calendar.week_start,
                               fiscal_year_start_month=calendar.fiscal_year_start_month)
        # Gap fill runs per series (one per combination of dimension values) and per measure.
        as_of = self._as_of_date(run, resolved)
        # Q13: buckets that start after data_as_of (unknown: after today) are not real data: kept as None
        # ("no data yet"), never zero-filled, never dropped. `as_of` is already data_as_of or resolved.today.
        fill_until = as_of
        main = ir.time.time_dim if ir.time is not None and ir.time.time_dim else \
            self.info.views[ir.view].ext.default_time_dim
        joined = any(split_side(k)[0] for k in rows[0])         # "a:<measure>": no single measure to fill
        cut = meta.truncated or ir.limit is not None and len(rows) >= ir.limit
        # people with the same masked text are not one series (PRV-6)
        masked = any(self.info.personal.protected(d) for d in ir.dimensions)
        if joined or cut or masked or ir.having or ir.rank is not None or any(
                f.member == main and f.op != "is_not_null" for f in ir.filters):
            # a bucket that is not in the rows may have been removed (filter, rank, limit): filling shows a false 0
            keys = [self._bucket_key(r[TIME_KEY]) for r in rows]
            partial = self.calc.partial_periods(sorted(set(keys)), ir.time_grain, as_of, **calendar_kwargs)
            return [{**r, TIME_KEY: k.isoformat()} for r, k in zip(rows, keys)], \
                meta.model_copy(update={"partial_period_buckets": list(partial)}), []
        no_data: list[str] = []
        series: dict[tuple, list] = {}
        for r in rows:
            series.setdefault(tuple(r.get(d) for d in ir.dimensions), []).append(
                (self._bucket_key(r[TIME_KEY]), r))
        out: list[dict] = []
        filled: list[str] = []
        grid: list = []
        for dim_values, keyed_rows in series.items():
            gfs = []
            for m in ir.measures:
                ext = self.info.metric_ext(m)
                gfs.append(self.calc.gap_fill(
                    [(key, r.get(m)) for key, r in keyed_rows], rng.start, rng.end,
                    ir.time_grain,
                    additivity=ext.additivity if ext is not None else "non_additive",
                    fill_until=fill_until, **calendar_kwargs))
            originals = {key.date() if isinstance(key, datetime) else key: r
                         for key, r in keyed_rows}
            for i, (key, _) in enumerate(gfs[0].rows):
                row = {**dict(zip(ir.dimensions, dim_values)), **originals.get(key, {}),
                       TIME_KEY: key.isoformat()}
                for m, gf in zip(ir.measures, gfs):
                    row[m] = gf.rows[i][1]
                out.append(row)
            filled += [f for f in gfs[0].filled if f not in filled]
            no_data += [f for f in gfs[0].no_data if f not in no_data]
            grid = grid or [key for key, _ in gfs[0].rows]
        partial = self.calc.partial_periods(grid, ir.time_grain, as_of, **calendar_kwargs)
        meta = meta.model_copy(update={"gap_filled_buckets": filled,
                                       "partial_period_buckets": list(partial)})
        return out, meta, sorted(no_data)

    def _pair_fixes(self, run, resolved, ir, rows, meta):
        """A trend of two sides (CMP-5, CMP-6). The engine placed every bucket; nothing is filled here: a blank stays a
        blank, and a bucket after data_as_of is "no data yet". Also returns the note codes that say why a row has no
        change, or a change of unequal days."""
        calendar, as_of, grain = bucket_calendar(ir, self.info.tenant.calendar), self._as_of_date(run, resolved), ir.time_grain
        two = ir.compare.kind != "segments"                         # two segments have one date for both sides
        before = baseline_col(TIME_KEY) if two else TIME_KEY
        rows = [{**r, **{k: None if r.get(k) is None else self._bucket_key(r[k]) for k in (TIME_KEY, before)}}
                for r in rows]
        no_data, seen, codes = set(), set(), set()

        def days(start: date, period) -> tuple[int, bool]:
            """(days of the bucket that the side holds, it is cut)."""
            end = real_calc._next_bucket(start, grain)
            low, high = max(start, period[0]), min(end, period[1], as_of + timedelta(days=1))
            return (high - low).days, (low, high) != (start, end)

        for r in rows:
            for key, values in ((TIME_KEY, ir.measures), (before, [baseline_col(m) for m in ir.measures])):
                if r[key] is not None:
                    seen.add(r[key])
                    if r[key] > as_of and all(r.get(v) is None for v in values):
                        no_data.add(r[key])
            missing = [(r.get(m) is None, r.get(baseline_col(m)) is None) for m in ir.measures]
            if (r[TIME_KEY] is None) != (r[before] is None):
                codes.add("periods_differ")
                continue
            if any(a != b for a, b in missing):
                codes.add("one_side_only")
            if two and r[TIME_KEY] is not None and (False, False) in missing:
                (now, now_cut), (then, then_cut) = (days(r[k], p) for k, p in (
                    (TIME_KEY, resolved.compare.current), (before, resolved.compare.previous)))
                if (now_cut or then_cut) and now != then:
                    codes.add("uneven_buckets")
        partial = self.calc.partial_periods(sorted(seen), grain, as_of, week_start=calendar.week_start,
                                            fiscal_year_start_month=calendar.fiscal_year_start_month)
        rows = [{**r, **{k: r[k] and r[k].isoformat() for k in (TIME_KEY, before)}} for r in rows]
        return rows, meta.model_copy(update={"partial_period_buckets": list(partial)}), \
            sorted(d.isoformat() for d in no_data), sorted(codes)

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
        formats = {}
        for d in ir.dimensions:
            dext = self.info.field_extension(d, "dimension")
            if dext is not None:
                formats[d] = dext.display_format
        names = unique_names([(display_name(self.info, x), ir.view, x) for x in ir.measures])
        return dict(measure_label=display_name(self.info, m), unit=fixed_unit(self.info, m),
                    measure_labels=dict(zip(ir.measures, names)),
                    dimension_label=display_name(self.info, ir.dimensions[0]) if ir.dimensions else None,
                    display_formats=formats)

    def _subtitle(self, run: QueryRun, resolved: ResolvedIR) -> str:
        t = resolved.time
        everything = "the dates of the filter" if t.source == "date_filter" else "all time"
        parts = [everything if t.start is None or t.end is None else _range_text(t.start, t.end)]
        if t.source == "default_time_range":
            parts[0] += " (default time range)"
        c = resolved.compare
        if c is not None and c.kind == "segments":
            asked = run.ir.compare
            parts.append(f"{filters_text(self.info, asked.filter_left)} compared with "
                         f"{filters_text(self.info, asked.filter_right)}")
        elif c is not None:         # the mode says how the baseline dates were found; two named periods have none
            mode = "" if c.kind == "arbitrary_periods" else f" ({c.mode})"
            parts.append(f"compared with {period_text(c.previous)}{mode}")
        share = run.ir.share
        if share is not None:
            parts.append(f"share of {share.share_scope} total")
        if run.data_as_of is not None:
            # HON-52: the day in the zone of the area, else of the client; the zone of the user never moves it
            inst = run.data_as_of if run.data_as_of.utcoffset() is not None \
                else run.data_as_of.replace(tzinfo=timezone.utc)
            view = self.info.views.get(run.ir.view) if run.ir is not None else None
            zone = (view.ext.timezone if view else None) or self.info.tenant.calendar.timezone
            parts.append(f"data as of {local_today(inst, zone).isoformat()}")
        return " | ".join(parts)

    # ------------------------------------------------------------ empty result
    def _empty(self, run: QueryRun, ir: IRv1, common: dict, resolved: ResolvedIR) -> ShapedRun:
        """Owner-defined diagnostic (19 Dec 2026): ONE counted statement re-runs the card with the user's filters
        removed (same time range, same policy). Rows came back: the filters removed all rows, with close values
        from S2 (no warehouse statement). No rows: no data in this time range."""
        run = run.model_copy(update={"status": "empty", "shape": "empty"})
        notices: list[str] = []
        aux: list[QueryRun] = []
        suggestions: list[str] = []
        message = NO_ROWS_MATCHED
        try:
            diag = self._statement(self.source.diagnose, run)
            aux.append(self._aux(run, "diagnostic", "dg"))
            if diag.has_rows is True:
                message = FILTERS_AND_RULE_REMOVED_ALL_ROWS if ir.rules else FILTERS_REMOVED_ALL_ROWS
                suggestions = self._suggest(ir, resolved)
            elif diag.has_rows is False and not ir.rules:       # with a rule: there may be data, but nobody is kept
                message = NO_DATA_IN_TIME_RANGE
        except _Cap:
            notices.append(CAP_CODE)
        if suggestions:
            message += " Close values: " + ", ".join(suggestions) + "."
        return ShapedRun(run=run, rows=[], message=message, narrate=False,
                         suggestions=suggestions, notices=notices, aux_runs=aux, **common)

    def _suggest(self, ir: IRv1, resolved: ResolvedIR) -> list[str]:
        """Close values (S2 only, no statement) for the values of the user's eq / in filters on members the
        user may see."""
        allowed = policy.allowed_members(self.ctx.manifest, self.ctx.user)
        limit = self.limits.catalog_max_results
        out: list[str] = []
        for f in user_filters(ir, resolved, self.info):
            if f.op not in ("eq", "in") or f.member not in allowed:
                continue
            for v in f.values:
                for value in self._from_index(f.member, str(v), limit):
                    if value not in out:
                        out.append(value)
        return out[:limit]

    def _from_index(self, dim: str, term: str, limit: int) -> list[str]:
        if self.index is None:
            return []
        entries = self.index.close_values(
            dimension_id=dim, term=term, min_similarity=self.limits.suggestion_min_similarity,
            predicates=policy.value_predicates(self.ctx.manifest, self.ctx.user, dim),
            limit=limit)
        return [e.value for e in entries
                if getattr(e, "policy_checked", False)      # the S2 adapter applied the policy in its SQL
                or policy.value_visible(e.tags, self.ctx.manifest, self.ctx.user, dim)]
