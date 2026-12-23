"""Personal data of a model (item 18, spec 5): the ONE place that says which column is protected, which column names
one person, which number is a count of people and how small a group may be shown. The loader, the validator, the
engine, the indexes and "why" ask here. It reads the loader's parsed model (`_Model`); no warehouse.

- kind(member): `pii` of the model. The test is "is not allow", so a new kind is protected by default. A person key is
  `allow_aggregate_only` (PRV-21).
- keys: every declared `person_key`, every field on the same column, and every column that a relationship joins to one
  (PRV-20).
- counts(measure): the aggregates of the measure that count people (PRV-13, PRV-20)."""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

import sqlglot
from sqlglot import exp

from phase_b.contracts.ir import Having
from phase_b.s1 import measure_shapes

DEFAULT_SMALLEST_GROUP = 5            # PRV-14: the client did not set min_group_size
COUNT_ONLY = "allow_aggregate_only"
_DIALECTS = ("postgres", "tsql")
_OPEN_KINDS = ("allow", "hide")       # spec 5: these two stay as they are


@dataclass(frozen=True)
class Counts:
    """The people counts inside one measure. `direct`: the measure IS the count; else it is calculated from the
    aggregates with these indexes (the order of measure_shapes: the helper measures of the Cube model)."""
    direct: bool
    parts: tuple[int, ...]


def _parse(sql: str, dialect: str):
    try:
        return sqlglot.parse_one(sql, read=measure_shapes.sqlglot_dialect(dialect))
    except Exception:       # noqa: BLE001 - the shape checks and the translate gate refuse it with their own code
        return None


def _columns(sql: str) -> set[str]:
    """The columns of an expression in either dialect: at question time the dialect of the model is not known here."""
    trees = [t for t in (_parse(sql, d) for d in _DIALECTS) if t is not None]
    return {c.name.casefold() for t in trees for c in t.find_all(exp.Column)}


