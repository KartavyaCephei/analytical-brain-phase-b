"""Load checks of the onboarding items (spec 3.3, CHK-1..20) and the publication blockers (3.4). `check_static` needs
no warehouse statement; `check_values` runs through the loader's runner. A refusal or a report line names fields and
counts, never a data value."""
from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from phase_b.contracts.s1_ext import Benchmark, RelationshipExt
from phase_b.s1 import benchmark_checks, measure_shapes, personal, rule_checks, value_meaning
from phase_b.s1.errors import LoaderRefusal

_UP, _DOWN = "up", "down"
_HIGHER = {True: _UP, False: _DOWN}
_DESIRED = {"increase": _UP, "decrease": _DOWN, "neutral": "neutral"}
_OSSIE = {"higher_is_better": _UP, "lower_is_better": _DOWN, "neutral": "neutral"}
_BUILT_RULES = ("classification", "threshold")


@dataclass
class Blocker:
    """A reason that stops the publication but not the load (PUB-1)."""
    code: str
    name: str


def _refuse(code: str, **detail) -> LoaderRefusal:
    return LoaderRefusal(code, detail)


def _word(text: str) -> str:
    return " ".join(text.split()).casefold()


def _is_time(m, mid: str) -> bool:
    ext = m.field_ext.get(mid)
    return ext is not None and (ext["time"] is not None
                                or bool((m.fields[mid].get("dimension") or {}).get("is_time")))


def _is_dimension(m, mid: str) -> bool:
    ext = m.field_ext.get(mid)
    return ext is not None and ext["dimension"] is not None and not _is_time(m, mid)


def _pii(m, mid: str) -> str:
    dim = m.field_ext[mid]["dimension"]
    return "allow" if dim is None else dim.pii


def _meanings(m) -> dict:
    """{dimension id: {business word: stored values}} of every column with value meanings."""
    return {mid: e["dimension"].dirty_value_map for mid, e in m.field_ext.items()
            if e["dimension"] is not None and e["dimension"].dirty_value_map}


def direction_conflict(metric: dict, ext) -> bool:
    """CHK-12: higher_is_better, desired_direction and the Ossie direction, where given, say the same."""
    ossie = (metric.get("extended_metadata") or {}).get("desired_direction")
    said = {_HIGHER.get(ext.higher_is_better), _DESIRED.get(ext.desired_direction), _OSSIE.get(ossie)}
    return len(said - {None}) > 1


# ================================================================ no warehouse
def _check_references(m) -> None:
    def need(ok: bool, **where) -> None:
        if not ok:
            raise _refuse("member_not_found", **where)

    rules = {r.name for r in m.rules}
    for term in m.glossary:
        for mid in term.linked:
            need(mid in m.fields or mid in m.metrics, glossary=term.term, member=mid)
    for level in m.levels:
        for mid in level.members:
            need(_is_dimension(m, mid), level=level.name, member=mid)
    for rule in m.rules:
        need(_is_dimension(m, rule.entity), rule=rule.name, field="entity")
        need(rule.measure in m.metrics, rule=rule.name, field="measure")
    for mid, ext in m.metric_ext.items():
        if ext.date is not None:
            need(_is_time(m, ext.date), member=mid, field="date")
        for b in ext.benchmarks:
            if not isinstance(b, Benchmark):
                continue                # a text entry is a member id: the loader checks it with the drivers
            if b.measure is not None:
                need(b.measure in m.metrics, member=mid, benchmark=b.name, field="measure")
            if b.rule is not None:
                need(b.rule in rules, member=mid, benchmark=b.name, field="rule")
            if b.by is not None:
                need(_is_dimension(m, b.by), member=mid, benchmark=b.name, field="by")
            need(all(_is_dimension(m, d) for d in b.splits), member=mid, benchmark=b.name, field="splits")
            need(all(f.member in m.fields for f in b.filters), member=mid, benchmark=b.name, field="filters")
    for mid, ext in m.field_ext.items():
        dim = ext["dimension"]
        if dim is not None and dim.person_key is not None:
            need(f"{mid.split('.', 1)[0]}.{dim.person_key}" in m.fields, member=mid, field="person_key")


