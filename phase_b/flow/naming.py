"""One place for every shown name (v1.1 NAM-1 to NAM-6, CUR-6).

A member id ("<dataset>.<name>", "view:<name>") is an internal key; users see its display name. `info` is a
policy.ModelInfo. Only members the user may see reach these functions from the callers (NAM-6).
A leaf module: it imports only contracts at import time (engine/unit_guard and flow/steps use it)."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.contracts.run import QueryRun

_SAME_UNIT_OPS = frozenset({"diff", "abs_diff", "sum"})
_SIDE = re.compile(r"([a-z]):(.+)")                 # stitched column of a side: a letter per side, in side order
_BASELINE = "__baseline"
# an operator of a filter in words; "eq" and "in" need none
_OP_WORDS = {"eq": "", "in": "", "neq": "not", "not_in": "not", "gt": "more than", "gte": "at least",
             "lt": "less than", "lte": "at most", "between": "between", "contains": "contains",
             "is_null": "is empty", "is_not_null": "is not empty"}
_TOKEN = re.compile(r"[A-Za-z0-9_]+")


def _raw_name(member_id: str) -> str:
    return member_id.split(":", 1)[-1].split(".", 1)[-1]


def readable(raw: str) -> str:
    """"order_value" -> "Order value". Only the first letter changes case, so acronyms stay."""
    text = " ".join(raw.replace("_", " ").split())
    return text[:1].upper() + text[1:]


def _label(info, member_id: str) -> str | None:
    """The approved label of a member; None when it has none or it is just the raw name."""
    entry = info.field(member_id) or {}
    for key in ("label", "display_name"):
        value = str(entry.get(key) or "").strip()
        if value and value != _raw_name(member_id):
            return value
    return None


def display_name(info, member_id: str) -> str:
    """NAM-2: the approved label, else the raw name made readable. An area ("view:<name>") has its own label."""
    if member_id.startswith("view:"):
        view = info.views.get(_raw_name(member_id))
        if view is not None and view.ext.label:
            return view.ext.label
    return _label(info, member_id) or readable(_raw_name(member_id))


def filters_text(info, filters: Sequence[Filter]) -> str:
    """The filters of one side of a comparison, in display names; "all" without a filter."""
    texts = [" ".join(filter(None, (display_name(info, f.member), _OP_WORDS[f.op])))
             + (f": {', '.join(map(str, f.values))}" if f.values else "") for f in filters]
    return "; ".join(texts) or "all"


def unique_names(items: Sequence[tuple[str, str | None, str | None]]) -> list[str]:
    """(name, business line, further qualifier) -> names. NAM-4: two shown things with one name both get the
    business line; when that is still not enough, the qualifier too."""
    out = [name for name, _, _ in items]
    for part in (1, 2):
        count = Counter(out)
        out = [f"{name} ({readable(item[part].replace('.', ' '))})" if count[name] > 1 and item[part] else name
               for name, item in zip(out, items)]
    return out


def member_names(info, member_ids: Sequence[str], views: dict[str, list[str]]) -> dict[str, str]:
    """Names of a list shown together. `views`: the user's views of each member (policy.member_views)."""
    ids = list(dict.fromkeys(member_ids))
    return dict(zip(ids, unique_names([(display_name(info, m), (views.get(m) or [None])[0], m) for m in ids])))


@dataclass(frozen=True)
class ColumnInfo:
    key: str
    member_id: str | None
    name: str
    unit: str | None
    kind: Literal["measure", "dimension", "time", "derived"]
    side: str | None
    period: tuple[date, date] | None
    baseline: bool = False              # the side that the ops of a joined run compare with


def split_side(key: str) -> tuple[str | None, str]:
    """"a:<member>" -> ("a", "<member>"); a key without a side letter -> (None, key)."""
    side = _SIDE.fullmatch(key)
    return (side[1], side[2]) if side else (None, key)


