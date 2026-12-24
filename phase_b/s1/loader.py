"""S1 loader (spec 4.4, 4.5): parse, refuse deferred features, run the checks, build a report.

Order: Ossie validation -> document shape and CEPHEI contracts -> refusals and reference checks
that need no warehouse statement -> checks through the runner (members, grain keys, joins,
measures, shared dimensions). Nothing is published here; `publish` is a separate call, so any
refusal publishes nothing. Every bad input gives a coded LoaderRefusal. Details name fields and
counts; they never hold data values.
"""
from __future__ import annotations

import math
import copy
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import psycopg
import sqlglot
import yaml
from pydantic import ValidationError
from sqlglot import exp

from phase_b.config import LIMITS
from phase_b.contracts.ident import Ident
from phase_b.contracts.s1_ext import (
    CalculatedRule, DatasetExt, DimensionExt, FieldExt, GlossaryTerm, LevelList, MeasureExt, TenantExt, TimeDimExt,
    ViewSpec,
)
from phase_b.s1 import item_checks, measure_shapes, value_meaning
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from phase_b.s1.ossie import VENDOR_NAME, validate_ossie
from phase_b.s1.fabric_runner import FabricError

_QUERY_FAILED = ("fabric_query_failed", "warehouse_query_failed")  # a statement failed; the model is at fault
from phase_b.s1.runner import SqlRunner

# server errors whose message names only schema objects (safe to show); all others: class only
_SCHEMA_ERRORS = (
    psycopg.errors.UndefinedColumn, psycopg.errors.UndefinedTable,
    psycopg.errors.UndefinedFunction, psycopg.errors.UndefinedObject,
    psycopg.errors.AmbiguousColumn, psycopg.errors.SyntaxError,
    psycopg.errors.DatatypeMismatch, psycopg.errors.GroupingError,
)
# Fabric (SQLSTATE): invalid column, invalid object, syntax / access (these name objects only);
# a conversion error (22xxx) can quote a data value, so its message is never shown
_FABRIC_SCHEMA_STATES = ("42S22", "42S02", "42S01", "42000")


@dataclass
class LoadItem:
    name: str
    status: Literal["ok", "skipped_unverified"]
    evidence: str


@dataclass
class LoadReport:
    model: dict                      # the validated Ossie document, derived flags set
    items: list[LoadItem] = field(default_factory=list)
    blockers: list[item_checks.Blocker] = field(default_factory=list)     # these stop `publish`, not the load


def _refuse(code: str, **detail) -> LoaderRefusal:
    return LoaderRefusal(code, detail)


# ---------- helpers ----------
def _wrap(sql: str) -> str:
    """A model expression goes in parentheses on its own lines: a `--` comment cannot hide
    the rest of the statement."""
    return f"(\n{sql}\n)"


def _q(ident: Ident, dialect: str) -> str:
    return ident.quoted(dialect)


def _qcol(name: str, dialect: str) -> str:
    if dialect == "tsql":
        return "[" + name.replace("]", "]]") + "]"
    return '"' + name.replace('"', '""') + '"'


@contextmanager
def _guard(code: str, **ctx):
    """Turn a server error (or an unparseable model expression) into the check's own code."""
    try:
        yield
    except psycopg.Error as e:
        detail = {**ctx, "error_class": type(e).__name__}
        if isinstance(e, _SCHEMA_ERRORS) and e.diag.message_primary:
            detail["message"] = e.diag.message_primary
        raise LoaderRefusal(code, detail) from None
    except FabricError as e:
        if e.code not in _QUERY_FAILED:   # connection and settings errors are not the model's
            raise
        d = e.detail if isinstance(e.detail, dict) else {}
        detail = {**ctx, "error_class": d.get("error_class"), "sqlstate": d.get("sqlstate")}
        if d.get("sqlstate") in _FABRIC_SCHEMA_STATES and d.get("message"):
            detail["message"] = d["message"]
        raise LoaderRefusal(code, detail) from None
    except ReadOnlyViolation as e:
        if e.code != "sql_parse_failed":
            raise
        raise LoaderRefusal(code, {**ctx, "error_class": "sql_parse_failed"}) from None


def _ext(entity: dict, where: str, required: bool = True) -> dict:
    found = [e for e in entity.get("nonportable_extensions", [])
             if e.get("vendor_name") == VENDOR_NAME]
    if len(found) > 1:
        raise _refuse("cephei_ext_invalid", where=where, reason="more than one CEPHEI entry")
    if not found:
        if required:
            raise _refuse("cephei_ext_missing", where=where)
        return {}
    return found[0]["data"]