def _check_words(m) -> None:
    seen: set[str] = set()
    for term in m.glossary:                                             # CHK-2
        for word in (term.term, *term.other_words):
            if _word(word) in seen:
                raise _refuse("glossary_term_repeated", glossary=term.term)
            seen.add(_word(word))
    owner: dict[str, object] = {}
    for rule in m.rules:                                                # CHK-20
        for word in {_word(w) for w in (rule.name, *rule.other_words)}:
            if word in owner:
                raise _refuse("rule_name_repeated", rule=rule.name)
            owner[word] = rule
    for term in m.glossary:
        for word in (term.term, *term.other_words):
            rule = owner.get(_word(word))
            if rule is not None and term.linked and not {rule.entity, rule.measure} & set(term.linked):
                raise _refuse("rule_name_repeated", rule=rule.name, glossary=term.term)


def _check_levels(m) -> None:
    for level in m.levels:
        if len(set(level.members)) != len(level.members):
            raise _refuse("level_repeated", level=level.name)
        for mid in level.members:
            if _pii(m, mid) != "allow":
                raise _refuse("level_on_personal_data", level=level.name, member=mid)


def _key_members(m) -> set[str]:
    """VAL-21: the columns that tell one person or thing from another: two of them with one word would become one."""
    keys = {rule.entity for rule in m.rules}
    for mid, ext in m.field_ext.items():
        if ext["dimension"] is not None and ext["dimension"].person_key is not None:
            keys.add(f"{mid.split('.', 1)[0]}.{ext['dimension'].person_key}")
    for mid, ext in m.metric_ext.items():
        if ext.semi_additive_rule in ("last", "first"):
            ds = mid.split(".", 1)[0]
            keys |= {f"{ds}.{key}" for key in m.ds_ext[ds].grain_keys}
    return keys


def _plain_column(m, mid: str) -> tuple[str, str]:
    """(dataset, physical column) of a field that is one column, else (dataset, field name): a second field of the key
    column is the key too (semi_additive.prepare finds the key by its column)."""
    ds, name = mid.split(".", 1)
    found = [c.name for c in _columns(m.fields[mid]["expression"]["sql"], m.dialect) if c.parent is None]
    return ds, (found[0] if found else name).casefold()


def _check_value_meanings(m) -> None:
    keys = {_plain_column(m, mid) for mid in _key_members(m)}
    for mid, meanings in _meanings(m).items():
        if _pii(m, mid) != "allow":                                     # CHK-8
            raise _refuse("value_meaning_on_personal_data", member=mid)
        code = value_meaning.problem(meanings)                          # CHK-7, VAL-17 to VAL-19
        if code is None and (_is_time(m, mid) or m.fields[mid].get("datatype") not in ("String", "Integer")):
            code = "value_meaning_wrong_type"                           # VAL-20
        if code is None and _plain_column(m, mid) in keys:
            code = "value_meaning_on_key"                               # VAL-21
        if code is not None:
            raise _refuse(code, member=mid, words=len(meanings))
    groups: dict[str, list[str]] = {}
    for mid, ext in m.field_ext.items():
        if ext["dimension"] is not None and ext["dimension"].shared_dimension_id:
            groups.setdefault(ext["dimension"].shared_dimension_id, []).append(mid)
    for sid, members in groups.items():                                 # CHK-9
        maps = [{w: frozenset(v) for w, v in m.field_ext[mid]["dimension"].dirty_value_map.items()}
                for mid in members]
        if any(other != maps[0] for other in maps):
            raise _refuse("value_meaning_mismatch", shared_dimension_id=sid, members=members)


def _check_benchmarks(m) -> None:
    for mid, ext in m.metric_ext.items():
        names: set[str] = set()
        for b in ext.benchmarks:
            if not isinstance(b, Benchmark):
                continue
            if _word(b.name) in names:                                  # CHK-14
                raise _refuse("benchmark_repeated", member=mid, benchmark=b.name)
            names.add(_word(b.name))
            if b.kind != "target":
                continue
            other = m.metric_ext[b.measure]                             # CHK-13
            same_table = b.measure.split(".", 1)[0] == mid.split(".", 1)[0]
            differs = ext.unit != other.unit
            for attr in ("unit_column", "currency_column"):
                own, theirs = getattr(ext, attr), getattr(other, attr)
                differs |= own != theirs if same_table else (own is None) != (theirs is None)
            if differs:
                raise _refuse("benchmark_unit_mismatch", member=mid, benchmark=b.name, target=b.measure)