def with_period(ir: IRv1, resolved) -> IRv1:
    """A copy of `ir` with the dates B6 resolved (period_b: the baseline), for describe_columns. Never executed."""
    time = getattr(resolved, "time", None)
    if time is not None and time.start is not None and time.end is not None:
        dim = ir.time.time_dim if ir.time is not None else None
        ir = ir.model_copy(update={"time": TimeRange(kind="absolute", start=time.start, end=time.end, time_dim=dim)})
    previous = getattr(getattr(resolved, "compare", None), "previous", None)
    if previous is not None and ir.compare is not None:
        own = ir.compare.period_b.time_dim if ir.compare.period_b is not None else None
        base = TimeRange(kind="absolute", start=previous[0], end=previous[1], time_dim=own)
        ir = ir.model_copy(update={"compare": ir.compare.model_copy(update={"period_b": base})})
    return ir


def row_unit_columns(columns: list[ColumnInfo], measure: str, unit: str | None) -> list[ColumnInfo]:
    """CUR-6: `unit` (ShapedRun.unit, which may come from the rows of the currency guard; None: no common one)
    wins over the model's unit for the columns that hold amounts of `measure` (on every side: the unit guard lets one
    measure on two sides have only one currency)."""
    keys = {measure, f"{measure}{_BASELINE}", *(f"{op}:{measure}" for op in _SAME_UNIT_OPS)}
    return [replace(c, unit=unit) if split_side(c.key)[1] in keys else c for c in columns]


def fixed_unit(info, measure: str | None) -> str | None:
    """CUR-6: a measure with a guard column has no fixed unit; only its rows say it."""
    ext = info.metric_ext(measure) if measure else None
    if ext is None or ext.currency_column or ext.unit_column:
        return None
    return ext.unit


def _period(time: TimeRange | None) -> tuple[date, date] | None:
    return (time.start, time.end) if time is not None and time.kind == "absolute" else None


def _side_text(info, ir: IRv1, baseline: bool) -> str:
    """CMP-9: which side of the comparison of one query plan a column holds; "" when its dates are not resolved."""
    from phase_b.flow.b10_shape import period_text

    c = ir.compare
    if c is None:
        return ""
    if c.kind == "segments":
        return filters_text(info, c.filter_right if baseline else c.filter_left)
    time = c.period_b if baseline else ir.time
    return period_text(_period(time)) if time is not None and time.kind != "relative" else ""


def _column(info, irs: list[IRv1], key: str) -> tuple[ColumnInfo, str | None]:
    """One column (its name not yet made unique) and the view it belongs to."""
    from phase_b.flow.b10_shape import TIME_KEY

    two = len(irs) > 1
    side = _SIDE.fullmatch(key)
    if side and ord(side[1]) - ord("a") < len(irs):
        ir, member = irs[ord(side[1]) - ord("a")], side[2]
    else:
        member = key
        ir = None

    def made(member_id, name, unit, kind, of: IRv1 | None, *, baseline=False):
        line = of or irs[0]
        time = (line.compare.period_b if line.compare else None) if baseline else line.time
        return ColumnInfo(key, member_id, name, unit, kind, line.view if two and of is not None else None,
                          _period(time)), line.view

    def owner(mid: str) -> IRv1 | None:
        return ir or next((i for i in irs if mid in i.measures), None)

    baseline_text = ""
    if member.endswith(_BASELINE):
        of = owner(member.removesuffix(_BASELINE)) or irs[0]
        baseline_text = ", ".join(filter(None, ("baseline", _side_text(info, of, True))))
    if member.removesuffix(_BASELINE) == TIME_KEY:          # a trend of two periods has the dates of both (CMP-9)
        own = irs[0].compare.period_b if baseline_text and irs[0].compare else None
        dim = next((t.time_dim for t in (own, irs[0].time) if t is not None and t.time_dim), None) \
            or info.views[irs[0].view].ext.default_time_dim
        name = display_name(info, dim) + (f" ({baseline_text})" if baseline_text else "")
        column, view = made(dim, name, None, "time", None, baseline=bool(baseline_text))
        return replace(column, baseline=bool(baseline_text)), view
    if baseline_text:
        mid = member.removesuffix(_BASELINE)
        return made(mid, f"{display_name(info, mid)} ({baseline_text})", fixed_unit(info, mid), "derived", owner(mid),
                    baseline=True)
    op, sep, mid = member.partition(":")
    if sep:
        return made(mid, f"{display_name(info, mid)} ({readable(op).lower()})",
                    fixed_unit(info, mid) if op in _SAME_UNIT_OPS else None, "derived", owner(mid))
    kind = info.kinds.get(member)
    if kind == "measure":
        text = "" if side else _side_text(info, owner(member) or irs[0], False)
        return made(member, display_name(info, member) + (f" ({text})" if text else ""), fixed_unit(info, member),
                    "measure", owner(member))
    if kind is not None or info.is_field(member):
        return made(member, display_name(info, member), None,
                    "time" if kind == "time_dimension" else "dimension", ir)
    base, _, grain = member.rpartition(".")                 # a stitched time key: "<dataset>.<name>.<grain>"
    if info.kinds.get(base) == "time_dimension":
        return made(base, f"{display_name(info, base)} ({grain})", None, "time", ir)
    if member.startswith("in_") and len(member) == 4 and ord(member[3]) - ord("a") < len(irs):
        of = irs[ord(member[3]) - ord("a")]
        where = f"in {display_name(info, 'view:' + of.view)}" if len({i.view for i in irs}) == len(irs) else f"on side {member[3]}"
        return made(None, f"Present {where}", None, "derived", of)
    unit = fixed_unit(info, irs[0].measures[0]) if member in _SAME_UNIT_OPS else None
    return made(None, readable(member), unit, "derived", None)


