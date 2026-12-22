"""Supported measure shapes: ONE list for the S1 loader and the Cube translator (owner, 19 Dec 2026).

The loader refuses, at publish, every measure whose expression is not one of these shapes
(LoaderRefusal `measure_shape_not_supported`, detail: member, reason, supported). The translator compiles every
listed shape, in both dialects, and decides how from the same `classify` result. So a published model never holds a
measure the engine cannot query.

Shapes:
- aggregate: one plain aggregate, SUM / AVG / MIN / MAX (expr), COUNT(*), COUNT(1), COUNT(col),
  COUNT(DISTINCT col). AVG, MIN, MAX and COUNT(DISTINCT) can never be `additive` (their group values do not sum).
- scaled_sum: an ADDITIVE SUM(expr) divided or multiplied by a non-zero numeric constant (a unit conversion,
  `SUM(col) / 1000`). The constant applies after the grouping, as in the model's SQL.
- combined_sum: an ADDITIVE sum or difference of SUM, scaled SUM and COUNT, `SUM(a) - SUM(b)`. One blank side makes the
  value blank, as in the model's SQL, so its group values do not add up to the total: the warehouse calculates it for
  each level (`summable`, MEA-3).
- composite: a NON-additive expression over supported aggregates (a ratio, `SUM(a) / NULLIF(SUM(b), 0)`); it is
  computed after the grouping and never re-summed.
- semi_additive_sum, semi_additive_count: a semi-additive measure (SEMI_ADDITIVE_RULES) that is a plain SUM(expr), or
  a plain COUNT(*), COUNT(1) or COUNT(col).

Reason codes for everything else are in REASONS. Synthetic examples only (spec 0.1)."""
from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

REFUSAL_CODE = "measure_shape_not_supported"

SHAPES: dict[str, str] = {
    "aggregate": "one plain aggregate: SUM/AVG/MIN/MAX(expr), COUNT(*), COUNT(1), COUNT(col), COUNT(DISTINCT col)",
    "scaled_sum": "an additive SUM(expr) divided or multiplied by a non-zero numeric constant",
    "combined_sum": "an additive sum or difference of SUM and COUNT (for example SUM(a) - SUM(b))",
    "composite": "a non-additive expression over supported aggregates (for example a ratio of two SUMs)",
    "semi_additive_sum": "a semi-additive measure (last, latest_snapshot, first, avg) that is a plain SUM(expr)",
    "semi_additive_count": "a semi-additive measure (last, latest_snapshot, first, avg) that is a plain COUNT",
}

REASONS: dict[str, str] = {
    "expression_not_parsed": "the expression is not valid SQL",
    "not_an_aggregate": "the expression has no aggregate",
    "aggregate_not_supported": "an aggregate that is not in the list (another function, or DISTINCT outside COUNT)",
    "nested_aggregate": "an aggregate inside another aggregate",
    "compound_additive_expression": "an additive measure that is not one aggregate, a scaled SUM, or a sum or "
                                    "difference of SUM and COUNT",
    "additivity_contradicts_aggregate": "additive, but the aggregate is AVG, MIN, MAX or COUNT(DISTINCT), which "
                                        "cannot be summed across groups",
    "semi_additive_not_a_sum": "a semi-additive measure that is not a plain SUM or COUNT",
    "semi_additive_rule_not_supported": "a semi-additive rule that is not in the list",
}

SEMI_ADDITIVE_RULES = ("last", "latest_snapshot", "first", "avg")