def _parse(model, data, where: str):
    try:
        return model.model_validate(data)
    except ValidationError as e:
        locs = sorted({".".join(str(p) for p in err["loc"]) for err in e.errors()})
        raise _refuse("cephei_ext_invalid", where=where, fields=locs) from None


def _only_keys(data: dict, allowed: set[str], where: str, required: set[str] = frozenset()):
    unknown = sorted(set(data) - allowed)
    missing = sorted(required - set(data))
    if unknown or missing:
        raise _refuse("cephei_ext_invalid", where=where, unknown_keys=unknown,
                      missing_keys=missing)


# ---------- the parsed model ----------
_QUOTED = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"")
_BRACKET_NAME = re.compile(r"(?<![\w\])'])(?<!\bARRAY )\[(?!\s*(?:\d+\s*[\]:,]|\]))", re.IGNORECASE)


def _written_dialect(doc: dict) -> str:
    """The dialect of the expressions of a model that comes without one: at question time only the document is there. A
    name in brackets, `[net amount]`, is T-SQL; a Postgres array or subscript (`ARRAY[a]`, `tags[1]`) is not. Without
    such a name both dialects read the expressions alike."""
    items = [i for d in doc["datasets"] for key in ("fields", "metrics") for i in d.get(key) or []]
    found = any(_BRACKET_NAME.search(_QUOTED.sub("''", i["expression"]["sql"])) for i in items)
    return "tsql" if found else "postgres"


class _Model:
    def __init__(self, doc: dict, dialect: str | None = None):
        """`dialect`: of the warehouse, when the caller knows it (the loader); else read from the document."""
        self.doc = doc
        self._document_shape()
        self.dialect = dialect or _written_dialect(doc)
        data = _ext(doc, "model")
        _only_keys(data, {"tenant", "views", "glossary", "levels", "calculated_rules"}, "model", {"tenant", "views"})
        self.tenant = _parse(TenantExt, data["tenant"], "model.tenant")
        if not isinstance(data["views"], list):
            raise _refuse("cephei_ext_invalid", where="model.views", reason="not a list")
        self.views = [_parse(ViewSpec, v, "model.views") for v in data["views"]]
        lists = {}
        for key, contract in (("glossary", GlossaryTerm), ("levels", LevelList), ("calculated_rules", CalculatedRule)):
            if not isinstance(data.get(key, []), list):
                raise _refuse("cephei_ext_invalid", where=f"model.{key}", reason="not a list")
            lists[key] = [_parse(contract, v, f"model.{key}") for v in data.get(key, [])]
        self.glossary, self.levels, self.rules = lists["glossary"], lists["levels"], lists["calculated_rules"]
        self.ds: dict[str, dict] = {}
        self.ds_ext: dict[str, DatasetExt] = {}
        self.fields: dict[str, dict] = {}                 # "ds.field" -> field dict
        self.field_ext: dict[str, dict] = {}              # parsed FieldExt / DimensionExt / TimeDimExt
        self.metrics: dict[str, dict] = {}                # "ds.metric" -> metric dict
        self.metric_ext: dict[str, MeasureExt] = {}
        for d in doc["datasets"]:
            name = d["name"]
            self.ds[name] = d
            self.ds_ext[name] = _parse(DatasetExt, _ext(d, name), name)
            for f in d.get("fields", []):
                mid = f"{name}.{f['name']}"
                self.fields[mid] = f
                raw = _ext(f, mid, required=False)
                _only_keys(raw, {"field", "dimension", "time_dimension"}, mid)
                self.field_ext[mid] = {
                    "field": _parse(FieldExt, raw["field"], mid) if "field" in raw else None,
                    "dimension": _parse(DimensionExt, raw["dimension"], mid)
                    if "dimension" in raw else None,
                    "time": _parse(TimeDimExt, raw["time_dimension"], mid)
                    if "time_dimension" in raw else None,
                }
            for met in d.get("metrics", []):
                mid = f"{name}.{met['name']}"
                self.metrics[mid] = met
                self.metric_ext[mid] = _parse(MeasureExt, _ext(met, mid), mid)
        self._default_filters_in_words()

    def _default_filters_in_words(self) -> None:
        """VAL-12, VAL-13: an area filter may hold stored values. Everybody who reads the parsed filter gets the words,
        so B6, the texts and a follow-up see one and the same filter. The document is not changed."""
        for view in self.views:
            for df in view.ext.default_filters:
                ext = self.field_ext.get(df.filter.member)
                dim = ext["dimension"] if ext is not None and ext["time"] is None else None
                if dim is not None and df.filter.op not in value_meaning.ORDER_OPS:     # an order is refused at the question
                    df.filter = value_meaning.filter_in_words(dim.dirty_value_map, df.filter)

    def _document_shape(self) -> None:
        """Duplicate names, string sources and expressions without `sql`."""
        seen: set[str] = set()
        for d in self.doc["datasets"]:
            if d["name"] in seen:
                raise _refuse("duplicate_name", kind="dataset", name=d["name"])
            seen.add(d["name"])
            if isinstance(d["source"], str):
                raise _refuse("string_source_not_supported", dataset=d["name"])
            names: set[str] = set()
            for kind, items in (("field", d.get("fields", [])), ("metric", d.get("metrics", []))):
                for item in items:
                    if item["name"] in names:      # fields and metrics share one namespace
                        raise _refuse("duplicate_name", kind=kind, dataset=d["name"],
                                      name=item["name"])
                    names.add(item["name"])
                    if "sql" not in item["expression"]:
                        raise _refuse("expression_sql_missing", dataset=d["name"],
                                      member=item["name"])
        rels: set[str] = set()
        for r in self.doc.get("relationships", []):
            if r["name"] in rels:
                raise _refuse("duplicate_name", kind="relationship", name=r["name"])
            rels.add(r["name"])

    # --- SQL building (model expressions are always wrapped) ---
    def table(self, ds: str) -> str:
        return _q(self.ds_ext[ds].ident, self.dialect)

    def expr(self, ds: str, name: str) -> str:
        return _wrap(self.fields[f"{ds}.{name}"]["expression"]["sql"])

    def projection(self, ds: str) -> str:
        return ", ".join(f"{_wrap(f['expression']['sql'])} AS {_qcol(f['name'], self.dialect)}"
                         for f in self.ds[ds].get("fields", []))


