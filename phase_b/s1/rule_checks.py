"""What a calculated rule must be, so that it can be calculated (spec block D, RUL-15, RUL-16, RUL-34 to RUL-36). The
loader asks it at publish; the engine asks the same functions again for a version that is already published."""
from __future__ import annotations

import math

from sqlglot import exp

from phase_b.s1 import measure_shapes, personal
from phase_b.s1.errors import LoaderRefusal


def _aggregate(sql: str, additivity: str, rule: str | None, dialect: str):
    """The one plain aggregate that the measure is, or None."""
    shape = measure_shapes.classify(sql, additivity, rule, dialect)
    return shape.tree.unnest() if shape.kind == "aggregate" else None


def is_count(sql: str, ext, dialect: str) -> bool:
    """A plain COUNT, or COUNT(DISTINCT)."""
    node = _aggregate(sql, ext.additivity, ext.semi_additive_rule, dialect)
    return node is not None and measure_shapes.aggregate_type(node) in ("count", "count_distinct")


def adds_up(sql: str, ext) -> bool:
    """May code add the values of this measure?"""
    return ext.additivity == "additive" and measure_shapes.summable(sql)


def counts(sql: str, ext, entity_sql: str, dialect: str) -> bool:
    """RUL-15 (a): is this measure COUNT(DISTINCT <the expression of the entity>), and nothing else?"""
    node = _aggregate(sql, ext.additivity, ext.semi_additive_rule, dialect)
    if node is None or measure_shapes.aggregate_type(node) != "count_distinct":
        return False
    entity = measure_shapes.classify(f"COUNT(DISTINCT {entity_sql})", "non_additive", None, dialect).tree
    return entity is not None and node == entity.unnest()


def measure_supported(sql: str, ext, dialect: str) -> bool:
    """RUL-34."""
    return adds_up(sql, ext) or is_count(sql, ext, dialect)


def value_supported(rule) -> bool:
    """RUL-35: "at least 0" is true for everyone."""
    return math.isfinite(rule.value) and (rule.value > 0 if rule.op == "gte" else rule.value >= 0)


def _areas(m, rule) -> list:
    return [v for v in m.views if rule.entity in v.dimensions and rule.measure in v.measures]


def check(m) -> None:
    """Raise LoaderRefusal when a calculated rule of the model `m` cannot be calculated."""
    for rule in m.rules:
        if not measure_supported(m.metrics[rule.measure]["expression"]["sql"], m.metric_ext[rule.measure], m.dialect):
            raise LoaderRefusal("rule_measure_not_supported", {"rule": rule.name, "measure": rule.measure})
        if not value_supported(rule):
            raise LoaderRefusal("rule_value_invalid", {"rule": rule.name})
        if not _areas(m, rule):
            raise LoaderRefusal("rule_members_apart", {"rule": rule.name})


def without_count(m) -> list[str]:
    """RUL-16: the rules whose entity no area of the rule can count."""
    def counted(rule) -> bool:
        p = personal.of(m)
        named = p.person_key(rule.entity) if p.protected(rule.entity) else None
        dataset, sql = rule.entity.split(".", 1)[0], m.fields[named or rule.entity]["expression"]["sql"]
        return any(mid.split(".", 1)[0] == dataset
                   and counts(m.metrics[mid]["expression"]["sql"], m.metric_ext[mid], sql, m.dialect)
                   for v in _areas(m, rule) for mid in v.measures)

    return [rule.name for rule in m.rules if not counted(rule)]
