"""Step 16: what a user may watch, and how a watch rule is shown and checked (spec block EF 6.2, DSH-9 to DSH-12).

`look` reads what the user may see now; every other function is pure on that answer. `visible` is the one place that
says whether a rule may be shown or run: the list, the check, create and change all use it (UI-9)."""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, localcontext

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.contracts.ui_pages import (WatchArea, WatchCheck, WatchMeasure, WatchOptions, WatchResult, WatchRule,
                                        WatchRuleBody, WatchScope)
from phase_b.db import connect
from phase_b.flow import naming
from phase_b.flow.facts import Fact
from phase_b.flow.text_repair import number_text
from phase_b.index import policy

log = logging.getLogger("phase_b.flow.watch")
DAYS = 30
PERIOD_TEXT = f"Last {DAYS} complete days"
# one sentence for hidden and for gone: the reply must not say which it is
NOT_AVAILABLE = "This rule is not available. You can delete it."
RUN_FAILED = "This rule could not be checked now."
_BAR = Decimal("1.1")                # the bar is this much longer than the larger of value and limit
_PERCENT = "pct"


@dataclass(frozen=True)
class Sight:
    """What one user may see now, of the model version of the request."""
    info: policy.ModelInfo
    members: dict[str, list[str]]          # member id -> areas in which the user sees it
    values: dict[str, list[str]]           # ranking dimension -> its stored values that the user sees

    def sees(self, area: str, member: str) -> bool:
        return area in self.members.get(member, [])

    def ranking(self, area: str) -> str | None:
        """The ranking dimension of the area, when the user may see it there."""
        view = self.info.views.get(area)
        dim = view.ext.page.ranking_dimension if view and view.ext.page else None
        return dim if dim and self.sees(area, dim) else None

    def scopes(self, area: str) -> list[str]:
        return self.values.get(self.ranking(area), [])

    def offered(self, area: str) -> list[str]:
        """The measures that a new or changed rule may use: main measure and default KPIs, each once."""
        view = self.info.views.get(area)
        if view is None:
            return []
        main = view.ext.page.main_measure if view.ext.page else None
        ids = dict.fromkeys([main, *view.ext.default_kpis])
        return [m for m in ids if m and self.info.is_metric(m) and self.sees(area, m)]


def look(conn, ctx) -> Sight:
    info = policy.get_model(ctx.manifest)
    members = policy.member_views(info, ctx.user)
    dims = sorted({v.ext.page.ranking_dimension for v in info.views.values()
                   if v.ext.page and v.ext.page.ranking_dimension in members})
    with connect.tenant_scope(conn, ctx.tenant_id):
        rows = conn.execute("SELECT dimension_id, value, policy_tags FROM phase_b.value_index "
                            "WHERE tenant_id = %s AND model_version = %s AND dimension_id = ANY(%s) ORDER BY value",
                            (ctx.tenant_id, ctx.model_version, dims)).fetchall()
    seen: dict[tuple[str, str], bool] = {}          # many values have the same tags: decide each tag set once
    values: dict[str, list[str]] = {}
    for dim, value, tags in rows:
        key = (dim, json.dumps(tags, sort_keys=True))
        if key not in seen:
            seen[key] = policy.value_visible(tags, info, ctx.user, dim)
        if seen[key]:
            values.setdefault(dim, []).append(value)
    return Sight(info, members, values)


def visible(sight: Sight, area: str, measure: str, scope_value: str | None) -> bool:
    """May the user see this rule? The area, the measure in it and the value must all still be there for this user."""
    return sight.sees(area, measure) and sight.info.is_metric(measure) and (
        scope_value is None or scope_value in sight.scopes(area))


def allowed(sight: Sight, body: WatchRuleBody) -> bool:
    """A new or changed rule: visible, and on an offered measure."""
    return body.measure in sight.offered(body.area) and visible(sight, body.area, body.measure, body.scope_value)


# ---------- texts ----------
def _locale(sight: Sight) -> LocaleConfig:
    return sight.info.tenant.locale


def _unit_label(unit: str | None) -> str:
    return "%" if unit == _PERCENT else unit or ""


def _from_typed(limit, unit: str | None) -> Decimal:
    """The typed limit on the scale of our values: a percentage is stored as a fraction (12 -> 0.12). The one place
    that converts, with Decimal only."""
    value = Decimal(str(limit))
    return value / 100 if unit == _PERCENT else value