# (shape, sql, additivity, semi_additive_rule): the tests check that each one classifies, translates and loads.
SUPPORTED_EXAMPLES: list[tuple[str, str, str, str | None]] = [
    ("aggregate", "SUM(amount_a)", "additive", None),
    ("aggregate", "COUNT(*)", "additive", None),
    ("aggregate", "COUNT(1)", "additive", None),
    ("aggregate", "COUNT(qty_a)", "additive", None),
    ("aggregate", "COUNT(DISTINCT qty_a)", "non_additive", None),
    ("aggregate", "AVG(amount_a)", "non_additive", None),
    ("aggregate", "MIN(amount_a)", "non_additive", None),
    ("aggregate", "MAX(amount_a)", "non_additive", None),
    ("scaled_sum", "SUM(amount_a) / 1000", "additive", None),
    ("scaled_sum", "SUM(amount_a) * 0.001", "additive", None),
    ("scaled_sum", "0.001 * SUM(amount_a)", "additive", None),
    ("scaled_sum", "(SUM(amount_a)) / 1000.0", "additive", None),
    ("combined_sum", "SUM(amount_a) - SUM(qty_a)", "additive", None),
    ("combined_sum", "SUM(amount_a) / 1000 + SUM(qty_a) - (COUNT(*) - COUNT(qty_a))", "additive", None),
    ("composite", "SUM(amount_a) / NULLIF(SUM(qty_a), 0)", "non_additive", None),
    ("composite", "(SUM(amount_a) - SUM(qty_a)) / NULLIF(SUM(qty_a), 0)", "non_additive", None),
    ("composite", "SUM(amount_a) / 1000", "non_additive", None),
    ("semi_additive_sum", "SUM(balance_b)", "semi_additive", "latest_snapshot"),
    ("semi_additive_sum", "SUM(balance_b)", "semi_additive", "last"),
    ("semi_additive_sum", "SUM(balance_b)", "semi_additive", "first"),
    ("semi_additive_sum", "SUM(balance_b)", "semi_additive", "avg"),
    ("semi_additive_count", "COUNT(*)", "semi_additive", "latest_snapshot"),
    ("semi_additive_count", "COUNT(balance_b)", "semi_additive", "avg"),
]

# (sql, additivity, semi_additive_rule, reason)
UNSUPPORTED_EXAMPLES: list[tuple[str, str, str | None, str]] = [
    ("SUM(amount_a", "additive", None, "expression_not_parsed"),
    ("amount_a", "additive", None, "not_an_aggregate"),
    ("amount_a * 2", "non_additive", None, "not_an_aggregate"),
    ("SUM(DISTINCT amount_a)", "additive", None, "aggregate_not_supported"),
    ("STDDEV(amount_a)", "non_additive", None, "aggregate_not_supported"),
    ("STDEVP(amount_a)", "non_additive", None, "aggregate_not_supported"),
    ("SUM(amount_a) / NULLIF(STDEVP(qty_a), 0)", "non_additive", None, "aggregate_not_supported"),
    ("SUM(amount_a) / NULLIF(STDDEV(qty_a), 0)", "non_additive", None, "aggregate_not_supported"),
    ("SUM(SUM(amount_a))", "non_additive", None, "nested_aggregate"),
    ("SUM(amount_a) / SUM(qty_a)", "additive", None, "compound_additive_expression"),
    ("SUM(amount_a) + 1", "additive", None, "compound_additive_expression"),
    ("SUM(amount_a) / 0", "additive", None, "compound_additive_expression"),
    ("1000 / SUM(amount_a)", "additive", None, "compound_additive_expression"),
    ("AVG(amount_a) / 1000", "additive", None, "compound_additive_expression"),
    ("SUM(amount_a) / qty_a", "additive", None, "compound_additive_expression"),
    ("MAX(balance_b)", "semi_additive", "latest_snapshot", "semi_additive_not_a_sum"),
    ("SUM(balance_b) / 1000", "semi_additive", "last", "semi_additive_not_a_sum"),
    ("COUNT(DISTINCT balance_b)", "semi_additive", "last", "semi_additive_not_a_sum"),
    ("SUM(balance_b)", "semi_additive", "middle", "semi_additive_rule_not_supported"),
    ("AVG(DISTINCT amount_a)", "non_additive", None, "aggregate_not_supported"),
    ("SUM(DISTINCT amount_a) / 1000", "additive", None, "compound_additive_expression"),
    ("AVG(amount_a)", "additive", None, "additivity_contradicts_aggregate"),
    ("MIN(amount_a)", "additive", None, "additivity_contradicts_aggregate"),
    ("MAX(amount_a)", "additive", None, "additivity_contradicts_aggregate"),
    ("COUNT(DISTINCT qty_a)", "additive", None, "additivity_contradicts_aggregate"),
]

_AGG = {exp.Sum: "sum", exp.Avg: "avg", exp.Min: "min", exp.Max: "max", exp.Count: "count"}
_NOT_ADDITIVE = ("avg", "min", "max", "count_distinct")