# ---------- refusals and reference checks that need no warehouse statement ----------
def _refuse_deferred(m: _Model) -> None:
    from phase_b.engine import capabilities         # local: it imports the policy index, which imports this module
    t = m.tenant
    if t.calendar.type in ("4-4-5", "4-5-4", "5-4-4"):
        raise _refuse("deferred_feature:retail_calendar", field="calendar.type",
                      value=t.calendar.type)
    if t.min_group_size > 1 and (code := capabilities.setting("min_group_size")):
        raise _refuse(code, field="min_group_size")
    for mid, ext in m.field_ext.items():
        if ext["dimension"] is not None and ext["dimension"].pii in ("mask", "allow_aggregate_only"):
            code = capabilities.setting(f"pii:{ext['dimension'].pii}")
            if code:
                raise _refuse(code, field="pii", member=mid)
    if t.warehouse_policy.max_bytes_scanned is not None:
        raise _refuse("deferred_feature:max_bytes_scanned",
                      field="warehouse_policy.max_bytes_scanned")
    grants = list(t.row_grants) + [g for r in t.roles for g in r.deny_rules]
    if any(g.value_source == "entitlement_table" for g in grants):
        raise _refuse("deferred_feature:entitlement_rls", field="value_source=entitlement_table")
    for r in t.roles:
        if r.column_masks:
            raise _refuse("deferred_feature:column_mask", field="column_masks", role=r.name)
    for mid, ext in m.metric_ext.items():
        code = ext.semi_additive_rule and capabilities.setting(f"semi_additive_rule:{ext.semi_additive_rule}")
        if code:
            raise _refuse(code, field="semi_additive_rule", member=mid)


def _refuse_unsupported_measures(m: _Model) -> None:
    """Every measure must be one shape of the shared list (measure_shapes), the list the Cube translator compiles;
    so a published model never holds a measure the engine cannot query. No warehouse statement."""
    for mid, met in m.metrics.items():
        ext = m.metric_ext[mid]
        shape = measure_shapes.classify(met["expression"]["sql"], ext.additivity, ext.semi_additive_rule,
                                        m.dialect)
        if shape.kind is None:
            raise _refuse(measure_shapes.REFUSAL_CODE, member=mid, reason=shape.reason,
                          explanation=measure_shapes.REASONS[shape.reason],
                          supported=sorted(measure_shapes.SHAPES))


def _refuse_untranslatable(m: _Model) -> None:
    """Model forms the Cube translator cannot compile, refused at publish with a clear code (no warehouse statement):
    a qualified column (`t.col`) in a field or measure expression, and a view dataset or member dataset that is not
    reachable from the view's first dataset along the relationships (from -> to)."""
    read = measure_shapes.sqlglot_dialect(m.dialect)
    for mid, item in (*m.fields.items(), *m.metrics.items()):
        try:
            tree = sqlglot.parse_one(item["expression"]["sql"], read=read)
        except Exception:       # noqa: BLE001 - parse failures are refused by the shape check / translate gate
            continue
        col = next((c for c in tree.find_all(exp.Column) if c.table), None) if tree is not None else None
        if col is not None:
            raise _refuse("qualified_column_in_expression", member=mid, column=f"{col.table}.{col.name}")
    edges: dict[str, set[str]] = {}
    for rel in m.doc.get("relationships", []):
        edges.setdefault(rel["from"], set()).add(rel["to"])
    for v in m.views:
        root = v.datasets[0]
        seen, todo = {root}, [root]
        while todo:
            for n in edges.get(todo.pop(0), ()):
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        member_ds = [mid.split(".", 1)[0] for mid in (*v.measures, *v.dimensions, *v.time_dimensions)]
        for ds in (*v.datasets, *member_ds):
            if ds not in seen:
                raise _refuse("view_dataset_not_reachable", view=v.name, dataset=ds, root=root)


