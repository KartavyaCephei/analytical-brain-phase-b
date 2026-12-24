"""Translate a published S1 model (CEPHEI + Ossie document) into a Cube data model, and an IR into a Cube query.

Cube only COMPILES (SEC-12). The semantic model stays the master record; the Cube model is derived, in
memory, per (tenant_id, model_version), and is registered with the Node service by the adapter.

Naming (one scheme, no collisions inside a view):
- one cube per dataset, named like the dataset;
- inside a view, a member is "<dataset>__<name>" (IR member "events_a.region_code" in view "v" is
  "v.events_a__region_code");
- row-policy dimensions are "rls__<dataset>__<column>" (public: false, see below), one per column used in a
  row grant or deny rule of that dataset, included in EVERY view that lists the dataset in `datasets`.

Measures (CEPHEI additivity):
- a plain aggregate SUM/COUNT/AVG/MIN/MAX(expr) becomes the Cube type of the same name (COUNT(col) is a count
  with a `col IS NOT NULL` filter; COUNT(DISTINCT col) is count_distinct);
- a non-additive expression with aggregates inside (a ratio) becomes `type: number` over hidden helper
  measures. Cube never re-sums a `number` measure: it is computed after the grouping, so a ratio is always
  the ratio of the totals;
- an additive SUM scaled by a numeric constant (`SUM(col) / 1000`, `SUM(col) * 0.001`: a unit conversion) becomes
  `type: number` over one hidden SUM helper, so the constant is applied after the grouping exactly as in the model's
  SQL (also its integer division, per dialect). A sum or difference of additive aggregates (`SUM(a) - SUM(b)`) gets
  one hidden helper for each aggregate, like a ratio. Any other additive expression that mixes aggregates is skipped;
- semi_additive measures (last, latest_snapshot, first, avg) are translated as the plain SUM or COUNT they are made
  of. A bare SUM over snapshot dates is WRONG, so the engine never sends that query: it
  asks Cube for it at the native (day) grain and picks the snapshot rows in a hand-built outer query
  (phase_b.engine.semi_additive). A semi-additive measure whose expression is not a plain SUM or COUNT is skipped;
- everything not translatable is listed in `skipped`, never silently turned into something else.

Hidden members: `public: false` only hides a member from Cube's /meta listing; Cube still lets a view include
it and a queryRewrite filter on it. Hiding from users is enforced by (1) this translator never emitting an
rls__ member in a user query, (2) server.js refusing any user-supplied rls__ member.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any
from zoneinfo import ZoneInfo

import sqlglot
import yaml
from babel.core import get_global
from sqlglot import exp

from phase_b.contracts.ir import Filter, Having, IRv1, TimeRange
from phase_b.contracts.s1_ext import DefaultFilter, TenantExt
from phase_b.engine import capabilities, personal_rows, unit_guard
from phase_b.engine.bucket_position import align_range, bucket_calendar
from phase_b.index import policy
from phase_b.s1 import measure_shapes, personal, value_meaning

REL = {"ManyToOne": "many_to_one", "OneToMany": "one_to_many", "OneToOne": "one_to_one"}
DTYPE = {"String": "string", "Integer": "number", "Decimal": "number", "Boolean": "boolean"}
_AGG = {exp.Sum: "sum", exp.Avg: "avg", exp.Min: "min", exp.Max: "max", exp.Count: "count"}
_MARK = re.compile(r"__C__(\d+)__E__")


class TranslateError(Exception):
    """Base class: `code` is stable, `member` names the IR member when there is one."""

    def __init__(self, code: str, member: str | None = None, detail: str | None = None):
        super().__init__(f"{code}: {member or ''} {detail or ''}".strip())
        self.code, self.member, self.detail = code, member, detail


class SchemaDrift(TranslateError):
    """An IR member that is not in the compiled model."""

    def __init__(self, member: str):
        super().__init__("schema_drift", member)


class UnsupportedMember(TranslateError):
    """The member exists in the model but the Cube translation does not support it."""


class UnsupportedIR(TranslateError):
    pass


def member_name(dataset: str, name: str) -> str:
    return f"{dataset}__{name}"


def rls_name(dataset: str, column: str) -> str:
    """Same text as phase_b.engine.rls.rls_member_name (kept here so translate has no import cycle)."""
    return f"rls__{dataset}__{column}"


# ---------------------------------------------------------------- SQL pieces
def _qcol(col: str, dialect: str) -> str:
    return f"[{col}]" if dialect == "tsql" else '"' + col.replace('"', '""') + '"'


def _qtable(ident, dialect: str) -> str:
    return ident.quoted(dialect)


def _sqlglot_dialect(dialect: str) -> str:
    return "tsql" if dialect == "tsql" else "postgres"


def _cubeify(expr_sql: str, dialect: str, cube: str = "CUBE") -> str:
    """Prefix every column of a model expression with {CUBE}. (quoted by the dialect), or with another cube of a join.
    A mark holds the position of the name, not the name: a name can have a space or any other character."""
    tree = sqlglot.parse_one(expr_sql, read=_sqlglot_dialect(dialect))
    names: list[str] = []

    def mark(node):
        if isinstance(node, exp.Column):
            if node.table:
                raise ValueError("qualified column in a model expression")
            names.append(node.name)
            return exp.Var(this=f"__C__{len(names) - 1}__E__")
        return node

    tree = tree.transform(mark)
    out = tree.sql(dialect=_sqlglot_dialect(dialect))
    return _MARK.sub(lambda m: f"{{{cube}}}." + _qcol(names[int(m.group(1))], dialect), out)


def _field_sql(m, ds: str, name: str, dialect: str, cube: str = "CUBE") -> str:
    """The SQL of a field that a key or a join names. The loader checks the expression of the field, so the query must
    use the same one: the name of the field can differ from the column."""
    text = m.fields[f"{ds}.{name}"]["expression"]["sql"]
    out = _cubeify(text, dialect, cube)
    is_binary = isinstance(sqlglot.parse_one(text, read=_sqlglot_dialect(dialect)), exp.Binary)
    return f"({out})" if is_binary else out


def _is_plain_column(expr_sql: str, dialect: str) -> str | None:
    try:
        tree = sqlglot.parse_one(expr_sql, read=_sqlglot_dialect(dialect))
    except Exception:
        return None
    return tree.name if isinstance(tree, exp.Column) and not tree.table else None


def _is_date(field: dict) -> bool:
    return str(field.get("datatype") or "").lower() == "date"


# ---------------------------------------------------------------- the model
class _Build:
    def __init__(self, manifest: dict, dialect: str):
        self.info = policy.get_model(manifest)
        self.m = self.info._m
        self.dialect = dialect
        self.exact_times = any(kind == "time_dimension" and not _is_date(self.m.fields[mid])
                               for mid, kind in self.info.kinds.items())
        self.skipped: list[tuple[str, str]] = []         # (member id, reason)
        self.kind: dict[str, str] = {}                   # member id -> measure | dimension | time

    def measure(self, ds: str, met: dict, mid: str) -> list[dict]:
        """One shape of the shared list (phase_b.s1.measure_shapes); anything else is skipped with its reason
        (the loader already refuses it at publish)."""
        ext = self.m.metric_ext[mid]
        name = met["name"]
        shape = measure_shapes.classify(met["expression"]["sql"], ext.additivity, ext.semi_additive_rule,
                                        self.dialect)
        if shape.kind is None:
            self.skipped.append((mid, shape.reason))
            return []
        meta = {"additivity": ext.additivity, **({"unit": ext.unit} if ext.unit else {}),
                **({"semi_additive_rule": ext.semi_additive_rule} if ext.additivity == "semi_additive" else {})}
        tree = shape.tree
        if shape.kind in ("aggregate", "semi_additive_sum", "semi_additive_count"):
            top = tree
            while isinstance(top, exp.Paren):
                top = top.this
            self.kind[mid] = "measure"
            return [self._aggregate(top, name, meta)]
        # scaled_sum / combined_sum / composite: a number measure over hidden helper measures (never re-summed)
        return self._number(tree, list(tree.find_all(exp.AggFunc)), name, mid, meta)

    def _number(self, tree, aggs: list, name: str, mid: str, meta: dict) -> list[dict]:
        """A `number` measure over one hidden helper per aggregate (computed after the grouping, never re-summed)."""
        helpers: list[dict] = []
        for i, agg in enumerate(aggs):
            h = self._aggregate(agg, f"agg__{name}__{i}", {}, hidden=True)
            if h is None:
                self.skipped.append((mid, "aggregate_not_supported"))
                return []
            helpers.append(h)
            agg.replace(exp.Var(this="{" + h["name"] + "}"))
        sql = tree.sql(dialect=_sqlglot_dialect(self.dialect))
        self.kind[mid] = "measure"
        return [*helpers, {"name": name, "type": "number", "sql": sql, "meta": meta}]

    def _aggregate(self, node, name: str, meta: dict, hidden: bool = False) -> dict | None:
        """The Cube measure of one aggregate; its type comes from the shared rule (measure_shapes.aggregate_type)."""
        if measure_shapes.aggregate_type(node) is None:
            return None
        kind = next(v for k, v in _AGG.items() if type(node) is k)
        arg = node.this
        out: dict[str, Any] = {"name": name, "type": kind}
        if hidden:
            out["public"] = False
        if meta:
            out["meta"] = meta
        distinct = isinstance(arg, exp.Distinct)
        if distinct:
            arg = arg.expressions[0] if len(arg.expressions) == 1 else None
            if arg is None:
                return None
        if isinstance(arg, exp.Star) or (kind == "count" and isinstance(arg, exp.Literal)):
            if distinct:
                return None
            return out                                              # COUNT(*) / COUNT(1)
        text = arg.sql(dialect=_sqlglot_dialect(self.dialect))
        if kind == "count":
            if distinct:
                out["type"] = "count_distinct"
                out["sql"] = _cubeify(text, self.dialect)
            else:                                                   # COUNT(col) counts non-null values
                out["filters"] = [{"sql": _cubeify(text, self.dialect) + " IS NOT NULL"}]
            return out
        if distinct:
            return None
        out["sql"] = _cubeify(text, self.dialect)
        return out

    def dimension(self, ds: str, f: dict, mid: str) -> dict | None:
        kind = self.info.kinds.get(mid)
        sql_text = f["expression"]["sql"].strip()
        try:
            sql = _cubeify(sql_text, self.dialect)
        except Exception:
            self.skipped.append((mid, "expression_not_parsed"))
            return None
        if kind == "time_dimension":
            self.kind[mid] = "time"
            out = {"name": f["name"], "sql": sql, "type": "time"}
            if self.dialect == "postgres" and _is_date(f):
                out["sql"] = f"({sql})::date"        # server/dialects.js: a date is never converted to a time zone
            elif self.dialect == "tsql" and _is_date(f) and self.exact_times:
                out["sql"] = f"CAST({sql} AS DATE)"  # the same; a question of date columns only has no zone at all
            cal = self.info.tenant.calendar
            if cal.type == "fiscal_month" and cal.fiscal_year_start_month != 1:
                offset = f"{cal.fiscal_year_start_month - 1} months"
                # one whole unit: Cube then uses the calendar of the database. "3 months" would be a fixed 90 days.
                out["granularities"] = [
                    {"name": "fiscal_quarter", "interval": "1 quarter", "offset": offset},
                    {"name": "fiscal_year", "interval": "1 year", "offset": offset},
                ]
            return out
        meanings = value_meaning.of(self.info, mid)
        try:
            sql = value_meaning.business_sql(sql, meanings, self.dialect)
        except value_meaning.MeaningRefusal as e:       # a version published before the load check
            self.skipped.append((mid, e.code))
            return None
        self.kind[mid] = "dimension"
        return {"name": f["name"], "sql": sql,
                "type": "string" if meanings else DTYPE.get(f.get("datatype"), "string")}


def _pk_sql(cols: list[str], dialect: str) -> str:
    """`cols`: the SQL of each key field."""
    if len(cols) == 1:
        return cols[0]
    sep = " + '|' + " if dialect == "tsql" else " || '|' || "
    cast = "CAST(%s AS NVARCHAR(4000))" if dialect == "tsql" else "CAST(%s AS TEXT)"
    return sep.join(cast % c for c in cols)


def _guard_measures(col: str, field_sql: str, pk: list[str], dialect: str) -> list[dict]:
    """The three hidden measures of a currency / unit column. The text is trimmed and upper-cased BEFORE min and max:
    on the raw text a third value can sort between two spellings of one currency. `blank` counts only rows that exist
    (a row missing after an outer join has no key). `pk`: the SQL of each key field."""
    raw = _cubeify(field_sql, dialect)
    text = (f"UPPER(LTRIM(RTRIM(CAST({raw} AS NVARCHAR(4000)))))" if dialect == "tsql"
            else f"UPPER(TRIM(CAST({raw} AS TEXT)))")
    value = f"NULLIF({text}, '')"
    here = "".join(f"{c} IS NOT NULL AND " for c in pk)
    lo, hi, blank = (unit_guard.guard_name(col, p) for p in unit_guard.PARTS)
    return [{"name": lo, "type": "min", "sql": value, "public": False},
            {"name": hi, "type": "max", "sql": value, "public": False},
            {"name": blank, "type": "count", "filters": [{"sql": f"{here}{value} IS NULL"}], "public": False}]


def _keyed(p: personal.Personal, view) -> list[str]:
    """The protected dimensions of a view with a key of the person: a mask can be a split, and each can be the entity of
    a business rule (RUL-23)."""
    return [mid for mid in view.dimensions if p.protected(mid) and p.person_key(mid) is not None]


def person_member(info: policy.ModelInfo, view: str, mid: str) -> str:
    """The Cube member that names one person of a protected column. Its values never leave the engine."""
    p, (ds, name) = info.personal, mid.split(".", 1)
    if p.person_key(mid) is not None:
        return f"{view}.{personal_rows.key_name(ds, name)}"
    if mid in p.keys:
        return f"{view}.{member_name(ds, name)}"
    raise UnsupportedMember(capabilities.MASK_NEEDS_KEY, mid)


def _mask_text(p: personal.Personal, m, mid: str, dialect: str) -> str:
    """The masked text of one row (PRV-1, PRV-7). NULL for a blank name and for a row that names no person."""
    ds, name = mid.split(".", 1)
    raw = _cubeify(m.fields[mid]["expression"]["sql"], dialect)
    key = _cubeify(m.fields[p.person_key(mid)]["expression"]["sql"], dialect)
    text = f"LTRIM(RTRIM(CAST({raw} AS NVARCHAR(4000))))" if dialect == "tsql" else f"TRIM(CAST({raw} AS TEXT))"
    dots = "N'•••'" if dialect == "tsql" else "'•••'"
    shown = dots if not p.first_letter(mid) else f"LEFT({text}, 1) {'+' if dialect == 'tsql' else '||'} {dots}"
    return f"CASE WHEN {key} IS NULL OR NULLIF({text}, '') IS NULL THEN NULL ELSE {shown} END"


def _personal_members(b: _Build, cubes: dict[str, dict], dialect: str) -> None:
    """The hidden members of masked splits. The text is made in the cube of the name; its smallest value is a measure of
    the FIRST dataset of the view: a measure of the joined table would make Cube read that table a second time, outside
    the row security of the statement (sql_checks)."""
    p, m = personal.of(b.m), b.m
    done: set[tuple[str, str]] = set()
    for v in m.views:
        root = v.datasets[0]
        for mid in _keyed(p, v):
            ds, name = mid.split(".", 1)
            key = p.person_key(mid)
            text = f"{personal_rows.PREFIX}__{name}__text"
            if ("", mid) not in done:
                hidden = cubes[ds].setdefault("dimensions", [])
                hidden.append({"name": personal_rows.key_name(ds, name),
                               "sql": _cubeify(m.fields[key]["expression"]["sql"], dialect),
                               "type": DTYPE.get(m.fields[key].get("datatype"), "string"), "public": False})
                if p.kind(mid) == "mask":
                    hidden.append({"name": text, "sql": _mask_text(p, m, mid, dialect), "type": "string", "public": False})
            if p.kind(mid) == "mask" and (root, mid) not in done:
                cubes[root].setdefault("measures", []).append(
                    {"name": personal_rows.mask_name(ds, name), "type": "min", "public": False,
                     "sql": "{" + ("CUBE" if root == ds else ds) + "." + text + "}"})
            done |= {("", mid), (root, mid)}


def _policy_columns(info: policy.ModelInfo) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for src in (info.grants_by_ds, info.deny_by_ds):
        for ds, rules in src.items():
            for g in rules:
                if g.column not in out.setdefault(ds, []):
                    out[ds].append(g.column)
    return out


def to_cube_model(manifest: dict, dialect: str = "postgres") -> str:
    """The Cube model (YAML text) for a published model document. Deterministic."""
    return _to_cube(manifest, dialect)[0]


def model_skipped(manifest: dict, dialect: str = "postgres") -> list[tuple[str, str]]:
    """(member id, reason) of every member the translation left out."""
    return _to_cube(manifest, dialect)[1].skipped


def _to_cube(manifest: dict, dialect: str) -> tuple[str, _Build]:
    b = _Build(manifest, dialect)
    info, m = b.info, b.m
    pol_cols = _policy_columns(info)
    cubes: dict[str, dict] = {}
    for ds in info.datasets:
        d = m.ds[ds]
        cube: dict[str, Any] = {"name": ds, "sql_table": _qtable(m.ds_ext[ds].ident, dialect),
                                "joins": [], "dimensions": [], "measures": []}
        pk = [_field_sql(m, ds, c, dialect) for c in d.get("primary_key") or []]
        if pk:
            cube["dimensions"].append({"name": "pk__", "sql": _pk_sql(pk, dialect), "type": "string",
                                       "primary_key": True, "public": False})
        for f in d.get("fields", []):
            mid = f"{ds}.{f['name']}"
            if info.kinds.get(mid) in ("dimension", "time_dimension"):
                dim = b.dimension(ds, f, mid)
                if dim:
                    cube["dimensions"].append(dim)
        for col in pol_cols.get(ds, []):
            f = m.fields.get(f"{ds}.{col}")
            if f is None:
                raise TranslateError("policy_column_not_a_field", f"{ds}.{col}")
            cube["dimensions"].append({"name": rls_name(ds, col), "sql": _cubeify(f["expression"]["sql"], dialect),
                                       "type": "number" if f.get("datatype") in ("Integer", "Decimal") else "string",
                                       "public": False})
        for met in d.get("metrics", []):
            cube["measures"].extend(b.measure(ds, met, f"{ds}.{met['name']}"))
        guards = unit_guard.columns_of(info, [f"{ds}.{met['name']}" for met in d.get("metrics", [])])
        for col in dict.fromkeys(g.column for g in guards):
            f = m.fields.get(f"{ds}.{col}")
            if f is None:
                raise TranslateError("guard_column_not_found", f"{ds}.{col}")
            cube["measures"].extend(_guard_measures(col, f["expression"]["sql"], pk, dialect))
        cubes[ds] = cube
    people = personal.of(m)
    if people.active:
        _personal_members(b, cubes, dialect)

    edges: dict[str, list[str]] = {}
    for r in m.doc.get("relationships", []):
        on = " AND ".join(f"{_field_sql(m, r['from'], a, dialect)} = {_field_sql(m, r['to'], c, dialect, r['to'])}"
                          for a, c in zip(r["from_columns"], r["to_columns"]))
        # OSSIE: an absent cardinality means ManyToOne (the loader validates the join the same way)
        card = r.get("cardinality", "ManyToOne")
        cubes[r["from"]]["joins"].append({"name": r["to"], "relationship": REL[card], "sql": on})
        edges.setdefault(r["from"], []).append(r["to"])

    def paths(root: str) -> dict[str, list[str]]:
        out, todo = {root: []}, [root]
        while todo:
            t = todo.pop(0)
            for n in edges.get(t, []):
                if n not in out:
                    out[n] = out[t] + [n]
                    todo.append(n)
        return out

    views = []
    for v in m.views:
        root = v.datasets[0]
        pth = paths(root)
        inc: dict[str, list[dict]] = {}

        def add(ds: str, name: str, alias: str) -> None:
            if ds not in pth:
                raise TranslateError("dataset_not_reachable", f"{ds}.{name}", f"from {root}")
            jp = ".".join([root, *pth[ds]])
            inc.setdefault(jp, [])
            if not any(x["name"] == name for x in inc[jp]):
                inc[jp].append({"name": name, "alias": alias})

        for mid in (*v.measures, *v.dimensions, *v.time_dimensions):
            ds, nm = mid.split(".", 1)
            if mid not in b.kind:
                continue                                              # skipped member (see model_skipped)
            add(ds, nm, member_name(ds, nm))
        for g in unit_guard.columns_of(info, [x for x in v.measures if x in b.kind]):
            for part in unit_guard.PARTS:
                add(g.dataset, unit_guard.guard_name(g.column, part), unit_guard.view_name(g.dataset, g.column, part))
        if people.active:
            for mid in _keyed(people, v):
                ds, nm = mid.split(".", 1)
                add(ds, personal_rows.key_name(ds, nm), personal_rows.key_name(ds, nm))
                if people.kind(mid) == "mask":
                    add(root, personal_rows.mask_name(ds, nm), personal_rows.mask_name(ds, nm))
            for mid in v.measures:
                found = people.counts(mid)
                if found is not None and not found.direct and mid in b.kind:
                    ds, nm = mid.split(".", 1)
                    for i in found.parts:
                        add(ds, f"agg__{nm}__{i}", personal_rows.count_name(ds, nm, i))
        for ds in v.datasets:
            for col in pol_cols.get(ds, []):
                add(ds, rls_name(ds, col), rls_name(ds, col))
        views.append({"name": v.name, "cubes": [{"join_path": jp, "includes": items}
                                                for jp, items in inc.items()]})
    out = [{k: val for k, val in c.items() if val != []} for c in cubes.values()]
    text = yaml.safe_dump({"cubes": out, "views": views}, sort_keys=False, allow_unicode=True)
    return text, b


def available_members(manifest: dict, dialect: str = "postgres") -> dict[str, set[str]]:
    """view -> set of IR member ids that are in the compiled model (skipped members are absent)."""
    b = _to_cube(manifest, dialect)[1]
    return {v.name: {mid for mid in (*v.measures, *v.dimensions, *v.time_dimensions) if mid in b.kind}
            for v in b.m.views}


# ---------------------------------------------------------------- time ranges
def bucket_granularity(ir: IRv1, tenant: TenantExt) -> str | None:
    """The Cube granularity of the buckets: "fiscal_<grain>" (made in _field) when the year does not start in January."""
    if ir.time_grain in ("quarter", "year") and bucket_calendar(ir, tenant.calendar).fiscal_year_start_month != 1:
        return f"fiscal_{ir.time_grain}"
    return ir.time_grain


def resolve_range(tr: TimeRange, tenant: TenantExt, today: date) -> tuple[date, date] | None:
    """(first day, last day) INCLUSIVE, or None for all_time. ONE time resolver (owner, v1 B4): B6's
    `resolve_time`, with the tenant calendar and the `today` B6 resolved (turn.py passes it to the engine), so the
    engine's range is exactly B6's ResolvedIR.time. A B6 refusal keeps its code."""
    from phase_b.flow import b6_resolve           # local: the engine package does not import the flow at load time
    try:
        rng = b6_resolve.resolve_time(tr, tenant.calendar, today)
    except b6_resolve.ResolveError as e:          # DeferredFeature is a ResolveError
        raise UnsupportedIR(e.reason) from None
    return None if rng is None else (rng[0], rng[1] - timedelta(days=1))


# ---------------------------------------------------------------- IR -> Cube query
_CUBE_OP = {"eq": "equals", "neq": "notEquals", "in": "equals", "not_in": "notEquals", "gt": "gt", "gte": "gte",
            "lt": "lt", "lte": "lte", "contains": "contains"}
_TIME_OP = {"gt": "afterDate", "gte": "afterOrOnDate", "lt": "beforeDate", "lte": "beforeOrOnDate"}


def _val(v: Any) -> str:
    return v.isoformat() if isinstance(v, (date, datetime)) else str(v)


def _is_time_member(info: policy.ModelInfo, mid: str) -> bool:
    return info.kinds.get(mid) == "time_dimension"


def _filter(f: Filter, member: str, is_time: bool) -> list[dict]:
    """One IR filter -> Cube filters (AND). NULL rule (spec L7): not_in / neq keep NULL rows unless
    null_policy == "exclude". Cube's notEquals renders `col <> x OR col IS NULL`; a NULL left in the value
    list would turn it into IS NOT NULL, so NULL is stripped first."""
    values = [v for v in f.values if v is not None]
    vals = [_val(v) for v in values]
    op = f.op
    if op == "is_null":
        return [{"member": member, "operator": "notSet"}]
    if op == "is_not_null":
        return [{"member": member, "operator": "set"}]
    if is_time:
        if op == "between":
            return [{"member": member, "operator": "inDateRange", "values": vals}]
        if op in ("eq", "in"):                          # any of the days
            days = [{"member": member, "operator": "inDateRange", "values": [v, v]} for v in vals]
            return days if len(days) == 1 else [{"or": days}]
        if op in ("neq", "not_in"):                     # none of the days: before or after each of them, or blank
            blank = [] if f.null_policy == "exclude" else [{"member": member, "operator": "notSet"}]
            return [{"or": [{"member": member, "operator": "beforeDate", "values": [v]},
                            {"member": member, "operator": "afterDate", "values": [v]}, *blank]} for v in vals]
        if op in _TIME_OP:                              # one value: capabilities refuses more ("filter_values_unclear")
            return [{"member": member, "operator": _TIME_OP[op], "values": vals}]
        raise UnsupportedIR("filter_op_not_supported_on_time", member, op)
    if op == "between":
        return [{"member": member, "operator": "gte", "values": [vals[0]]},
                {"member": member, "operator": "lte", "values": [vals[1]]}]
    out: list[dict] = []
    if op in ("neq", "not_in"):
        if vals:
            out.append({"member": member, "operator": "notEquals", "values": vals})
        if f.null_policy == "exclude":
            out.append({"member": member, "operator": "set"})
        return out
    if op in ("eq", "in"):
        return [{"member": member, "operator": "equals", "values": vals}]
    return [{"member": member, "operator": _CUBE_OP[op], "values": vals}]


_WHOLE = {"gt": ROUND_FLOOR, "lte": ROUND_FLOOR, "gte": ROUND_CEILING, "lt": ROUND_CEILING}


def group_conditions(h: Having, whole: bool) -> list[tuple[str, str]]:
    """One group filter as (operator, plain number) pairs, all of them true. `whole`: the measure is an integer, which
    a database does not compare with the text "2.5" (more than 2.5 is more than 2)."""
    pairs = [("gte", h.values[0]), ("lte", h.values[1])] if h.op == "between" else [(h.op, h.values[0])]
    out = []
    for op, value in pairs:
        number = Decimal(repr(value))
        if whole and op in _WHOLE:
            number = number.to_integral_value(_WHOLE[op])
        out.append((op, f"{number.normalize():f}"))
    return out


def _default_filters(info: policy.ModelInfo, view: str, ir_members: set[str]) -> list[Filter]:
    out = []
    for df in info.views[view].ext.default_filters:
        df: DefaultFilter
        if df.overridable and df.filter.member in ir_members:
            continue
        out.append(df.filter)
    return out


# Cube finds the Windows name of a zone by the older name of these zones
_OLDER_NAME = {"Africa/Asmara": "Africa/Asmera", "America/Argentina/Buenos_Aires": "America/Buenos_Aires",
               "America/Argentina/Catamarca": "America/Catamarca", "America/Argentina/Cordoba": "America/Cordoba",
               "America/Argentina/Jujuy": "America/Jujuy", "America/Argentina/Mendoza": "America/Mendoza",
               "America/Atikokan": "America/Coral_Harbour", "America/Indiana/Indianapolis": "America/Indianapolis",
               "America/Kentucky/Louisville": "America/Louisville", "America/Nuuk": "America/Godthab",
               "Asia/Ho_Chi_Minh": "Asia/Saigon", "Asia/Kathmandu": "Asia/Katmandu", "Asia/Kolkata": "Asia/Calcutta",
               "Asia/Yangon": "Asia/Rangoon", "Atlantic/Faroe": "Atlantic/Faeroe", "Europe/Kyiv": "Europe/Kiev",
               "Pacific/Chuuk": "Pacific/Truk", "Pacific/Kanton": "Pacific/Enderbury",
               "Pacific/Pohnpei": "Pacific/Ponape"}


def _sql_server_zone(tz: str) -> str:
    """The same zone under the name that Cube can turn into a Windows name. One it does not know is refused there."""
    name = get_global("zone_aliases").get(tz, tz)
    return "UTC" if name in ("Etc/UTC", "Etc/GMT") else _OLDER_NAME.get(name, name)


def ir_to_cube_query(ir: IRv1, manifest: dict, tenant: TenantExt | None = None, *, today: date | None = None,
                     slice_filters: bool = True, timezone: str | None = None,
                     dialect: str = "postgres", person: str | None = None) -> dict:
    """The Cube query for one IR (the base query; compare / rank / share are Step 3c).

    - raises SchemaDrift for a member that is not in the compiled model of the view;
    - the view's default filters are applied (an overridable one only if the IR has no filter on that member;
      a non-overridable one always) and the view's default time range when the IR has no time;
    - `slice_filters=False` drops the IR's own filters only (SEC-9: the unfiltered share denominator keeps
      the time range, also as a date filter on its field, the view's non-overridable default filters and, in the
      engine, the RLS predicate);
    - `person`: a protected split that the caller reads by its key inside one statement and never returns (the entity of
      a business rule, RUL-23)."""
    info = policy.get_model(manifest)
    tenant = tenant or info.tenant
    if ir.view not in info.views:
        raise SchemaDrift(f"view:{ir.view}")
    _, built = _to_cube(manifest, dialect)
    skipped = dict(built.skipped)
    avail = {mid for mid in info.view_members(ir.view) if mid in built.kind}
    view = ir.view
    people = personal.of(info._m)

    def ref(mid: str, *, split: bool = False) -> str:
        if split and mid == person and mid in avail and people.protected(mid):
            return person_member(info, view, mid)
        if people.protected(mid):               # its value is in no filter, order or column (PRV-6, PRV-8, PRV-9)
            code = (capabilities.NO_PERSONAL_FILTER if not split else capabilities.COUNT_ONLY
                    if people.kind(mid) != "mask" else
                    capabilities.MASK_NEEDS_KEY if people.person_key(mid) is None else None)
            if code is not None:
                raise UnsupportedMember(code, mid)
            if mid in avail:
                return f"{view}.{personal_rows.key_name(*mid.split('.', 1))}"
        if mid not in avail:
            if mid in skipped:
                raise UnsupportedMember(skipped[mid], mid)
            raise SchemaDrift(mid)
        ds, nm = mid.split(".", 1)
        return f"{view}.{member_name(ds, nm)}"

    from phase_b.flow import b6_resolve
    tr = ir.time or b6_resolve.dates_of_filters(ir, info.views[view].ext) or info.views[view].ext.default_time_range
    time_dim = (tr.time_dim if tr is not None and tr.time_dim else None) or info.views[view].ext.default_time_dim
    q: dict[str, Any] = {"measures": [ref(x) for x in ir.measures], "dimensions": [ref(x, split=True) for x in ir.dimensions]}
    ir_filters = [f for f in ir.filters if slice_filters or f.member == time_dim]       # its dates are the time range
    filters: list[dict] = []
    for f in [*_default_filters(info, view, {f.member for f in ir.filters}), *ir_filters]:
        member = ref(f.member)
        try:
            f = value_meaning.filter_in_words(value_meaning.of(info, f.member), f)
        except value_meaning.MeaningRefusal as e:
            raise UnsupportedIR(e.code, f.member) from None
        filters.extend(_filter(f, member, _is_time_member(info, f.member)))
    for h in ir.having:             # Cube puts a filter on a measure in HAVING; a stock measure: semi_additive.build
        if info.metric_ext(h.measure).additivity != "semi_additive":
            filters += [{"member": ref(h.measure), "operator": _CUBE_OP[op], "values": [number]}
                        for op, number in group_conditions(h, info.field(h.measure).get("datatype") == "Integer")]
    if filters:
        q["filters"] = filters
    # B6's time zone order (view > user > tenant), for "today" and for the Cube query below (v1 B4)
    tz = b6_resolve.effective_timezone(info.views[view].ext.timezone, timezone, tenant.calendar.timezone)
    if tr is not None:
        try:
            tr = align_range(tr, ir, tenant.calendar, asked=ir.time is not None)
        except ValueError:
            raise UnsupportedIR("incompatible_grain") from None
    if today is None:
        today = b6_resolve.local_today(datetime.now(ZoneInfo("UTC")), tz)
    rng = resolve_range(tr, tenant, today) if tr else None
    if rng is not None or ir.time_grain:
        td: dict[str, Any] = {"dimension": ref(time_dim)}
        if ir.time_grain:
            td["granularity"] = bucket_granularity(ir, tenant)
        if rng is not None:
            td["dateRange"] = [rng[0].isoformat(), rng[1].isoformat()]
        q["timeDimensions"] = [td]
    order = []
    if ir.rank is not None and "." in ir.rank.by:     # Top N by one measure: the rows come ordered by it, so a row cap
        order.append([ref(ir.rank.by), ir.rank.direction])    # keeps the true top rows (B10 cuts N, rank mode)
    # derived columns are never a single-view column: the single-view engine refuses them (deferred.single_view_code);
    # the cross-view path orders its stitched rows itself
    ranked = {o[0] for o in order}
    order += [[ref(mid), d] for mid, d in ir.order_by if "." in mid and ref(mid) not in ranked]
    if order:
        q["order"] = order
    if ir.limit is not None:
        q["limit"] = ir.limit
    # A Date column has no time of day: the range is already LOCAL calendar dates (resolve_range used the user or
    # tenant zone for "today"), so Cube must not shift it again. Zone conversion stays for timestamp columns.
    time_members = {time_dim} if "timeDimensions" in q else set()
    time_members |= {f.member for f in ir.filters if _is_time_member(info, f.member)}
    if time_members and all(str(info.field_datatype(m) or "").lower() == "date" for m in time_members):
        tz = "UTC"
    if tz and dialect == "tsql":
        tz = _sql_server_zone(tz)
    if tz and tz != "UTC":
        q["timezone"] = tz
    return q