@dataclass(frozen=True)
class Shape:
    """The classification of one measure expression. `kind` is a key of SHAPES, or None with a `reason` (a key of
    REASONS). `tree` is the parsed expression (None when it does not parse)."""
    kind: str | None
    reason: str | None = None
    tree: exp.Expression | None = None


def sqlglot_dialect(dialect: str) -> str:
    return "tsql" if dialect == "tsql" else "postgres"


def aggregate_type(node) -> str | None:
    """The Cube measure type of one aggregate node: sum, avg, min, max, count, count_distinct; None when the
    aggregate is not supported (another function, DISTINCT outside COUNT, COUNT(DISTINCT) of several columns or of
    *). This is the one rule; the translator builds the Cube measure from it."""
    kind = next((v for k, v in _AGG.items() if type(node) is k), None)
    if kind is None:
        return None
    arg = node.this
    if isinstance(arg, exp.Distinct):
        if kind != "count" or len(arg.expressions) != 1 or isinstance(arg.expressions[0], exp.Star):
            return None
        return "count_distinct"
    return kind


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


def scaled_sum(tree) -> exp.Expression | None:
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
        if type(agg) is exp.Sum and aggregate_type(agg) == "sum" and _nonzero_number(const):
            return agg
    return None


def _terms(node) -> list[exp.Expression]:
    """The terms of a sum or difference: a, b and c of `a - (b + c)`."""
    node = _unparen(node)
    return [*_terms(node.left), *_terms(node.right)] if isinstance(node, (exp.Add, exp.Sub)) else [node]


def summable(sql: str) -> bool:
    """May code add the group values of this measure, which the model calls additive? Not those of a combined sum.
    A caller without the dialect of the warehouse asks here: the loader has already refused what is no shape at all."""
    return all(classify(sql, "additive", None, d).kind != "combined_sum" for d in ("postgres", "tsql"))


def classify(sql: str, additivity: str, semi_additive_rule: str | None, dialect: str = "postgres") -> Shape:
    """The shape of one measure expression (see SHAPES), or None with a reason (see REASONS)."""
    if additivity == "semi_additive" and semi_additive_rule not in SEMI_ADDITIVE_RULES:
        return Shape(None, "semi_additive_rule_not_supported")
    try:
        tree = sqlglot.parse_one(sql, read=sqlglot_dialect(dialect))
    except Exception:       # noqa: BLE001 - any parse failure is the same refusal
        return Shape(None, "expression_not_parsed")
    if tree is None:
        return Shape(None, "expression_not_parsed")
    top = _unparen(tree)
    aggs = list(tree.find_all(exp.AggFunc))
    if any(a is not b and b.find_ancestor(exp.AggFunc) is a for a in aggs for b in aggs):
        return Shape(None, "nested_aggregate", tree)
    if additivity == "semi_additive":
        if (kind := aggregate_type(top)) in ("sum", "count"):
            return Shape(f"semi_additive_{kind}", tree=tree)
        return Shape(None, "semi_additive_not_a_sum", tree)
    if isinstance(top, exp.AggFunc):
        kind = aggregate_type(top)
        if kind is None:
            return Shape(None, "aggregate_not_supported", tree)
        if additivity == "additive" and kind in _NOT_ADDITIVE:
            return Shape(None, "additivity_contradicts_aggregate", tree)
        return Shape("aggregate", tree=tree)
    if any(c.find_ancestor(exp.Anonymous) and not c.find_ancestor(exp.AggFunc) for c in tree.find_all(exp.Column)):
        return Shape(None, "aggregate_not_supported", tree)     # a function that the parser does not know, on raw rows
    if not aggs:
        return Shape(None, "not_an_aggregate", tree)
    if additivity == "additive":
        if scaled_sum(tree) is not None:
            return Shape("scaled_sum", tree=tree)
        terms = _terms(tree)
        if len(terms) > 1 and all(aggregate_type(t) in ("sum", "count") or scaled_sum(t) is not None for t in terms):
            return Shape("combined_sum", tree=tree)
        return Shape(None, "compound_additive_expression", tree)
    if any(aggregate_type(a) is None for a in aggs):
        return Shape(None, "aggregate_not_supported", tree)
    return Shape("composite", tree=tree)