def _translate_gate(m: _Model) -> None:
    """The load is refused when the Cube translator skips or raises on anything of the model (in the load's
    dialect). It translates a COPY: policy.get_model caches by document identity, and the loader's document is
    changed later (row policy)."""
    from phase_b.engine.cube import translate          # local: the engine is not needed to import the loader
    try:
        skipped = translate.model_skipped(copy.deepcopy(m.doc), m.dialect)
    except Exception as e:      # noqa: BLE001 - any translator failure refuses the load; the class and code only
        raise _refuse("translate_gate_failed", error_class=type(e).__name__,
                      error_code=getattr(e, "code", None)) from None
    if skipped:
        raise _refuse("translate_gate_failed",
                      skipped=[{"member": mid, "reason": reason} for mid, reason in skipped])


def _not_found(**detail) -> LoaderRefusal:
    return LoaderRefusal("member_not_found", detail)


def _check_page(m: _Model, v) -> None:
    """PAGE-2 to PAGE-5: a named member is in the area and has the right kind; a dimension has no personal data."""
    page = v.ext.page
    if page is None:
        return
    if page.main_measure is not None and page.main_measure not in v.measures:
        raise _not_found(view=v.name, page_setting="main_measure", member=page.main_measure)
    for setting in ("ranking_dimension", "split_dimension", "filter_dimension"):
        mid = getattr(page, setting)
        if mid is None:
            continue
        if mid not in v.dimensions:
            raise _not_found(view=v.name, page_setting=setting, member=mid)
        ext = m.field_ext[mid]["dimension"]
        if ext is not None and ext.pii != "allow":
            raise _refuse("personal_data_not_allowed_here", view=v.name, page_setting=setting, member=mid)