def _check_dates(m) -> None:
    for mid, ext in m.metric_ext.items():                               # CHK-15
        if ext.date is None:
            continue
        views = [v for v in m.views if mid in v.measures]
        if not views or any(ext.date not in v.time_dimensions for v in views):
            raise _refuse("measure_date_not_in_view", member=mid, date=ext.date)


def _check_personal(m) -> None:
    """Spec 5.1: a protected column is only counted and never filters, splits or names a unit (PRV-3, PRV-4, PRV-22)."""
    p = personal.of(m)
    if not p.active:
        return

    def refuse_if(bad: bool, **where) -> None:
        if bad:
            raise _refuse("personal_data_not_allowed_here", **where)

    for mid in p.open_copies():
        refuse_if(True, member=mid, field="expression")
    for mid in m.metrics:
        if p.shows_a_value(mid):
            raise _refuse("measure_shows_personal_data", member=mid)
    for mid in m.fields:
        refuse_if(p.protected(mid) and _is_time(m, mid), member=mid, field="time_dimension")
    for name, ext in m.ds_ext.items():
        refuse_if(bool(ext.freshness_column) and p.protected(f"{name}.{ext.freshness_column}"),
                  dataset=name, field="freshness_column")
    for v in m.views:
        for mid in (*v.time_dimensions, *(d.filter.member for d in v.ext.default_filters)):
            refuse_if(p.protected(mid), view=v.name, member=mid)
    for mid, ext in m.metric_ext.items():
        ds = mid.split(".", 1)[0]
        for attr in ("currency_column", "unit_column"):
            column = getattr(ext, attr)
            refuse_if(bool(column) and p.protected(f"{ds}.{column}"), member=mid, field=attr)
        for b in ext.benchmarks:
            if isinstance(b, Benchmark):
                used = [*b.splits, *(f.member for f in b.filters), *([b.by] if b.by is not None else [])]
                refuse_if(any(p.protected(x) for x in used), member=mid, benchmark=b.name)
    tables = {tuple(e.ident.parts): n for n, e in m.ds_ext.items()}
    for g in [*m.tenant.row_grants, *(g for r in m.tenant.roles for g in r.deny_rules)]:
        column = f"{tables[tuple(g.dataset.parts)]}.{g.column}"
        refuse_if(p.protected(column) and not (column in p.keys and p.kind(column) == personal.COUNT_ONLY),
                  role=g.role, member=column, field="row_right")


def check_static(m) -> None:
    _check_references(m)
    _check_words(m)
    _check_levels(m)
    _check_value_meanings(m)
    _check_benchmarks(m)
    _check_dates(m)
    _check_personal(m)
    for rule in m.rules:
        if rule.kind not in _BUILT_RULES:                               # CHK-18
            raise _refuse("rule_kind_not_supported", rule=rule.name, kind=rule.kind)
        if rule.per == "none":                                          # CHK-19
            raise _refuse("rule_period_required", rule=rule.name)
    rule_checks.check(m)
    benchmark_checks.check(m)


def blockers(m) -> list[Blocker]:
    """Check the CEPHEI entry of every relationship; return what stops the publication (PUB-2)."""
    from phase_b.s1.loader import _ext, _parse

    out = []
    for rel in m.doc.get("relationships", []):
        data = _ext(rel, rel["name"], required=False)
        if _parse(RelationshipExt, data, rel["name"]).join_type == "inner":
            out.append(Blocker("join_type_inner_undecided", rel["name"]))
    return out


# ================================================================ report lines (no refusal)
def _columns(sql: str, dialect: str) -> list:
    try:
        tree = sqlglot.parse_one(sql, read=measure_shapes.sqlglot_dialect(dialect))
    except Exception:       # noqa: BLE001 - an expression that does not parse is refused by the shape checks
        return []
    return [] if tree is None else list(tree.find_all(exp.Column))


def _only_counted(col) -> bool:
    """COUNT(column) without DISTINCT: the value itself does not matter."""
    node = col
    while isinstance(node.parent, exp.Paren):
        node = node.parent
    return isinstance(node.parent, exp.Count) and node.arg_key == "this"