class Personal:
    def __init__(self, m):
        self._m = m
        self._reads = {mid: self._read_by_field(mid) for mid in m.fields}      # {(table, column)}
        self._declared = {mid for mid in m.fields if self._pii(mid) not in _OPEN_KINDS}
        self.keys = self._person_keys()
        self.has_protected = bool(self._declared)
        # 1 is "not set": it was the only value a model could have, and existing models write it down
        size = m.tenant.min_group_size
        self.smallest_group = size if size > 1 else DEFAULT_SMALLEST_GROUP if self.has_protected else 1
        # without a protected column and without a size of the client everything stays as it was (GEN-1)
        self.active = self.has_protected or self.smallest_group > 1

    # ---------------------------------------------------------------- columns
    def _pii(self, mid: str) -> str:
        ext = self._m.field_ext.get(mid)
        return ext["dimension"].pii if ext is not None and ext["dimension"] is not None else "allow"

    def _table(self, ds: str) -> tuple[str, ...]:
        return tuple(p.casefold() for p in self._m.ds_ext[ds].ident.parts)

    def _read_by_field(self, mid: str) -> frozenset:
        table = self._table(mid.split(".", 1)[0])
        return frozenset((table, c) for c in _columns(self._m.fields[mid]["expression"]["sql"]))

    def _person_keys(self) -> frozenset[str]:
        m = self._m
        found = {f"{mid.split('.', 1)[0]}.{e['dimension'].person_key}" for mid, e in m.field_ext.items()
                 if e["dimension"] is not None and e["dimension"].person_key is not None}
        found &= set(m.fields)                              # an unknown name is refused by its own load check
        joined = [(f"{r['from']}.{a}", f"{r['to']}.{b}") for r in m.doc.get("relationships", [])
                  for a, b in zip(r["from_columns"], r["to_columns"])]
        while True:
            columns = frozenset().union(*(self._reads[k] for k in found if len(self._reads[k]) == 1))
            more = {mid for mid, reads in self._reads.items() if reads & columns}
            more |= {b for a, b in joined if a in found} | {a for a, b in joined if b in found}
            more &= set(m.fields)
            if more <= found:
                return frozenset(found)
            found |= more

    def kind(self, mid: str) -> str:
        declared = self._pii(mid)
        return COUNT_ONLY if declared == "allow" and self.active and mid in self.keys else declared

    def protected(self, mid: str) -> bool:
        """Its values may not be shown, filtered, searched or listed. `hide` has its own refusal (policy)."""
        return self.kind(mid) not in _OPEN_KINDS

    def person_key(self, mid: str) -> str | None:
        """The field that names one person of a masked column."""
        ext = self._m.field_ext[mid]["dimension"]
        return None if ext is None or ext.person_key is None else f"{mid.split('.', 1)[0]}.{ext.person_key}"

    def first_letter(self, mid: str) -> bool:
        return self._m.field_ext[mid]["dimension"].mask_form == "first_letter"

    def open_copies(self) -> list[str]:
        """Open fields that read a column which another field protects (PRV-22)."""
        columns = frozenset().union(*(self._reads[mid] for mid in self._declared))
        return [mid for mid, reads in self._reads.items() if self.kind(mid) == "allow" and reads & columns]

    # ---------------------------------------------------------------- formulas
    def _is_one_of(self, ds: str, column: exp.Column, columns: frozenset) -> bool:
        """A formula names a field or a column of the table: both are checked."""
        name = column.name
        by_field = next((r for mid, r in self._reads.items() if mid.casefold() == f"{ds}.{name}".casefold()),
                        frozenset())
        return bool((by_field | {(self._table(ds), name.casefold())}) & columns)

    @cached_property
    def _protected_columns(self) -> frozenset:
        return frozenset().union(*(r for mid, r in self._reads.items() if self.protected(mid)))

    @cached_property
    def _people_columns(self) -> frozenset:
        """A distinct count of one of these is a count of people: everything that is not open."""
        return frozenset().union(*(r for mid, r in self._reads.items() if self.kind(mid) != "allow"))

    def shows_a_value(self, metric: str) -> bool:
        """PRV-3, PRV-23: the formula reads a protected column in another way than as the thing that is counted."""
        ds = metric.split(".", 1)[0]
        tree = _parse(self._m.metrics[metric]["expression"]["sql"], self._m.dialect)
        return tree is not None and any(self._is_one_of(ds, c, self._protected_columns) and not _counted(c)
                                        for c in tree.find_all(exp.Column))

    def _one_row_per_person(self, ds: str, snapshot: bool) -> bool:
        d = self._m.ds[ds]
        for keys in (d.get("primary_key") or [], self._m.ds_ext[ds].grain_keys):
            rest = [k for k in keys if not (snapshot and self._is_time(f"{ds}.{k}"))]
            if len(rest) == 1 and f"{ds}.{rest[0]}" in self.keys:
                return True
        return False

    def _is_time(self, mid: str) -> bool:
        ext = self._m.field_ext.get(mid)
        return ext is not None and (ext["time"] is not None
                                    or bool((self._m.fields[mid].get("dimension") or {}).get("is_time")))

    def _counts_people(self, ds: str, agg: exp.Expression, snapshot: bool) -> bool:
        kind = measure_shapes.aggregate_type(agg)
        if kind == "count_distinct":
            return any(self._is_one_of(ds, c, self._people_columns) for c in agg.find_all(exp.Column)
                       if not _in_condition(c))
        # on a table with one row for each person every row count is a count of people, also SUM(CASE .. THEN 1 ..)
        rows = kind == "count" or (kind == "sum" and all(_in_condition(c) for c in agg.find_all(exp.Column)))
        return rows and self._one_row_per_person(ds, snapshot)

    @cached_property
    def _counts(self) -> dict[str, Counts]:
        out: dict[str, Counts] = {}
        if not self.active:
            return out
        for mid, met in self._m.metrics.items():
            ext = self._m.metric_ext[mid]
            ds, snapshot = mid.split(".", 1)[0], ext.additivity == "semi_additive"
            parts, direct = set(), False
            for dialect in _DIALECTS:
                shape = measure_shapes.classify(met["expression"]["sql"], ext.additivity, ext.semi_additive_rule,
                                                dialect)
                if shape.kind is not None:                  # the load refuses a formula that is no shape
                    parts |= {i for i, a in enumerate(shape.tree.find_all(exp.AggFunc))
                              if self._counts_people(ds, a, snapshot)}
                    direct = direct or isinstance(shape.tree.unnest(), exp.AggFunc)
            if parts:
                out[mid] = Counts(direct, tuple(sorted(parts)))
        return out

    def counts(self, metric: str) -> Counts | None:
        """None: the measure holds no count of people, or every group may be shown."""
        return self._counts.get(metric) if self.smallest_group > 1 else None

    # ---------------------------------------------------------------- small groups
    @property
    def fewer(self) -> str:
        return f"fewer than {self.smallest_group}"

    def separates_small_groups(self, h: Having) -> bool:
        """PRV-17, PRV-24: the filter is not equally true for every count that is hidden. A filter on a value that is
        calculated from people counts always is (fail closed)."""
        found = self.counts(h.measure)
        if found is None:
            return False
        if not found.direct:
            return True
        n = self.smallest_group
        hidden = [float(x) for x in range(1, n)]
        if self._m.metric_ext[h.measure].semi_additive_rule == "avg":      # an average of counts: any number below N
            hidden += [1e-9, n - 1e-9, *(x for v in h.values for x in (v, v - 1e-9, v + 1e-9) if 0 < x < n)]
        return len({_true(h, x) for x in hidden}) > 1


def of(m) -> Personal:
    """The answer for one parsed model, made once."""
    found = m.__dict__.get("_personal")
    if found is None:
        found = m.__dict__["_personal"] = Personal(m)
    return found


def _true(h: Having, x: float) -> bool:
    v = h.values
    return {"eq": lambda: x == v[0], "neq": lambda: x != v[0], "gt": lambda: x > v[0], "gte": lambda: x >= v[0],
            "lt": lambda: x < v[0], "lte": lambda: x <= v[0], "between": lambda: v[0] <= x <= v[1]}[h.op]()


def _in_condition(node: exp.Expression) -> bool:
    """Inside the condition of a CASE (also the value that CASE x WHEN compares)."""
    while node.parent is not None and not isinstance(node, exp.AggFunc):
        if isinstance(node.parent, (exp.If, exp.Case)) and node.arg_key == "this":
            return True
        node = node.parent
    return False


def _counted(column: exp.Column) -> bool:
    """The direct argument of COUNT or COUNT(DISTINCT), or the THEN value of a CASE without ELSE inside it."""
    node: exp.Expression = column

    def up(n):
        while isinstance(n.parent, exp.Paren):
            n = n.parent
        return n

    node = up(node)
    if isinstance(node.parent, exp.If) and node.arg_key == "true" and isinstance(node.parent.parent, exp.Case) \
            and node.parent.parent.args.get("default") is None:
        node = up(node.parent.parent)
    if isinstance(node.parent, exp.Distinct):
        if len(node.parent.expressions) != 1:
            return False
        node = node.parent
    return isinstance(node.parent, exp.Count) and node.arg_key == "this"