def _refuse_inconsistent(m: _Model) -> None:
    for mid, ext in m.metric_ext.items():
        for col in (ext.currency_column, ext.unit_column):
            if col and f"{mid.split('.', 1)[0]}.{col}" not in m.fields:      # CUR-1: a field of its own dataset
                raise _refuse("guard_column_not_found", member=mid, column=col)
    for name, d in m.ds.items():
        ext = m.ds_ext[name]
        if d["source"].get("identifier") != ext.ident.parts:
            raise _refuse("ident_mismatch", dataset=name, ossie=d["source"].get("identifier"),
                          cephei=ext.ident.parts)
        if d.get("metrics") and not ext.grain_keys:
            raise _refuse("grain_keys_required", dataset=name)
        if ext.accepted_repeated_grain_rows is not None and not ext.grain_keys:
            # Spec 16.8: the declared surplus has no meaning without a grain key. Static check:
            # it fires before any warehouse statement.
            raise _refuse("accepted_rows_without_grain_key", dataset=name,
                          declared=ext.accepted_repeated_grain_rows)
        if ext.grain_keys and d.get("primary_key") and \
                set(ext.grain_keys) != set(d["primary_key"]):
            raise _refuse("grain_key_mismatch", dataset=name, primary_key=d["primary_key"],
                          grain_keys=ext.grain_keys)
        for k in [*ext.grain_keys, *d.get("primary_key", [])]:
            if f"{name}.{k}" not in m.fields:
                raise _not_found(dataset=name, key=k)
        if ext.freshness_column and f"{name}.{ext.freshness_column}" not in m.fields:
            raise _not_found(dataset=name, freshness_column=ext.freshness_column)
    for mid, met in m.metrics.items():
        ext = m.metric_ext[mid]
        if item_checks.direction_conflict(met, ext):
            raise _refuse("direction_mismatch", member=mid, higher_is_better=ext.higher_is_better,
                          desired_direction=ext.desired_direction,
                          ossie_direction=(met.get("extended_metadata") or {}).get("desired_direction"))
        ds = mid.split(".", 1)[0]
        for part in ext.ratio or ():
            if (part if "." in part else f"{ds}.{part}") not in m.metrics:
                raise _not_found(member=mid, ratio=part)
        for ref in list(ext.drivers) + [b for b in ext.benchmarks if isinstance(b, str)]:
            if ref not in m.metrics and ref not in m.fields:
                raise _not_found(member=mid, reference=ref)
    for rel in m.doc.get("relationships", []):
        for side, cols in (("from", "from_columns"), ("to", "to_columns")):
            if rel[side] not in m.ds:
                raise _not_found(relationship=rel["name"], dataset=rel[side])
            for c in rel[cols]:
                if f"{rel[side]}.{c}" not in m.fields:
                    raise _not_found(relationship=rel["name"], dataset=rel[side], column=c)
    view_names = {v.name for v in m.views}
    for v in m.views:
        if v.name in m.ds:           # the engine has one name space for both: no query of the model would compile
            raise _refuse("area_named_like_dataset", view=v.name)
        for ds in v.datasets:
            if ds not in m.ds:
                raise _not_found(view=v.name, dataset=ds)
        pools = ((v.measures, m.metrics), (v.dimensions, m.fields), (v.time_dimensions, m.fields))
        for lst, pool in pools:
            for mid in lst:
                if mid not in pool or mid.split(".", 1)[0] not in v.datasets:
                    raise _not_found(view=v.name, member=mid)
        for mid in [v.ext.default_time_dim, *v.ext.alternate_time_dims]:
            if mid not in v.time_dimensions:
                raise _not_found(view=v.name, time_dimension=mid)
        for mid in v.ext.default_kpis:
            if mid not in v.measures:
                raise _refuse("default_kpi_not_a_measure", view=v.name, member=mid)
        _check_page(m, v)
    t = m.tenant
    if t.default_view is not None and t.default_view not in view_names:
        raise _not_found(default_view=t.default_view)
    roles = {r.name for r in t.roles}
    known = {tuple(e.ident.parts): n for n, e in m.ds_ext.items()}
    for r in t.roles:
        for view in r.allowed_views or []:
            if view not in view_names:
                raise _not_found(role=r.name, allowed_view=view)
        for mid in r.column_blocks:
            if mid not in m.fields and mid not in m.metrics:
                raise _not_found(role=r.name, column_block=mid)
    for r in t.roles:
        for g in r.deny_rules:       # a rule applies to the role it is listed under (L9)
            if g.role != r.name:
                raise _refuse("deny_rule_role_mismatch", listed_role=r.name, rule_role=g.role)
    for g in list(t.row_grants) + [g for r in t.roles for g in r.deny_rules]:
        if g.role not in roles:
            raise _not_found(row_grant_role=g.role)
        ds = known.get(tuple(g.dataset.parts))
        if ds is None:   # fail closed: a policy on nothing is a mistake
            raise _not_found(row_grant_dataset=g.dataset.parts)
        if f"{ds}.{g.column}" not in m.fields:
            raise _not_found(row_grant_dataset=ds, row_grant_column=g.column)


def _derive_row_policy(m: _Model) -> None:
    t = m.tenant
    touched = {tuple(g.dataset.parts) for g in t.row_grants}
    touched |= {tuple(g.dataset.parts) for r in t.roles for g in r.deny_rules}
    for name, d in m.ds.items():
        _ext(d, name)["row_policy_governed"] = tuple(m.ds_ext[name].ident.parts) in touched


# ---------- warehouse checks ----------
class _Run:
    """The runner with this load's effective limits (the runner itself is never changed)."""

    def __init__(self, runner: SqlRunner, budget: int, timeout: int):
        self._runner, self._budget, self._timeout = runner, budget, timeout
        self.dialect = getattr(runner, "dialect", "postgres")

    def __call__(self, sql: str) -> list[tuple]:
        return self._runner.run(sql, budget=self._budget, timeout_seconds=self._timeout)

    def categories(self, probes: list[tuple[str, str]]) -> list[str]:
        """Type category of each (quoted table, expression); the runner knows its dialect."""
        return self._runner.type_categories(probes, budget=self._budget,
                                            timeout_seconds=self._timeout)


def _rows(run: _Run, n: int | None) -> tuple[str, str]:
    """(prefix after SELECT, suffix after the source) that cap a SELECT at n rows:
    `TOP n` on T-SQL, `LIMIT n` on Postgres. n None: no cap."""
    if n is None:
        return "", ""
    return (f"TOP {n} ", "") if run.dialect == "tsql" else ("", f" LIMIT {n}")


def _sample_rows(sample: bool) -> int | None:
    return LIMITS.loader_sample_rows if sample else None