def _measures_that_read(m) -> list[str]:
    """CHK-10: `value_meaning_in_measure:<measure>:<column>` for every formula that reads the values."""
    out = []
    for mid in _meanings(m):
        ds, column = mid.split(".", 1)
        physical = {c.name.casefold() for c in _columns(m.fields[mid]["expression"]["sql"], m.dialect)}
        for metric_id, metric in m.metrics.items():
            if metric_id.split(".", 1)[0] != ds:
                continue
            if any(c.name.casefold() in physical and not _only_counted(c)
                   for c in _columns(metric["expression"]["sql"], m.dialect)):
                out.append(f"value_meaning_in_measure:{metric_id}:{column}")
    return out


def check_values(m, run, sample: bool, item, rows) -> list:
    """The report lines: CHK-3, CHK-6, CHK-10, CHK-11. `item`: the loader's LoadItem; `rows`: its row cap."""
    out = [item(f"glossary_not_linked:{t.term}", "ok", "warning: the term has no link")
           for t in m.glossary if not t.linked]
    status = "skipped_unverified" if sample else "ok"
    for level in m.levels:                                              # CHK-6
        for upper, lower in zip(level.members, level.members[1:]):
            (u_ds, u_name), (l_ds, l_name) = upper.split(".", 1), lower.split(".", 1)
            if u_ds != l_ds:
                out.append(item(f"level_unverified:{level.name}:{lower}", "skipped_unverified",
                                "the two levels are in different tables: not counted"))
                continue
            top, limit = rows(run, _sample(sample))
            count = run(
                f"SELECT COUNT(*) FROM (SELECT l FROM (SELECT {top}{m.expr(l_ds, l_name)} AS l, "
                f"{m.expr(u_ds, u_name)} AS u FROM {m.table(l_ds)}{limit}) s "
                f"WHERE l IS NOT NULL AND u IS NOT NULL GROUP BY l HAVING COUNT(DISTINCT u) > 1) g")[0][0]
            if count:
                out.append(item(f"level_not_unique:{level.name}:{lower}", status,
                                f"warning: {count} value(s) have more than one upper value"))
    out += [item(f"rule_without_count:{name}", "ok", "warning: no measure counts the entity of the rule")
            for name in rule_checks.without_count(m)]
    p = personal.of(m)                                                  # PRV-5
    for mid in m.fields:
        key = p.person_key(mid)
        if key is None:
            continue
        ds, name = mid.split(".", 1)
        top, limit = rows(run, _sample(sample))
        count = run(f"SELECT COUNT(*) FROM (SELECT k FROM (SELECT {top}{m.expr(ds, key.split('.', 1)[1])} AS k, "
                    f"{m.expr(ds, name)} AS v FROM {m.table(ds)}{limit}) s "
                    f"WHERE k IS NOT NULL AND v IS NOT NULL GROUP BY k HAVING COUNT(DISTINCT v) > 1) g")[0][0]
        if count:
            out.append(item(f"person_key_not_unique:{mid}", status,
                            f"warning: {count} person key(s) have more than one value of this column"))
    out += [item(name, "ok", "warning: a formula reads stored values that have business words")
            for name in _measures_that_read(m)]
    for mid, meanings in _meanings(m).items():                          # CHK-11
        ds, name = mid.split(".", 1)
        cap = m.field_ext[mid]["dimension"].cardinality_cap
        top, limit = rows(run, cap)
        shown = value_meaning.business_sql(m.expr(ds, name), meanings, m.dialect)      # what the questions will show
        stored = run(f"SELECT {top}k FROM (SELECT DISTINCT {shown} AS k FROM {m.table(ds)}) s "
                     f"WHERE k IS NOT NULL{limit}")
        missing = sum(1 for (value,) in stored if value not in meanings and value_meaning.match_form(value))
        if missing:
            more = " or more" if len(stored) >= cap else ""
            out.append(item(f"value_without_meaning:{mid}", "ok",
                            f"warning: {missing}{more} stored value(s) without a business word"))
    return out


def _sample(sample: bool) -> int | None:
    from phase_b.s1.loader import _sample_rows

    return _sample_rows(sample)
