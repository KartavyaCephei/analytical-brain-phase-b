"""Step 11 (spec block EF 4.2, 5.1): the fields of a card that only the screen reads. Filled by B14 after the writer and
the number check, so their input is not changed. No LLM, no warehouse query, nothing is logged.

Every fixed sentence of a card is in this file (UI-6), every number and date text in flow/number_text.py (UI-2)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Mapping

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.response import AnswerCard, Definition, TurnResponse
from phase_b.contracts.run import AxisTick, QueryRun, TableSpec, VisualData, VisualSpec
from phase_b.engine.hidden import Hidden, Masked
from phase_b.flow import benchmarks, disclosures, fmt, number_text
from phase_b.flow.b10_shape import TIME_KEY, baseline_col, split_derived_key
from phase_b.flow.naming import display_name, fixed_unit, split_side
from phase_b.index import policy

# ---------- the words of a card ----------
MESSAGES = {                                    # one neutral sentence per status: no member, no code
    "not_covered": "This question cannot be answered here.",
    "empty": "No data was found for this question.",
    "partial": "Only a part of this answer could be shown.",
    "error": "The answer could not be made. Please try again.",
    "policy_denied": "You do not have access to this information.",
    "schema_drift": "The data has changed, so this answer cannot be shown.",
}
STALE = "The data is old. It goes up to {date}."
DATA_UP_TO = "Data up to {date}"                # GET /me and a block
ALL_TIME = "all time"                           # the period line of a block without dates
COMPARED = "compared with "                     # + the dates of the baseline
PREVIOUS_PERIOD = "Same for the previous period"
ONLY = "Only "                                  # + a value of the answer
RULE_PREFIX = "Business rule for "              # b14 writes a rule of a measure with it
SEPARATOR = " \u00b7 "
_YES_NO = {True: "Yes", False: "No"}

_CHANGE_OPS = ("diff", "pct_diff")
_PCT_OPS = ("pct_diff", "ratio")
_POINT_OPS = ("diff", "abs_diff", "pct_diff")
_AXIS_KINDS = ("line", "bar_h", "bar_grouped", "bar_diverging", "stacked_bar", "scatter")
_PART_KINDS = ("donut", "treemap")


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# ================================================================ the values of one visual
def _benchmark_columns(columns: list[str]) -> dict[str, str]:
    """The columns of a benchmark table (flow/benchmarks.py) that are no member: what their numbers are. "amount":
    the unit of the measure; "pct": a fraction. The column before "difference" holds the other value."""
    if "difference" not in columns or "difference_pct" not in columns or columns.index("difference") < 1:
        return {}
    other = columns[columns.index("difference") - 1]
    return {other: "amount", "difference": "amount", "difference_pct": "pct"}


class _Column:
    def __init__(self, info, key: str, runs: list, holds: str | None = None):
        described = next((c for sr in runs for c in sr.columns if c.key == key), None)
        op, rest = split_derived_key(key) if ":" in key else ("", key)     # without ":" the key is no op
        self.op = op or (key if key in _CHANGE_OPS else "")
        member = described.member_id if described else split_side(rest)[1].split("__", 1)[0]
        self.member = member if member and "." in member else \
            next((sr.run.ir.measures[0] for sr in runs if sr.run.ir is not None), None)
        self.own = member == self.member
        if described:
            self.kind, unit = described.kind, described.unit
        elif key in (TIME_KEY, baseline_col(TIME_KEY)):
            self.kind, unit = "time", None
        elif self.member and info.is_metric(self.member) and self.own:
            self.kind, unit = ("derived" if self.op else "measure"), fixed_unit(info, self.member)
        else:
            self.kind, unit = ("derived" if self.op or key == "share" else "dimension"), None
        ext = info.metric_ext(self.member) if self.member else None
        if holds and not (info.is_metric(key) and holds == "amount"):      # a metric as a target has its own unit
            self.kind, self.own = "derived", False
            self.member = next((sr.run.ir.measures[0] for sr in runs if sr.run.ir is not None), None)
            ext = info.metric_ext(self.member) if self.member else None
            unit = "pct" if holds == "pct" else next(
                (c.unit for sr in runs for c in sr.columns if c.key == self.member), fixed_unit(info, self.member))
            if key == "difference" and ext is not None and ext.change_unit == "pp":
                unit = "pp"
        if ext is not None and ext.change_unit == "pp" and self.op in _POINT_OPS:
            unit = "pp"
        elif self.op in _PCT_OPS or key == "share":
            unit = "pct"
        self.unit = unit
        self.additive = ext is not None and ext.additivity == "additive" and self.own \
            and self.kind != "dimension" and not self.op and key != "share"
        self.grain = next((sr.run.ir.time_grain for sr in runs if sr.run.ir is not None), None)

    def text(self, value, labels: Mapping[str, str], locale) -> str:
        if value is None:
            return number_text.unknown(locale)
        if isinstance(value, bool):
            return _YES_NO[value]
        if str(value) in labels:
            return labels[str(value)]
        if _is_number(value):
            return str(value) if self.kind in ("dimension", "time") else number_text.number(value, self.unit, locale)
        return number_text.date_text(str(value), self.grain if self.kind == "time" else None, locale)


def _whole(runs: list, data: VisualData | None) -> bool:
    """The shown rows are all the parts: nothing is cut, ranked away or filtered by its value."""
    if data is None or data.truncated:
        return False
    for sr in runs:
        ir, meta = sr.run.ir, sr.run.rows_meta
        if ir is None or (meta is not None and meta.truncated) or ir.having \
                or (ir.rank is not None and not (ir.share is not None and ir.share.remainder_row)):
            return False
    return True


def _total(data: VisualData, at: int) -> float | None:
    """None when a part is not known (UI-4)."""
    values = [row[at] for row in data.rows]
    if not values or not all(_is_number(v) for v in values):
        return None
    return sum(values)


def _tone(info, column: _Column, value) -> str:
    direction = benchmarks.direction(info, column.member) if column.member else None
    if direction is None or not _is_number(value) or not value:
        return "neutral"
    return "better" if (value > 0) == (direction == "increase") else "worse"


def _shares(data: VisualData, columns: list[_Column], runs: list, locale) -> list[str | None] | None:
    """One share text per row of a part chart: the share of the shape step, else the part of a total that is whole."""
    keys = [i for i, c in enumerate(columns) if c.kind in ("dimension", "time")]
    values = [i for i, c in enumerate(columns) if i not in keys]
    if not keys or not values:
        return None
    at, value = keys[0], values[0]
    dimension = data.columns[at]
    given = {str(row[dimension]): row["share"] for sr in runs for row in sr.rows
             if row.get(dimension) is not None and _is_number(row.get("share"))}
    if not given and columns[value].additive and _whole(runs, data):
        total = _total(data, value)
        if total and all(row[value] >= 0 for row in data.rows):
            given = {str(row[at]): row[value] / total for row in data.rows}
    if not given:
        return None
    return [number_text.number(given[str(row[at])], "pct", locale) if str(row[at]) in given else None
            for row in data.rows]


def _data(info, data: VisualData, runs: list, kind: str | None) -> VisualData:
    locale = info.tenant.locale
    holds = _benchmark_columns(data.columns)
    columns = [_Column(info, key, runs, holds.get(key)) for key in data.columns]
    labels = data.value_labels or {}
    text = data.text if data.text is not None else [          # a text that a step made stays
        [c.text(v, labels.get(key, {}), locale) for c, key, v in zip(columns, data.columns, row)] for row in data.rows]
    update: dict = {"text": text, "tone": None, "share_text": None, "series_total_text": None}
    if any(c.op in _CHANGE_OPS for c in columns):
        update["tone"] = [[_tone(info, c, v) if c.op in _CHANGE_OPS else None for c, v in zip(columns, row)]
                          for row in data.rows]
    if kind in _PART_KINDS:
        update["share_text"] = _shares(data, columns, runs, locale)
    if kind is not None and kind != "kpi_card" and _whole(runs, data):
        totals = {key: number_text.number(total, c.unit, locale)
                  for i, (key, c) in enumerate(zip(data.columns, columns))
                  if c.additive and (total := _total(data, i)) is not None}
        update["series_total_text"] = totals or None
    return data.model_copy(update=update)


def _axis(info, spec: VisualSpec, data: VisualData | None, runs: list) -> dict[str, list[AxisTick]] | None:
    if data is None or spec.kind not in _AXIS_KINDS:
        return None
    columns = {key: _Column(info, key, runs) for key in data.columns}
    series = [k for k in data.columns if columns[k].kind not in ("dimension", "time")
              and k != spec.dimension and any(_is_number(row[data.columns.index(k)]) for row in data.rows)]
    series = [k for k in series if k in spec.series] or series
    if not series:
        return None

    def of(keys: list[str], stacked: bool = False) -> list[AxisTick]:
        at = [data.columns.index(k) for k in keys]
        if stacked:             # the ends of a stack: the sum of each sign
            values = [sum(v for i in at if _is_number(v := row[i]) and (v > 0) == positive)
                      for row in data.rows for positive in (True, False)]
        else:
            values = [row[i] for row in data.rows for i in at if _is_number(row[i])]
        made = number_text.ticks(min(values), max(values), columns[keys[0]].unit, info.tenant.locale,
                                 with_zero=spec.kind not in ("line", "scatter"))
        return [AxisTick(value=v, text=t) for v, t in made]

    if spec.kind == "scatter":
        return {"x": of(series[:1]), "y": of(series[1:2])} if len(series) > 1 else None
    return {"value": of(series, stacked=spec.kind == "stacked_bar")}


def visual(info, spec: VisualSpec, shaped: Mapping) -> VisualSpec:
    """The texts, tones, totals and ticks of one visual and of each of its other kinds."""
    runs = [shaped[r] for r in spec.run_ids if r in shaped]
    data = None if spec.data is None else _data(info, spec.data, runs, spec.kind)
    return spec.model_copy(update={"data": data, "axis_ticks": _axis(info, spec, data, runs),
                                   "alternatives": [visual(info, a, shaped) for a in spec.alternatives]})


def table(info, spec: TableSpec, shaped: Mapping) -> TableSpec:
    run_id = spec.run_id.removesuffix("_bm")                            # the table of a comparison with a benchmark
    runs = [shaped[run_id]] if run_id in shaped else []
    data = None if spec.data is None else _data(info, spec.data, runs, None)
    totals = None
    if spec.grand_total is not None:
        locale = info.tenant.locale
        totals = {key: _Column(info, key, runs).text(value, {}, locale) for key, value in spec.grand_total.items()}
    return spec.model_copy(update={"data": data, "grand_total_text": totals})


def with_texts(info, card: AnswerCard, shaped: Mapping) -> AnswerCard:
    """The card with the texts, tones, totals and ticks of all its visuals: the one place for a turn and for a
    block (UI-1)."""
    update = {name: [visual(info, v, shaped) for v in getattr(card, name)] for name in ("kpi_cards", "charts")}
    update.update({name: [table(info, t, shaped) for t in getattr(card, name)]
                   for name in ("tables", "overflow_tables")})
    return card.model_copy(update=update)


# ================================================================ the words of one card
def _periods(runs: list[QueryRun], shaped: Mapping, locale) -> list[str]:
    """The periods of the values. A relative period has its dates only in the columns of the shaped run
    (naming.with_period); without columns: the dates of the plan, when it has them."""
    spans = []
    for run in runs:
        if run.ir is None:
            continue
        found = [c.period for c in getattr(shaped.get(run.run_id), "columns", ())
                 if c.kind == "measure" and not c.baseline and c.period]
        time = run.ir.time
        if not found and time is not None and time.start is not None and time.end is not None:
            found = [(time.start, time.end)]
        spans += found
    return list(dict.fromkeys(fmt.period(s, locale) for s in spans))


def _only_chip(info, user, ir: IRv1, shaped_run) -> str | None:
    """ASK-107: the first value of a split that is not yet filtered. Never of a protected member: only `pii: allow`
    members that this user may see; the rows are already those of the user."""
    compare = ir.compare
    filtered = {f.member for f in [*ir.filters, *((*compare.filter_left, *compare.filter_right) if compare else ())]}
    visible = policy.member_views(info, user)
    for dimension in ir.dimensions:
        if dimension in filtered or ir.view not in visible.get(dimension, ()) \
                or info.personal.kind(dimension) != "allow" or not shaped_run.rows:
            continue
        value = shaped_run.rows[0].get(dimension)
        if value is None or isinstance(value, (bool, Hidden, Masked)) or value == info.tenant.locale.remainder_label:
            continue
        shown = value.isoformat() if isinstance(value, (date, datetime)) else str(value)
        return ONLY + number_text.date_text(shown, None, info.tenant.locale)
    return None


def _chips(info, user, card: AnswerCard, runs: list[QueryRun], shaped: Mapping) -> list[str]:
    if card.route != "data" or card.status not in ("ok", "partial"):
        return []
    run = next((r for r in runs if r.ir is not None and r.run_id in shaped), None)
    if run is None:
        return []
    out = [PREVIOUS_PERIOD] if _periods([run], shaped, info.tenant.locale) else []
    only = _only_chip(info, user, run.ir, shaped[run.run_id])
    return out + ([only] if only else [])


def fill(ctx, card: AnswerCard, runs: list[QueryRun], shaped: Mapping) -> AnswerCard:
    """The card with the fields of the screen. `ctx` None (no model was loaded): only the message."""
    message = MESSAGES.get(card.status)
    if ctx is None:
        return card.model_copy(update={"message": message})
    info = policy.get_model(ctx.manifest)
    locale = info.tenant.locale
    texts = with_texts(info, card, shaped)
    update: dict = {"message": message, **{name: getattr(texts, name)
                                           for name in ("kpi_cards", "charts", "tables", "overflow_tables")}}
    irs = [r.ir for r in runs if r.ir is not None]
    how = card.how_made
    if how is not None:
        update["definitions"] = [Definition(name=display_name(info, member), text=text)
                                 for member, text in disclosures.public_definitions(how).items()]
        said = disclosures.shown(how)
        update["rules"] = list(dict.fromkeys([*card.rules, *(t for t in said if t.startswith(RULE_PREFIX))]))
        update["notes"] = list(dict.fromkeys([*(t for t in said if not t.startswith(RULE_PREFIX)), *card.notes]))
        as_of = [d for d in how.data_as_of.values() if d is not None]
        if how.stale and as_of:
            update["stale_text"] = STALE.format(date=fmt.local_date(min(as_of).date(), locale))
        ext = info.views[irs[0].view].ext if irs and irs[0].view in info.views else None
        chips = [*(fmt.localize_dates(f, locale) for f in how.filters_applied), *_periods(runs, shaped, locale)]
        update["scope_chips"] = card.scope_chips or chips
        update["scope_line"] = card.scope_line \
            or SEPARATOR.join([*([ext.label] if ext is not None and ext.label else []), *chips]) or None
    update["follow_ups"] = list(dict.fromkeys([*card.follow_ups, *_chips(info, ctx.user, card, runs, shaped)]))
    first = next(iter([*update["kpi_cards"], *update["charts"], *update["tables"]]), None)
    if not card.headline and card.status in ("ok", "partial") and first is not None:
        update["headline"] = first.title
    return card.model_copy(update=update)


def stamp(response: TurnResponse, conversation_id: str, now: datetime, planned: Mapping) -> TurnResponse:
    """The fields of the turn (5.1.2). `planned`: card id -> the plan that a later run would use, with its dates as
    planned: exact dates give the mark "Fixed dates" (SAV-5)."""
    def card(c: AnswerCard) -> AnswerCard:
        plan = planned.get(c.sub_question_id)
        fixed = plan is not None and any(t is not None and t.kind == "absolute" for ir in plan.query_plans
                                         for t in (ir.time, *((ir.compare.period_a, ir.compare.period_b)
                                                              if ir.compare else ())))
        expires = now + timedelta(minutes=LIMITS.clarify_ttl_minutes) if c.clarify_state_id else None
        return c.model_copy(update={"fixed_period": fixed, "clarify_expires_at": expires})

    return response.model_copy(update={"conversation_id": conversation_id, "created_at": now,
                                       "answers": [card(c) for c in response.answers]})