def _dups(run: _Run, table: str, exprs: list[str], not_null: bool, sample: bool) -> int:
    """Surplus rows among repeated keys (rows - distinct keys). The sample is read once."""
    top, limit = _rows(run, _sample_rows(sample))
    keys = ", ".join(f"{e} AS k{i}" for i, e in enumerate(exprs))
    names = ", ".join(f"k{i}" for i in range(len(exprs)))
    where = " WHERE " + " AND ".join(f"k{i} IS NOT NULL" for i in range(len(exprs))) \
        if not_null else ""
    return run(
        f"SELECT CAST(COALESCE(SUM(c - 1), 0) AS BIGINT) FROM "
        f"(SELECT COUNT(*) AS c FROM (SELECT {top}{keys} FROM {table}{limit}) s{where} "
        f"GROUP BY {names}) g"
    )[0][0]


def _categories(run: _Run, probes: list[tuple[str, str]]) -> list[str]:
    """Type category of each (table, expression); one statement, built by the runner."""
    return run.categories(probes)


def _check_members(m: _Model, run: _Run, items: list[LoadItem]) -> None:
    for ds, d in m.ds.items():
        fields = d.get("fields", [])
        if not fields:
            items.append(LoadItem(f"members:{ds}", "ok", "no declared fields"))
            continue
        try:
            top, limit = _rows(run, 0)
            run(f"SELECT {top}{m.projection(ds)} FROM {m.table(ds)}{limit}")
        except (psycopg.Error, FabricError, ReadOnlyViolation) as first:
            if isinstance(first, ReadOnlyViolation) and first.code != "sql_parse_failed":
                raise
            if isinstance(first, FabricError) and first.code not in _QUERY_FAILED:
                raise
            for f in fields:   # find which member fails
                with _guard("member_not_found", member=f"{ds}.{f['name']}"):
                    run(f"SELECT {top}{_wrap(f['expression']['sql'])} "
                        f"FROM {m.table(ds)}{limit}")
            raise _not_found(dataset=ds) from None
        items.append(LoadItem(f"members:{ds}", "ok", f"{len(fields)} field(s) resolve"))


def _one_side_datasets(m: _Model) -> set[str]:
    out: set[str] = set()
    for rel in m.doc.get("relationships", []):
        card = rel.get("cardinality", "ManyToOne")
        if card in ("ManyToOne", "OneToOne"):
            out.add(rel["to"])
        if card in ("OneToMany", "OneToOne"):
            out.add(rel["from"])
    return out


def _null_rows(run: _Run, table: str, expr: str, sample: bool) -> int:
    top, limit = _rows(run, _sample_rows(sample))
    return run(f"SELECT CAST(COALESCE(SUM(CASE WHEN k IS NULL THEN 1 ELSE 0 END), 0) AS BIGINT) "
               f"FROM (SELECT {top}{expr} AS k FROM {table}{limit}) s")[0][0]


def _check_grain(m: _Model, run: _Run, sample: bool, items: list[LoadItem]) -> None:
    one_sides = _one_side_datasets(m)
    for ds, ext in m.ds_ext.items():
        # NULL is refused in grain keys and in the primary key of a "one" side (dimension key);
        # NULL foreign keys on fact tables are governed by the overlap check and null_policy.
        null_cols = list(ext.grain_keys)
        if ds in one_sides:
            null_cols += [k for k in m.ds[ds].get("primary_key", []) if k not in null_cols]
        if not null_cols:
            continue
        accepted = ext.accepted_repeated_grain_rows
        if ext.grain_keys:
            if accepted is not None:
                # Owner-accepted repeated rows (spec 16.8): measure on the FULL dataset, never a sample.
                with _guard("accepted_repeated_rows_changed", dataset=ds):
                    dup = _dups(run, m.table(ds), [m.expr(ds, k) for k in ext.grain_keys],
                                not_null=False, sample=False)
                if dup != accepted:
                    raise _refuse("accepted_repeated_rows_changed", dataset=ds,
                                  grain_keys=ext.grain_keys, declared=accepted, measured=dup)
            else:
                with _guard("grain_keys_not_unique", dataset=ds):
                    dup = _dups(run, m.table(ds), [m.expr(ds, k) for k in ext.grain_keys],
                                not_null=False, sample=sample)
                if dup:
                    raise _refuse("grain_keys_not_unique", dataset=ds,
                                  grain_keys=ext.grain_keys, duplicates=dup)
        for k in null_cols:
            with _guard("grain_key_null", dataset=ds, column=k):
                nulls = _null_rows(run, m.table(ds), m.expr(ds, k), sample)
            if nulls:
                raise _refuse("grain_key_null", dataset=ds, column=k, null_rows=nulls)
        if accepted is not None:
            evidence = (f"keys {null_cols}: {accepted} accepted repeated grain rows matched on the full "
                        f"dataset; no NULL in {'a sample of ' if sample else ''}the table")
        else:
            evidence = (f"keys {null_cols}: no duplicate and no NULL in "
                        f"{'a sample of ' if sample else ''}the table")
        items.append(LoadItem(f"grain:{ds}", "skipped_unverified" if sample else "ok", evidence))


