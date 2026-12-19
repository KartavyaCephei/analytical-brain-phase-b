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
  SQL (also its integer division, per dialect). Any other additive expression that mixes aggregates is skipped;
- semi_additive measures (`last`, `latest_snapshot`; first / avg are refused by the loader) are translated as the
  plain SUM they are made of. A bare SUM over snapshot dates is WRONG, so the engine never sends that query: it
  asks Cube for the SUM at the native (day) grain and picks the snapshot rows in a hand-built outer query
  (phase_b.engine.semi_additive). A semi-additive measure whose expression is not a plain SUM is skipped;
- everything not translatable is listed in `skipped`, never silently turned into something else.

Hidden members: `public: false` only hides a member from Cube's /meta listing; Cube still lets a view include
it and a queryRewrite filter on it. Hiding from users is enforced by (1) this translator never emitting an
rls__ member in a user query, (2) server.js refusing any user-supplied rls__ member.
"""
from __future__ import annotations

import calendar as _cal
import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import sqlglot
import yaml
from sqlglot import exp

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.contracts.s1_ext import DefaultFilter, TenantExt
from phase_b.index import policy

REL = {"ManyToOne": "many_to_one", "OneToMany": "one_to_many", "OneToOne": "one_to_one"}
DTYPE = {"String": "string", "Integer": "number", "Decimal": "number", "Boolean": "boolean"}
_AGG = {exp.Sum: "sum", exp.Avg: "avg", exp.Min: "min", exp.Max: "max", exp.Count: "count"}
_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_MARK = re.compile(r"__C__(\w+?)__E__")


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


def _cubeify(expr_sql: str, dialect: str) -> str:
    """Prefix every column of a model expression with {CUBE}. (quoted by the dialect)."""
    tree = sqlglot.parse_one(expr_sql, read=_sqlglot_dialect(dialect))

    def mark(node):
        if isinstance(node, exp.Column):
            if node.table:
                raise ValueError("qualified column in a model expression")
            return exp.Var(this=f"__C__{node.name}__E__")
        return node

    tree = tree.transform(mark)
    out = tree.sql(dialect=_sqlglot_dialect(dialect))
    return _MARK.sub(lambda m: "{CUBE}." + _qcol(m.group(1), dialect), out)


def _unparen(node):
    while isinstance(node, exp.Paren):
        node = node.this
    return node


def _nonzero_number(node) -> bool:
    node = _unparen(node)
    if not (isinstance(node, exp.Literal) and not node.is_string):
        return False
    try:
        return float(node.this) != 0
    except ValueError:
        return False


def _scaled_sum(tree):
    """The SUM node of `SUM(x) / c`, `SUM(x) * c` or `c * SUM(x)` (c a non-zero numeric literal), else None."""
    node = _unparen(tree)
    if isinstance(node, exp.Div):
        pairs = [(node.left, node.right)]
    elif isinstance(node, exp.Mul):
        pairs = [(node.left, node.right), (node.right, node.left)]
    else:
        return None
    for agg, const in pairs:
        agg = _unparen(agg)
        if type(agg) is exp.Sum and not isinstance(agg.this, exp.Distinct) and _nonzero_number(const):
            return agg
    return None


def _is_plain_column(expr_sql: str) -> str | None:
    try:
        tree = sqlglot.parse_one(expr_sql)
    except Exception:
        return None
    return tree.name if isinstance(tree, exp.Column) and not tree.table else None


# ---------------------------------------------------------------- the model
class _Build:
    def __init__(self, manifest: dict, dialect: str):
        self.info = policy.get_model(manifest)
        self.m = self.info._m
        self.dialect = dialect
        self.skipped: list[tuple[str, str]] = []         # (member id, reason)
        self.kind: dict[str, str] = {}                   # member id -> measure | dimension | time

    def measure(self, ds: str, met: dict, mid: str) -> list[dict]:
        ext = self.m.metric_ext[mid]
        name = met["name"]
        if ext.additivity == "semi_additive" and ext.semi_additive_rule not in ("last", "latest_snapshot"):
            self.skipped.append((mid, "semi_additive_rule_not_supported"))
            return []
        try:
            tree = sqlglot.parse_one(met["expression"]["sql"], read=_sqlglot_dialect(self.dialect))
        except Exception:
            self.skipped.append((mid, "expression_not_parsed"))
            return []
        meta = {"additivity": ext.additivity, **({"unit": ext.unit} if ext.unit else {}),
                **({"semi_additive_rule": ext.semi_additive_rule} if ext.additivity == "semi_additive" else {})}
        direct = self._aggregate(tree, name, meta)
        if ext.additivity == "semi_additive" and (direct is None or direct["type"] != "sum"):
            self.skipped.append((mid, "semi_additive_not_a_sum"))
            return []
        if direct is not None:
            self.kind[mid] = "measure"
            return [direct]
        aggs = list(tree.find_all(exp.AggFunc))
        if ext.additivity == "additive" and aggs and _scaled_sum(tree) is not None:
            return self._number(tree, aggs, name, mid, meta)
        if not aggs or ext.additivity == "additive":
            self.skipped.append((mid, "not_an_aggregate" if not aggs else "compound_additive_expression"))
            return []
        # a ratio or other non-additive expression: number measure over hidden helper measures
        return self._number(tree, aggs, name, mid, meta)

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
        kind = next((v for k, v in _AGG.items() if type(node) is k), None)
        if kind is None:
            return None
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
            return {"name": f["name"], "sql": sql, "type": "time"}
        self.kind[mid] = "dimension"
        return {"name": f["name"], "sql": sql, "type": DTYPE.get(f.get("datatype"), "string")}


def _pk_sql(cols: list[str], dialect: str) -> str:
    if len(cols) == 1:
        return "{CUBE}." + _qcol(cols[0], dialect)
    sep = " + '|' + " if dialect == "tsql" else " || '|' || "
    cast = "CAST({CUBE}.%s AS NVARCHAR(4000))" if dialect == "tsql" else "CAST({CUBE}.%s AS TEXT)"
    return sep.join(cast % _qcol(c, dialect) for c in cols)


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
        pk = d.get("primary_key") or []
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
        cubes[ds] = cube

    edges: dict[str, list[str]] = {}
    for r in m.doc.get("relationships", []):
        on = " AND ".join(f"{{CUBE}}.{_qcol(a, dialect)} = {{{r['to']}}}.{_qcol(c, dialect)}"
                          for a, c in zip(r["from_columns"], r["to_columns"]))
        cubes[r["from"]]["joins"].append({"name": r["to"], "relationship": REL[r["cardinality"]], "sql": on})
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
def _add_months(d: date, n: int) -> date:
    mi = d.year * 12 + d.month - 1 + n
    y, mo = divmod(mi, 12)
    return date(y, mo + 1, min(d.day, _cal.monthrange(y, mo + 1)[1]))


_UNIT_MONTHS = {"month": 1, "quarter": 3, "half": 6, "year": 12}


def _unit_start(unit: str, d: date, week_start: str, fy_month: int) -> date:
    if unit == "day":
        return d
    if unit == "week":
        return d - timedelta(days=(d.weekday() - _DAYS.index(week_start)) % 7)
    u = _UNIT_MONTHS[unit]
    fm = d.year * 12 + d.month - 1 - (fy_month - 1)
    sm = fm - fm % u + (fy_month - 1)
    y, mo = divmod(sm, 12)
    return date(y, mo + 1, 1)


def _shift(unit: str, d: date, n: int) -> date:
    if unit == "day":
        return d + timedelta(days=n)
    if unit == "week":
        return d + timedelta(days=7 * n)
    return _add_months(d, n * _UNIT_MONTHS[unit])


def resolve_range(tr: TimeRange, tenant: TenantExt, today: date) -> tuple[date, date] | None:
    """(first day, last day) INCLUSIVE, or None for all_time. IR `absolute.end` is exclusive."""
    cal = tenant.calendar
    if cal.type in ("4-4-5", "4-5-4", "5-4-4"):
        raise UnsupportedIR("deferred_feature:retail_calendar")
    if tr.kind == "all_time":
        return None
    if tr.kind == "absolute":
        return tr.start, tr.end - timedelta(days=1)
    fy = cal.fiscal_year_start_month if tr.calendar == "fiscal" else 1
    cur = _unit_start(tr.unit, today, cal.week_start, fy)
    if tr.anchor == "completed":
        end_excl = _shift(tr.unit, cur, -tr.offset)
        return _shift(tr.unit, end_excl, -tr.n), end_excl - timedelta(days=1)
    if tr.anchor == "to_date":
        return _shift(tr.unit, cur, -(tr.n - 1) - tr.offset), _shift(tr.unit, today, -tr.offset)
    end = _shift(tr.unit, today, -tr.offset)                         # rolling: n units ending today
    return _shift(tr.unit, end, -tr.n) + timedelta(days=1), end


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
        if op in ("eq", "in") or op == "between":
            if op == "between":
                lo, hi = values
                return [{"member": member, "operator": "inDateRange", "values": [_val(lo), _val(hi)]}]
            return [{"member": member, "operator": "inDateRange", "values": [v, v]} for v in vals[:1]]
        if op in _TIME_OP:
            return [{"member": member, "operator": _TIME_OP[op], "values": vals[:1]}]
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


def _default_filters(info: policy.ModelInfo, view: str, ir_members: set[str]) -> list[Filter]:
    out = []
    for df in info.views[view].ext.default_filters:
        df: DefaultFilter
        if df.overridable and df.filter.member in ir_members:
            continue
        out.append(df.filter)
    return out


def ir_to_cube_query(ir: IRv1, manifest: dict, tenant: TenantExt | None = None, *, today: date | None = None,
                     slice_filters: bool = True, timezone: str | None = None,
                     dialect: str = "postgres") -> dict:
    """The Cube query for one IR (the base query; compare / rank / share are Step 3c).

    - raises SchemaDrift for a member that is not in the compiled model of the view;
    - the view's default filters are applied (an overridable one only if the IR has no filter on that member;
      a non-overridable one always) and the view's default time range when the IR has no time;
    - `slice_filters=False` drops the IR's own filters only (SEC-9: the unfiltered share denominator keeps
      the time range, the view's non-overridable default filters and, in the engine, the RLS predicate)."""
    info = policy.get_model(manifest)
    tenant = tenant or info.tenant
    if ir.view not in info.views:
        raise SchemaDrift(f"view:{ir.view}")
    _, built = _to_cube(manifest, dialect)
    skipped = dict(built.skipped)
    avail = {mid for mid in info.view_members(ir.view) if mid in built.kind}
    view = ir.view

    def ref(mid: str) -> str:
        if mid not in avail:
            if mid in skipped:
                raise UnsupportedMember(skipped[mid], mid)
            raise SchemaDrift(mid)
        ds, nm = mid.split(".", 1)
        return f"{view}.{member_name(ds, nm)}"

    q: dict[str, Any] = {"measures": [ref(x) for x in ir.measures], "dimensions": [ref(x) for x in ir.dimensions]}
    ir_filters = list(ir.filters) if slice_filters else []
    filters: list[dict] = []
    for f in [*_default_filters(info, view, {f.member for f in ir.filters}), *ir_filters]:
        filters.extend(_filter(f, ref(f.member), _is_time_member(info, f.member)))
    if filters:
        q["filters"] = filters
    tr = ir.time
    if tr is None:
        tr = info.views[view].ext.default_time_range
    time_dim = (tr.time_dim if tr is not None and tr.time_dim else None) or info.views[view].ext.default_time_dim
    rng = resolve_range(tr, tenant, today or datetime.now(ZoneInfo(tenant.calendar.timezone)).date()) if tr else None
    if rng is not None or ir.time_grain:
        td: dict[str, Any] = {"dimension": ref(time_dim)}
        if ir.time_grain:
            td["granularity"] = ir.time_grain
        if rng is not None:
            td["dateRange"] = [rng[0].isoformat(), rng[1].isoformat()]
        q["timeDimensions"] = [td]
    if ir.order_by:
        q["order"] = [[ref(mid), d] for mid, d in ir.order_by if "." in mid]   # derived columns: Step 3c
    if ir.limit is not None:
        q["limit"] = ir.limit
    tz = timezone or info.views[view].ext.timezone or tenant.calendar.timezone
    # A Date column has no time of day: the range is already LOCAL calendar dates (resolve_range used the user or
    # tenant zone for "today"), so Cube must not shift it again. Zone conversion stays for timestamp columns.
    time_members = {time_dim} if "timeDimensions" in q else set()
    time_members |= {f.member for f in ir.filters if _is_time_member(info, f.member)}
    if time_members and all(str(info.field_datatype(m) or "").lower() == "date" for m in time_members):
        tz = "UTC"
    if tz and tz != "UTC":
        q["timezone"] = tz
    return q
