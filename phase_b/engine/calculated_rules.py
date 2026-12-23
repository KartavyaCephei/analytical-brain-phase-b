"""Business rules that calculate (onboarding item 19, spec block D, D.3): "active customers" = at least 3 orders per month.

Cube only COMPILES. A question with a rule becomes TWO ordinary Cube queries, each with its own rights filter:
- the rule query: entity, period, measure of the rule; only the fixed filters of the area (RUL-2, RUL-3, RUL-25);
- the question query: entity, period, splits and measures of the question, with the filters of the question (RUL-26).
`build` puts both texts, unchanged, in the CTEs of an outer query written here (SEC-1). It keeps the entities for which the
rule holds in their period, and then counts them or adds their values. `check_policy_sql` runs on the final text (engine.py).

Fail closed: `prepare` refuses, with a code of the spec, each measure, period and entity whose number is not proved to be
right. A Cube query cut at LIMITS.rule_inner_cap gives no number: the row counts of both come back in hidden columns, also
when no group is left (RUL-29), and `read` removes them.

An entity that is personal data (RUL-23) is read by the key of the person, inside the statement only: a count of such
people goes through personal_rows.finish, a list needs a masked split, and the key is no column of the answer.

Texts for the user name the rule only after `hidden` said that the user may see it (SHR-5)."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Sequence

import sqlglot

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.engine import capabilities, personal_rows, unit_guard
from phase_b.engine.base import RuleMeta, RuleNote, Status
from phase_b.engine.bucket_position import align_range, bucket_calendar
from phase_b.engine.calc import _bucket_start, _next_bucket
from phase_b.engine.cube import translate
from phase_b.engine.semi_additive import _COMPARE, _GUARD_AGG, _ir_id, _member
from phase_b.engine.semi_additive import _q as _quote
from phase_b.flow.naming import display_name
from phase_b.index import policy
from phase_b.s1 import measure_shapes, rule_checks
from phase_b.s1.item_checks import _word

_NOT_BUILT = "rule_sql_not_built"                   # Cube's text has not the expected form: status error
_TO_ONE = ("ManyToOne", "OneToOne")


class RuleRefusal(Exception):
    """`text`: the full text for the user."""

    def __init__(self, status: Status, code: str, text: str | None = None):
        super().__init__(code)
        self.status, self.code, self.text = status, code, text


@dataclass(frozen=True)
class Plan:
    rule_ir: IRv1
    ask_ir: IRv1
    rule_guard: unit_guard.GuardPlan | None
    entity: str                             # Cube members
    rule_time: str
    ask_time: str
    rule_measure: str
    condition: str                          # SQL operator between the value of an entity and the value of the rule
    value: str
    dimensions: tuple[str, ...]             # IR ids, as asked
    splits: tuple[str, ...]                 # and their Cube members
    trend: bool
    counted: frozenset[str]                 # measures that count the entity; the others are added
    zero: frozenset[str]                    # counts: a total over nobody is 0
    order_by: tuple[tuple[str, str], ...]
    limit: int | None
    having: tuple[tuple[str, str, str], ...]
    entity_name: str
    notes: tuple[RuleNote, ...]
    person: str | None = None               # the entity (IR id) when it is personal data
    people: personal_rows.RowPlan | None = None     # what `execute` must protect in the rows


# ================================================================ the rules of a model, and who may see them
def find(info: policy.ModelInfo, name: str):
    """SHR-6: without case and repeated spaces. None: there is no such rule."""
    return next((r for r in info.rules if _word(r.name) == _word(name)), None)


def members(info: policy.ModelInfo, rule, view: str | None = None) -> list[str]:
    """Every member that a rule names (SHR-4): entity, measure, and the date it is calculated by: the declared one, else the
    default date of the area `view`."""
    day = info.metric_ext(rule.measure).date
    if day is None and view in info.views:
        day = info.views[view].ext.default_time_dim
    return [rule.entity, rule.measure, *([day] if day is not None else [])]


def hidden(info: policy.ModelInfo, user, ids: Sequence[str | None]) -> bool:
    """True when this user may not see one of the members (None: a member that does not exist)."""
    allowed = policy.allowed_members(info, user)
    return any(x not in allowed or (info.dim_ext.get(x) is not None and info.dim_ext[x].pii == "hide") for x in ids)


def visible(info: policy.ModelInfo, user) -> list[tuple[object, list[str]]]:
    """(rule, areas where this user may use it) for the AI context."""
    if not info.rules:
        return []
    seen, out = policy.member_views(info, user), []
    for rule in info.rules:
        areas = [v for v in info.views if not hidden(info, user, members(info, rule, v))
                 and all(v in seen.get(x, []) for x in members(info, rule, v))]
        if areas:
            out.append((rule, areas))
    return out


# ================================================================ the period
def complete_periods(start: date, end: date, grain: str, cal, today: date) -> tuple[date, date] | None:
    """RUL-10, RUL-11: the part of [start, end) made of whole periods that are over. None: there is none. `cal`: the
    calendar of the buckets (bucket_calendar)."""
    def begin(day: date) -> date:
        return _bucket_start(day, grain, cal.week_start, cal.fiscal_year_start_month)

    first = begin(start)
    first = first if first == start else _next_bucket(first, grain)
    last = begin(min(end, today))
    return (first, last) if first < last else None


def _period(ir: IRv1, info: policy.ModelInfo, rule, user, today: date | None) -> tuple[TimeRange, bool]:
    """(the complete periods of the question, one of them was left out). The dates are those of the translation."""
    from phase_b.flow import b6_resolve

    def refuse() -> RuleRefusal:
        return RuleRefusal("not_covered", "rule_period_not_complete",
                           capabilities.user_text("rule_period_not_complete", rule=rule.name, period=rule.per))

    ext, tenant = info.views[ir.view].ext, info.tenant
    time = ir.time or b6_resolve.dates_of_filters(ir, ext) or ext.default_time_range
    if time is None or ir.time_grain not in (None, rule.per):
        raise refuse()
    if today is None:
        today = b6_resolve.local_today(translate.datetime.now(translate.ZoneInfo("UTC")), b6_resolve.effective_timezone(
            ext.timezone, user.timezone, tenant.calendar.timezone))
    try:
        found = translate.resolve_range(align_range(time, ir, tenant.calendar, asked=ir.time is not None), tenant, today)
    except ValueError:
        raise RuleRefusal("error", "incompatible_grain") from None
    except translate.TranslateError as e:
        raise RuleRefusal("error", e.code) from None
    if found is None:
        raise refuse()
    asked = found[0], found[1] + timedelta(days=1)
    cal = bucket_calendar(ir.model_copy(update={"time_grain": rule.per}), tenant.calendar)
    whole = complete_periods(*asked, rule.per, cal, today)
    if whole is None or (ir.time_grain is None and (whole != asked or _next_bucket(asked[0], rule.per) != asked[1])):
        raise refuse()
    return TimeRange(kind="absolute", start=whole[0], end=whole[1], time_dim=time.time_dim), whole != asked


# ================================================================ the measures
def _belongs_to_one_entity(info: policy.ModelInfo, measure: str, entity: str) -> bool:
    """A row behind the measure has at most one entity, so the values of the entities may be added."""
    target, todo, seen = entity.split(".", 1)[0], [measure.split(".", 1)[0]], set()
    while todo:
        ds = todo.pop()
        if ds == target:
            return True
        if ds not in seen:
            seen.add(ds)
            todo += [r["to"] for r in info._m.doc.get("relationships", [])
                     if r["from"] == ds and r.get("cardinality", "ManyToOne") in _TO_ONE]
    return False


def _counted(ir: IRv1, info: policy.ModelInfo, rule, dialect: str) -> frozenset[str]:
    """RUL-15, RUL-16: the measures of the question that count the entity. Refused: one that is not such a count and whose
    values cannot be added."""
    entity = info.personal.person_key(rule.entity) if info.personal.protected(rule.entity) else None
    dataset, entity_sql = rule.entity.split(".", 1)[0], info.field(entity or rule.entity)["expression"]["sql"]

    def counts(mid: str) -> bool:
        return mid.split(".", 1)[0] == dataset and rule_checks.counts(
            info.field(mid)["expression"]["sql"], info.metric_ext(mid), entity_sql, dialect)

    out = set()
    for mid in ir.measures:
        ext = info.metric_ext(mid)
        if ext is None:
            continue                                                    # the translation refuses it: schema_drift
        if counts(mid):
            out.add(mid)
        elif not (rule_checks.adds_up(info.field(mid)["expression"]["sql"], ext)
                  and _belongs_to_one_entity(info, mid, rule.entity)):
            distinct = capabilities.measure_type(info, mid, dialect) == "distinct"
            missing = distinct and not any(counts(x) for x in info.views[ir.view].measures)
            code = "rule_count_measure_missing" if missing else "rule_measure_not_counted"
            raise RuleRefusal("not_covered", code, capabilities.user_text(code, rule=rule.name))
    return frozenset(out)


# ================================================================ the texts
def _notes(ir: IRv1, info: policy.ModelInfo, rule, keep: str, counted: frozenset[str], cut: bool) -> tuple[RuleNote, ...]:
    """RUL-T1, T3, T4, T5. T2 depends on the rows: `read`."""
    entity = display_name(info, rule.entity)
    limit = (f"at {'least' if rule.op == 'gte' else 'most'} {_number(rule.value)} {display_name(info, rule.measure)} per "
             f"{rule.per}. The rule uses all rows of the period, before the filters of the question.")
    out = [f"{rule.name}: {limit}" if keep == "yes" else f"Not {rule.name}. The rule is: {limit}"]
    if rule.op == "lte" or keep == "no":
        out.append(f"{entity} without any matching row in the period are not in this result.")
    if cut:
        out.append("Only complete periods are shown.")
    if counted and ir.dimensions and rule.entity not in ir.dimensions:
        out.append(f"One {entity} can be in several groups, so the groups may add up to more than the total.")
    return tuple(map(RuleNote, out))


def _number(value: float) -> str:
    return f"{Decimal(repr(value)).normalize():f}"


# ================================================================ the two queries
def _people(info: policy.ModelInfo, ir: IRv1, rule, people: personal_rows.RowPlan | None, counted: frozenset[str]
            ) -> personal_rows.RowPlan | None:
    """RUL-23: what must be protected in the rows. A count of the entity is a count of people."""
    p = info.personal
    if any(p.protected(d) and p.kind(d) != "mask" for d in ir.dimensions):
        raise RuleRefusal("not_covered", capabilities.COUNT_ONLY, capabilities.SENTENCES[capabilities.COUNT_ONLY])
    if people is not None and people.calculated:                        # its hidden counts are no columns here
        code = "rule_measure_not_counted"
        raise RuleRefusal("not_covered", code, capabilities.user_text(code, rule=rule.name))
    if not p.protected(rule.entity) or not counted or p.smallest_group <= 1:
        return people
    people = people or personal_rows.RowPlan(p.smallest_group)
    return replace(people, counts=tuple(dict.fromkeys([*people.counts, *(m for m in ir.measures if m in counted)])))


def _split(info: policy.ModelInfo, view: str, mid: str) -> str:
    """The Cube member of a split: the key of the person for personal data."""
    return translate.person_member(info, view, mid) if info.personal.protected(mid) else _member(view, mid)


def prepare(ir: IRv1, manifest: dict, user, *, today: date | None, dialect: str,
            people: personal_rows.RowPlan | None = None) -> Plan:
    """The two plain questions and what `build` needs. The caller has asked deferred.single_view_code: one rule, no share,
    no comparison."""
    info, use = policy.get_model(manifest), ir.rules[0]
    rule = find(info, use.name)
    if ir.view not in info.views:
        raise RuleRefusal("schema_drift", "schema_drift")
    if rule is None or hidden(info, user, members(info, rule, ir.view)):
        raise RuleRefusal("not_covered", "deferred_feature", capabilities.SENTENCES["deferred_feature"])
    measure_ext = info.metric_ext(rule.measure)
    if info.dim_ext.get(rule.entity) is None or rule.kind not in ("classification", "threshold") or rule.per == "none" \
            or not rule_checks.value_supported(rule) \
            or not rule_checks.measure_supported(info.field(rule.measure)["expression"]["sql"], measure_ext, dialect):
        code = capabilities.RULE_NOT_SUPPORTED
        raise RuleRefusal("not_covered", code, capabilities.SENTENCES[code])
    if not {*members(info, rule, ir.view)} <= {*info.view_members(ir.view)}:
        raise RuleRefusal("not_covered", "rule_not_in_area", capabilities.user_text("rule_not_in_area", rule=rule.name))
    protected = info.personal.protected(rule.entity)
    try:
        members_of = {x: _split(info, ir.view, x) for x in (rule.entity, *ir.dimensions)}
    except translate.UnsupportedMember as e:                            # no key: people with one name would be one
        raise RuleRefusal("not_covered", e.code, capabilities.SENTENCES[e.code]) from None
    counted = _counted(ir, info, rule, dialect)
    people = _people(info, ir, rule, people, counted)
    time, cut = _period(ir, info, rule, user, today)
    default_day = info.views[ir.view].ext.default_time_dim
    base = IRv1(view=ir.view, measures=[rule.measure], dimensions=[rule.entity], time_grain=rule.per,
                time_grain_calendar=ir.time_grain_calendar, time=time.model_copy(update={"time_dim": measure_ext.date}))
    ask = base.model_copy(update={"measures": ir.measures, "time": time, "filters": ir.filters,
                                  "dimensions": list(dict.fromkeys([rule.entity, *ir.dimensions]))})
    guards = unit_guard.columns_of(info, [rule.measure])
    condition = {("gte", "yes"): ">=", ("gte", "no"): "<", ("lte", "yes"): "<=", ("lte", "no"): ">"}[rule.op, use.keep]
    return Plan(
        rule_ir=base, ask_ir=ask, rule_guard=unit_guard.GuardPlan(guards, True) if guards else None,
        entity=members_of[rule.entity], rule_time=_member(ir.view, measure_ext.date or default_day),
        ask_time=_member(ir.view, time.time_dim or default_day), rule_measure=_member(ir.view, rule.measure),
        condition=condition, value=_number(rule.value),
        dimensions=tuple(ir.dimensions), trend=ir.time_grain is not None, counted=counted,
        zero=frozenset(m for m in ir.measures if (ext := info.metric_ext(m)) is not None
                       and rule_checks.is_count(info.field(m)["expression"]["sql"], ext, dialect)),
        order_by=tuple((m, d) for m, d in ir.order_by if "." in m), limit=ir.limit,
        having=tuple((h.measure, op, number) for h in ir.having for op, number in translate.group_conditions(h, whole=False)),
        entity_name=display_name(info, rule.entity), notes=_notes(ir, info, rule, use.keep, counted, cut),
        person=rule.entity if protected else None, people=people,
        splits=tuple(members_of[d] for d in ir.dimensions))


# ================================================================ the outer query
def _body(compiled, dialect: str) -> tuple[str, list[tuple[str, str]]]:
    """(Cube's text as a CTE body, (alias, Cube member) of each column). A form that cannot stand in a CTE is refused."""
    body = compiled.sql.strip().rstrip(";").rstrip()
    try:
        tree = sqlglot.parse_one(re.sub(r"\$\d+" if dialect == "postgres" else r"@_\d+", "NULL", body), read=dialect)
    except sqlglot.errors.SqlglotError:
        raise RuleRefusal("error", _NOT_BUILT) from None
    if any(tree.args.get(k) is not None for k in ("with_", "with", "order")):       # RUL-27
        raise RuleRefusal("error", _NOT_BUILT)
    return body, [(s.alias_or_name, compiled.alias_to_member.get(s.alias_or_name, s.alias_or_name)) for s in tree.selects]


def _one(columns: list[tuple[str, str]], member: str, *, bucket: bool = False) -> str:
    """The alias of the one column of this member (`bucket`: of its time buckets)."""
    found = [a for a, m in columns if (m.startswith(member + ".") if bucket else m == member)]
    if len(found) != 1:
        raise RuleRefusal("error", _NOT_BUILT)
    return found[0]


def build(rule_part, ask_part, dialect: str, plan: Plan, guard: unit_guard.GuardPlan | None
          ) -> tuple[str, list, tuple[str, ...], RuleMeta]:
    """(final text in Cube's form of the parameters, parameters, IR id of each column that stays, RuleMeta). Parameters
    (RUL-28): the rule query, the question query, the value of the rule, the numbers of the group filters."""
    from phase_b.engine.crossview import _renumber              # local: crossview imports the engine

    def q(name: str) -> str:
        return _quote(name, dialect)

    def number(n: int) -> str:
        return f"CAST(@_{n} AS DECIMAL(38, 10))" if dialect == "tsql" else f"CAST(${n} AS numeric)"

    rule_sql, rule_cols = _body(rule_part, dialect)
    ask_sql, ask_cols = _body(ask_part, dialect)
    try:
        ask_sql = _renumber(ask_sql, len(ask_part.params), len(rule_part.params), dialect)
    except ValueError:
        raise RuleRefusal("error", _NOT_BUILT) from None
    params = [*rule_part.params, *ask_part.params, plan.value, *(n for *_, n in plan.having)]
    first = len(rule_part.params) + len(ask_part.params) + 1            # the number of the value of the rule
    r_ent, r_per = q(_one(rule_cols, plan.entity)), q(_one(rule_cols, plan.rule_time, bucket=True))
    r_val = q(_one(rule_cols, plan.rule_measure))
    a_ent, a_per = q(_one(ask_cols, plan.entity)), _one(ask_cols, plan.ask_time, bucket=True)

    # ---- the columns of the result
    grouped = bool(plan.dimensions) or plan.trend
    view, alias = plan.ask_ir.view, {}                                  # IR id -> alias
    groups = [_one(ask_cols, x) for x in plan.splits]
    alias.update(zip(plan.dimensions, groups))
    masks = plan.people.masks if plan.people is not None else ()
    keys = {d: key for d, key, _ in masks}
    ids = [keys.get(d, d) for d in plan.dimensions]
    if plan.trend:
        day = _ir_id(plan.ask_time + ".x")
        groups.append(a_per)
        alias[day] = a_per
        ids.append(day)
    values: dict[str, str] = {}
    for m in plan.ask_ir.measures:
        alias[m] = _one(ask_cols, _member(view, m))
        value = f"COUNT(DISTINCT {a_ent})" if m in plan.counted else f"SUM({q(alias[m])})"
        values[m] = value if grouped or m not in plan.zero or m in plan.counted else f"COALESCE({value}, 0)"
    select = [q(g) for g in groups] + [f"{v} AS {q(alias[m])}" for m, v in values.items()]
    ids += values
    shown = groups + [alias[m] for m in values]
    for d, _, mask in masks:                                            # the masked text of one person
        name = _one(ask_cols, f"{view}.{personal_rows.mask_name(*d.split('.', 1))}")
        select.append(f"MIN({q(name)}) AS {q(name)}")
        shown.append(name)
        ids.append(mask)
    for g in guard.columns if guard is not None else ():                # over the kept rows only (RUL-26)
        for part, gid in zip(unit_guard.PARTS, g.ids()):
            name = _one(ask_cols, f"{view}.{unit_guard.view_name(g.dataset, g.column, part)}")
            select.append(f"{_GUARD_AGG[part]}({q(name)}) AS {q(name)}")
            shown.append(name)
            ids.append(gid)

    # ---- the sizes and the guard of the rule: one row, also when no group is left
    size = [("cr__rule_n", "SELECT COUNT(*) FROM cr__rule"), ("cr__ask_n", "SELECT COUNT(*) FROM cr__ask"),
            ("cr__blank_n", f"SELECT COUNT(*) FROM cr__ask WHERE {a_ent} IS NULL")]
    guards = plan.rule_guard.columns if plan.rule_guard is not None else ()
    for i, g in enumerate(guards):
        for part in unit_guard.PARTS:
            name = _one(rule_cols, f"{view}.{unit_guard.view_name(g.dataset, g.column, part)}")
            size.append((f"cr__guard{i}_{part}",
                         f"SELECT {_GUARD_AGG[part]}({q(name)}) FROM cr__rule WHERE {r_ent} IS NOT NULL"))

    # ---- groups, group filters, order, limit (RUL-20): on the final numbers
    group_sql = f" GROUP BY {', '.join(q(g) for g in groups)}" if groups else ""
    conditions = []
    for n, (m, op, _) in enumerate(plan.having, first + 1):
        cond = f"{values[m]} {_COMPARE[op]} {number(n)}"
        conditions.append(f"({cond} OR {values[m]} IS NULL)" if op == "neq" else cond)
    if conditions:
        group_sql += f" HAVING {' AND '.join(conditions)}"
    order = [(alias[m], d) for m, d in plan.order_by if m in alias]
    if not order and plan.trend:
        order = [(a_per, "asc")]
    elif not order and grouped:
        order = [(alias[plan.ask_ir.measures[0]], "desc")]              # Cube's default order
    down = "DESC" if dialect == "tsql" else "DESC NULLS LAST"           # Postgres puts blanks first

    def order_sql(prefix: str) -> str:
        parts = [f"{prefix}{q(a)} {down if d == 'desc' else 'ASC'}" for a, d in order]
        return f" ORDER BY {', '.join(parts)}" if parts else ""

    top = limit = ""
    if plan.limit is not None:
        limit = order_sql("")
        if dialect == "tsql":
            top = f"TOP ({int(plan.limit)}) "
        else:
            limit += f" LIMIT {int(plan.limit)}"
    sql = (
        f"WITH cr__rule AS ({rule_sql}), cr__ask AS ({ask_sql}), "
        f"cr__size AS (SELECT {', '.join(f'({text}) AS {q(name)}' for name, text in size)}), "
        f"cr__kept AS (SELECT a.* FROM cr__ask AS a "
        f"LEFT JOIN cr__rule AS r ON r.{r_ent} = a.{a_ent} AND r.{r_per} = a.{q(a_per)} "
        f"WHERE a.{a_ent} IS NOT NULL AND COALESCE(r.{r_val}, 0) {plan.condition} {number(first)}), "
        f"cr__out AS (SELECT {top}{', '.join(select)}, 1 AS {q('cr__hit')} FROM cr__kept{group_sql}{limit}) "
        f"SELECT {', '.join(f'o.{q(a)}' for a in [*shown, 'cr__hit'])}, {', '.join(f's.{q(name)}' for name, _ in size)} "
        f"FROM cr__size AS s LEFT JOIN cr__out AS o ON 1 = 1{order_sql('o.')}")
    return sql, params, tuple(ids), RuleMeta(LIMITS.rule_inner_cap, len(ids), plan.entity_name, plan.notes,
                                             tuple(g.kind for g in guards))


def read(meta: RuleMeta, rows: Sequence[tuple]) -> tuple[list[tuple], list[RuleNote]]:
    """The rows without the hidden columns and the marker row, and the texts for the card. RuleRefusal: no number."""
    if not rows:
        raise RuleRefusal("error", _NOT_BUILT)                          # the row with the sizes always comes back
    hit, rule_n, ask_n, blank_n, *guard = rows[0][meta.width:]
    if max(rule_n, ask_n) >= meta.cap:
        raise RuleRefusal("not_covered", "rule_too_many_rows",
                          capabilities.user_text("rule_too_many_rows", entity=meta.entity))
    for i, kind in enumerate(meta.guards):
        low, high, blanks = guard[3 * i:3 * i + 3]
        code = unit_guard.check_rows(kind, [unit_guard.GuardValue(low, high, int(blanks or 0))], one_for_all=True).code
        if code is not None:
            raise RuleRefusal("not_covered", code, capabilities.SENTENCES[code])
    notes = list(meta.notes)
    if blank_n:                                                         # RUL-T2
        notes.insert(1, RuleNote(f"Rows without {meta.entity} are not counted."))
    return [tuple(r[:meta.width]) for r in rows if r[meta.width] is not None], notes