def _check_joins(m: _Model, run: _Run, sample: bool, items: list[LoadItem]) -> None:
    for rel in m.doc.get("relationships", []):
        name, card = rel["name"], rel.get("cardinality", "ManyToOne")
        sides = {
            "from": (rel["from"], [m.expr(rel["from"], c) for c in rel["from_columns"]]),
            "to": (rel["to"], [m.expr(rel["to"], c) for c in rel["to_columns"]]),
        }
        with _guard("join_check_failed", relationship=name):
            cats = _categories(run, [(m.table(sides["from"][0]), e) for e in sides["from"][1]]
                               + [(m.table(sides["to"][0]), e) for e in sides["to"][1]])
            n = len(sides["from"][1])
            if cats[:n] != cats[n:]:
                raise _refuse("join_check_failed", relationship=name,
                              type_mismatch={"from": cats[:n], "to": cats[n:]})
            one_sides = {"ManyToOne": ["to"], "OneToMany": ["from"],
                         "OneToOne": ["from", "to"]}[card]
            for s in one_sides:   # the "one" side must not repeat the key (fan-out)
                ds, exprs = sides[s]
                try:        # always the full table: a key that repeats makes every total too high
                    dup = _dups(run, m.table(ds), exprs, not_null=True, sample=False)
                except ReadOnlyViolation as e:
                    if e.code != "statement_timeout":
                        raise
                    raise _refuse("join_key_check_timeout", relationship=name, one_side=ds,
                                  **e.detail) from None
                if dup:
                    raise _refuse("join_check_failed", relationship=name, duplicates=dup,
                                  one_side=ds)
            many, one = ("from", "to") if card in ("ManyToOne", "OneToOne") else ("to", "from")
            (m_ds, m_exprs), (o_ds, o_exprs) = sides[many], sides[one]
            top, limit = _rows(run, _sample_rows(sample))
            keys = ", ".join(f"{e} AS k{i}" for i, e in enumerate(m_exprs))
            onekeys = ", ".join(f"{e} AS j{i}" for i, e in enumerate(o_exprs))
            match = " AND ".join(f"o.j{i} = mk.k{i}" for i in range(len(m_exprs)))
            notnull = " AND ".join(f"k{i} IS NOT NULL" for i in range(len(m_exprs)))
            total, hit = run(   # the sample is read once; EXISTS is valid on both dialects
                f"SELECT COUNT(*), CAST(COALESCE(SUM(CASE WHEN EXISTS "
                f"(SELECT 1 FROM (SELECT {onekeys} FROM {m.table(o_ds)}) o WHERE {match}) "
                f"THEN 1 ELSE 0 END), 0) AS BIGINT) "
                f"FROM (SELECT DISTINCT * FROM (SELECT {top}{keys} FROM {m.table(m_ds)}{limit}) "
                f"src WHERE {notnull}) mk"
            )[0]
            overlap = (hit / total) if total else 1.0
            threshold = m.tenant.warehouse_policy.min_join_overlap
            if overlap < threshold:
                raise _refuse("join_check_failed", relationship=name, overlap=float(overlap),
                              overlap_percent=float(overlap) * 100, min_overlap=threshold)
        pct = _pct(overlap)
        items.append(LoadItem(
            f"join:{name}", "skipped_unverified" if sample else "ok",
            f"same type category; no key repeats on the one side (complete check); overlap {pct}"
            + (" (sampled)" if sample else "")))
        if overlap < 1:   # passes the tenant threshold, but the owner should know
            items.append(LoadItem(
                f"join_overlap_below_100:{name}", "ok",
                f"warning: overlap {pct} is below 100% (threshold {threshold * 100:.1f}%)"))


def _pct(overlap: float) -> str:
    """Percent text; a value below 1 never prints as 100.0% (floors to 2 decimals instead)."""
    if overlap < 1 and round(overlap * 100, 1) >= 100.0:
        return f"{math.floor(overlap * 10000) / 100:.2f}%"
    return f"{overlap * 100:.1f}%"


def _as_engine(sql: str, dialect: str) -> str:
    """A measure with its columns named as the engine names them (translate._cubeify): quoted, of table `t`."""
    from phase_b.engine.cube import translate          # local: the engine is not needed to import the loader
    try:
        if len(sqlglot.parse(sql, read=translate._sqlglot_dialect(dialect))) != 1:
            return sql                                  # the guard of the runner sees the whole text
        return translate._cubeify(sql, dialect, "t").replace("{t}.", "t.")
    except sqlglot.errors.SqlglotError:
        return sql                                      # the server, or the guard, refuses it