def describe_columns(info, run: QueryRun, columns: list[str], irs: list[IRv1]) -> list[ColumnInfo]:
    """NAM-3: name, unit, kind, side and period of each result column. `irs`: the IR of each side, in side order.
    One measure on several sides with different periods: the name says the period (and the business line, if it
    differs too)."""
    from phase_b.flow.b10_shape import period_text

    irs = list(irs) or ([run.ir] if run.ir is not None else [])
    if not irs:
        return []
    found = [_column(info, irs, key) for key in columns]
    of_member: dict[str | None, set] = {}
    for c, view in found:
        if split_side(c.key)[0]:
            of_member.setdefault(c.member_id, set()).add((view, c.period))
    for n, (c, view) in enumerate(found):
        views, periods = (set(x) for x in zip(*of_member.get(c.member_id, {(view, c.period)})))
        if split_side(c.key)[0] and len(periods) > 1:
            line = f" ({display_name(info, 'view:' + view)})" if len(views) > 1 else ""
            found[n] = (replace(c, name=f"{c.name}{line} ({period_text(c.period)})"), view)
    names = unique_names([(c.name, view, f"side {c.key[0]}" if _SIDE.fullmatch(c.key) else c.member_id)
                          for c, view in found])
    return [replace(c, name=name) for (c, _), name in zip(found, names)]


def _looks_like_code(name: str) -> bool:
    """A name a person would not write in a sentence. A column called "area" is a normal word, not a finding."""
    mixed = name[1:] != name[1:].lower() and name != name.upper()
    return "_" in name or any(c.isdigit() for c in name) or mixed


def wording_warnings(info) -> list[tuple[str, str]]:
    """NAM-2, NAM-5: (member id, warning code) for the publish report, from the model's own names only."""
    model = info._m
    names = set(model.ds) | {info.table(d).rsplit(".", 1)[-1].strip('"[]') for d in model.ds}
    for mid, entry in {**model.fields, **model.metrics}.items():
        names.add(_raw_name(mid))
        sql = entry["expression"]["sql"].strip()
        if mid in model.fields and _TOKEN.fullmatch(sql):
            names.add(sql)
    codes = {n.casefold() for n in names if _looks_like_code(n)}

    def internal(text: str) -> bool:
        return any(t.casefold() in codes for t in _TOKEN.findall(text))

    out: list[tuple[str, str]] = []
    for mid in dict.fromkeys(m for v in info.views for m in info.view_members(v)):
        entry = info.field(mid) or {}
        meaning = str(entry.get("description") or "").strip()
        if _label(info, mid) is None:
            out.append((mid, "member_without_label"))
        if internal(f"{entry.get('label') or ''} {entry.get('display_name') or ''}"):
            out.append((mid, "label_has_internal_name"))
        if internal(meaning):
            out.append((mid, "meaning_has_internal_name"))
        if not meaning and info.kinds.get(mid) == "measure":
            out.append((mid, "measure_without_meaning"))
    return out