def _text(value: Decimal, unit: str | None, locale: LocaleConfig, *, signed: bool = False) -> str:
    """The one way a number of the watchlist is written: in full, because a limit is what the user typed (95,250, never
    "95.25 K") and the value beside it must be as exact. The sign stands before the whole text ("-$5")."""
    with localcontext(prec=400):                    # any finite float fits
        text = number_text(Fact("watch", "value", abs(value), unit, "", (), None, None, "", None), locale, full=True)
    sign = "-" if value < 0 else "+" if signed and value > 0 else ""
    return sign + text


# ---------- replies ----------
def shown(sight: Sight, row: dict) -> WatchRule:
    """`row`: a stored rule. A rule that the user may not see has only its id and its two switches."""
    rule = {"rule_id": row["rule_id"], "above": row["above"], "enabled": row["enabled"]}
    hidden = dict.fromkeys(("area", "measure", "measure_label", "scope_value", "scope_label", "limit", "limit_text",
                            "unit_label"))
    if not visible(sight, row["area"], row["measure"], row["scope_value"]):
        return WatchRule(**rule, **hidden)
    unit = naming.fixed_unit(sight.info, row["measure"])
    scope = row["scope_value"]
    return WatchRule(**rule, area=row["area"], measure=row["measure"],
                     measure_label=naming.display_name(sight.info, row["measure"]), scope_value=scope,
                     scope_label="All" if scope is None else scope, limit=float(row["limit_value"]),
                     limit_text=_text(_from_typed(row["limit_value"], unit), unit, _locale(sight)),
                     unit_label=_unit_label(unit))


def options(sight: Sight) -> WatchOptions:
    measures, areas = [], []
    for area in sight.info.views:
        offered = sight.offered(area)
        if not offered:
            continue
        measures += [WatchMeasure(area=area, measure=m, label=naming.display_name(sight.info, m),
                                  unit_label=_unit_label(naming.fixed_unit(sight.info, m))) for m in offered]
        dim = sight.ranking(area)
        areas.append(WatchArea(area=area, scope_label=naming.display_name(sight.info, dim) if dim else None,
                               scopes=[WatchScope(value=v, label=v) for v in sight.scopes(area)]))
    return WatchOptions(measures=measures, areas=areas)


# ---------- check ----------
def plan_of(row: dict, ranking: str | None) -> PlannedSubQuestion:
    """One number: the measure over the last complete days, for the one value of the scope if the rule has one."""
    scope = row["scope_value"]
    ir = IRv1(view=row["area"], measures=[row["measure"]],
              filters=[] if scope is None else [Filter(member=ranking, op="eq", values=[scope])],
              time=TimeRange(kind="relative", unit="day", n=DAYS, anchor="completed"))
    return PlannedSubQuestion(sub_question_id="watch", question_span="watch", route="data", query_plans=[ir])


def _result(ctx, row: dict, run: Callable, sight: Sight) -> WatchResult:
    rule_id = row["rule_id"]
    if not visible(sight, row["area"], row["measure"], row["scope_value"]):
        return WatchResult(rule_id=rule_id, state="unavailable", message=NOT_AVAILABLE)
    if not row["enabled"]:
        return WatchResult(rule_id=rule_id, state="paused")
    try:
        number = run(ctx, plan_of(row, sight.ranking(row["area"])))
        value = None if number is None else Decimal(str(number))
    except Exception as e:                       # one failing rule must not stop the others (DSH-12)
        log.error("watch run failed: %s", type(e).__name__)      # class only: a message can hold a DSN or values
        return WatchResult(rule_id=rule_id, state="unavailable", message=RUN_FAILED)
    locale = _locale(sight)
    if value is None or not value.is_finite():
        return WatchResult(rule_id=rule_id, state="no_data", value_text=locale.null_display_label)
    unit = naming.fixed_unit(sight.info, row["measure"])
    limit = _from_typed(row["limit_value"], unit)
    triggered = value > limit if row["above"] else value < limit
    top = _BAR * max(value, limit)
    bar = value >= 0 and limit >= 0 and top > 0
    return WatchResult(
        rule_id=rule_id, state="triggered" if triggered else "within", value_text=_text(value, unit, locale),
        difference_text=_text(value - limit, "pp" if unit == _PERCENT else unit, locale, signed=True),
        value_position=float(value / top) if bar else None, limit_position=float(limit / top) if bar else None)


def check(ctx, rules: list[dict], run: Callable, sight: Sight) -> WatchCheck:
    """Run the rules one after the other; `run(ctx, plan) -> float | None`."""
    results = [_result(ctx, row, run, sight) for row in rules]
    return WatchCheck(period_text=PERIOD_TEXT, outside_count=sum(r.state == "triggered" for r in results),
                      rules=results)