def _check_measures(m: _Model, run: _Run, sample: bool, items: list[LoadItem]) -> None:
    for mid, met in m.metrics.items():
        ds = mid.split(".", 1)[0]
        # sampling: proving that the SQL plans and runs is enough (no rows are read)
        top, limit = _rows(run, 0 if sample else None)
        inner = f"SELECT {top}* FROM {m.table(ds)}{limit}"      # the table's columns: a field name can differ
        try:
            measure = _as_engine(met["expression"]["sql"], m.dialect)
        except ValueError:                              # a column with a table name: the engine cannot read it
            raise _refuse("measure_check_failed", member=mid, error_class="qualified_column") from None
        with _guard("measure_check_failed", member=mid):
            run(f"SELECT {_wrap(measure)} FROM ({inner}) t")
        items.append(LoadItem(f"measure:{mid}", "ok", "the measure SQL runs"))


def _check_shared_dimensions(m: _Model, run: _Run, items: list[LoadItem]) -> None:
    used = {mid for v in m.views for mid in v.dimensions}      # only members a view uses
    groups: dict[str, list[str]] = {}
    for mid in sorted(used):
        dim = m.field_ext[mid]["dimension"]
        if dim is not None and dim.shared_dimension_id:
            groups.setdefault(dim.shared_dimension_id, []).append(mid)
    for sid, members in groups.items():
        with _guard("shared_dimension_type_mismatch", shared_dimension_id=sid):
            cats = _categories(run, [(m.table(x.split(".", 1)[0]), m.expr(*x.split(".", 1)))
                                     for x in members])
        if len(set(cats)) > 1:
            raise _refuse("shared_dimension_type_mismatch", shared_dimension_id=sid,
                          categories=dict(zip(members, cats)))
        items.append(LoadItem(f"shared_dimension:{sid}", "ok",
                              f"type category {cats[0]} in {len(members)} member(s)"))


def load(path_or_doc: str | Path | dict, runner: SqlRunner) -> LoadReport:
    """Return a LoadReport, or raise LoaderRefusal / OssieInvalid. Never publishes.

    The runner's connection is closed at the end (one connection per load)."""
    if isinstance(path_or_doc, dict):
        doc = copy.deepcopy(path_or_doc)
    else:
        doc = yaml.safe_load(Path(path_or_doc).read_text(encoding="utf-8"))
    validate_ossie(doc)
    m = _Model(doc, getattr(runner, "dialect", "postgres"))
    _refuse_deferred(m)
    _refuse_unsupported_measures(m)
    _refuse_inconsistent(m)
    item_checks.check_static(m)
    blocked = item_checks.blockers(m)
    _refuse_untranslatable(m)
    _translate_gate(m)

    policy = m.tenant.warehouse_policy
    run = _Run(runner, policy.loader_query_budget,
               min(LIMITS.loader_statement_timeout_seconds, policy.statement_timeout_seconds))
    sample = policy.loader_sampling
    items: list[LoadItem] = []
    try:
        _check_members(m, run, items)
        _check_grain(m, run, sample, items)
        _check_joins(m, run, sample, items)
        _check_measures(m, run, sample, items)
        _check_shared_dimensions(m, run, items)
        items += item_checks.check_values(m, run, sample, LoadItem, _rows)
    finally:
        runner.close()
    for v in m.views:
        items.append(LoadItem(f"default_kpis:{v.name}", "ok",
                              f"{len(v.ext.default_kpis)} KPI(s) are measures of the view"))
    from phase_b.s1.lineage import Lineage

    lineage = Lineage(m)
    for mid in sorted(lineage.invalid):
        items.append(LoadItem(f"column_parse:{mid}", "ok",
                              f"warning: could not parse SQL for {mid}. Blocked for all roles."))
    for role in m.tenant.roles:
        for mid in sorted(lineage.sums.intersection(role.column_blocks)):
            parts = lineage.inputs[mid]
            if len(parts) >= 2 and parts.isdisjoint(role.column_blocks):
                items.append(LoadItem(f"column_sum:{role.name}:{mid}", "ok",
                                      f"warning: {role.name} could reconstruct {mid} "
                                      f"by adding {', '.join(sorted(parts))}"))
    _derive_row_policy(m)
    from phase_b.flow.naming import wording_warnings
    from phase_b.index import policy as policy_index          # imports this module: only here

    for mid, code in wording_warnings(policy_index.ModelInfo(doc)):      # NAM-5: warnings, never a refusal
        items.append(LoadItem(f"wording:{code}:{mid}", "ok", f"warning: {code}"))
    return LoadReport(model=doc, items=items, blockers=blocked)
