"""The one table of what the product can and cannot do (v1.1 CAP-1 to CAP-5, PLN-6, REQ-2).

- TABLE: every operation of a question, by path, and where it matters by measure type or dialect. CONFLICTS: two
  operations that work alone but not together. MODEL_SETTINGS: settings of a published model.
- REFUSALS: every refusal code, with its sentence for the user and, if the planner must know it, its prompt text.
The engine (deferred.py, crossview.py), the validator (b7), the planner prompt (b4) and the refusal texts read these.

An operation is a field or a fixed value of the question contract: `rank`, `rank.partition_by`, `rank.rank_mode:rank`.
A refused `rank` refuses everything below it, so the rows below say BUILT when they add nothing.

A cell is BUILT (None), a refusal code, On(code), or a dict of cells by measure type or dialect (a type or dialect
that is not in the dict is built). To switch an operation on, change its cell from CODE to On(CODE): it is then
built, leaves the prompt, and config.FEATURES_OFF can still turn it off."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Literal, get_args, get_origin

from phase_b import config
from phase_b.contracts.base import Contract
from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import CrossFactCombine
from phase_b.engine.bucket_position import bucket_calendar
from phase_b.index import policy
from phase_b.s1 import measure_shapes

MeasureType = Literal["additive", "stock", "ratio", "average", "distinct", "min_max"]
Path = Literal["single", "same_view_compare", "cross_rows", "cross_totals"]
Dialect = Literal["postgres", "tsql"]
MEASURE_TYPES: tuple[str, ...] = get_args(MeasureType)
PATHS: tuple[Path, ...] = get_args(Path)
CROSS_PATHS: tuple[Path, ...] = ("cross_rows", "cross_totals")
DIALECTS: tuple[str, ...] = get_args(Dialect)

PREFIX = "deferred_feature:"
HAVING = PREFIX + "having"
HAVING_DERIVED = PREFIX + "having_derived"
HAVING_NOT_SELECTED = PREFIX + "having_not_selected"
FISCAL_BUCKETS = PREFIX + "fiscal_buckets"
TIME_FILTER_MULTI_VALUE = PREFIX + "time_filter_multi_value"
VALUES_UNCLEAR = "filter_values_unclear"
SINGLE_VIEW_COMPARE = PREFIX + "single_view_compare"
COMPARE_TREND = PREFIX + "compare_trend"
RANK = PREFIX + "rank"
RANK_PARTITION = PREFIX + "rank_partition"
RANK_BY_DERIVED = PREFIX + "rank_by_derived"
RANK_BY_NOT_SELECTED = PREFIX + "rank_by_not_selected"
RANK_WITH_TIME_GRAIN = PREFIX + "rank_with_time_grain"
RANK_GROUP_NOT_SHOWN = PREFIX + "rank_group_not_shown"
RANK_WITH_SHARE = PREFIX + "rank_with_share"
STOCK_WITH_OTHERS = PREFIX + "stock_with_other_measures"
COMPARE_RANK_NOT_SELECTED = PREFIX + "compare_rank_by_not_selected"
ORDER_BY_NOT_SELECTED = PREFIX + "order_by_not_selected"
ORDER_BY_DERIVED = PREFIX + "order_by_derived"
SHARE = PREFIX + "share"
CROSS_VIEW = PREFIX + "cross_view"
CROSS_OPS_SIDES = PREFIX + "cross_view_ops_many_sides"
CROSS_SHARE = PREFIX + "cross_view_share"
TOTALS_HAVING = PREFIX + "cross_view_totals_having"
TOTALS_RANK = PREFIX + "cross_view_totals_rank"
TOTALS_LIMIT = PREFIX + "cross_view_totals_limit"
TOTALS_ORDER_BY = PREFIX + "cross_view_totals_order_by"
CROSS_STOCK_ROWS = "semi_additive_cross_view_v1_1"
NON_ADDITIVE_OP = "non_additive_op"
CUSTOM_FORMULA = "custom_cross_fact_formula_v1_1"
RETAIL_CALENDAR = PREFIX + "retail_calendar"
PII_MASK = PREFIX + "pii_mask"
PII_COUNT_ONLY = PREFIX + "pii_count_only"
DATE_NOT_SUPPORTED = "declared_date_not_supported"
RULE_NOT_SUPPORTED = "calculated_rule_not_supported"
MEANING_NOT_SUPPORTED = "value_meaning_not_supported"
BENCHMARK_NOT_SUPPORTED = "benchmark_not_supported"
RULE_ONLY_ONE = "rule_only_one"
RULE_WITH_SHARE = "rule_with_share"
BENCHMARK_WITH_OTHER_PARTS = "benchmark_with_other_parts"
MASK_NEEDS_KEY = "masked_list_needs_key"
COUNT_ONLY = "personal_data_count_only"
NO_PERSONAL_FILTER = "personal_data_no_filter"
MASKED_COMPARISON = "masked_comparison_not_supported"
SMALL_GROUP_FILTER = "small_group_filter"
PERSONAL_CODES = (NO_PERSONAL_FILTER, COUNT_ONLY, MASK_NEEDS_KEY, MASKED_COMPARISON, SMALL_GROUP_FILTER)


# ================================================================ refusal codes
@dataclass(frozen=True)
class Refusal:
    says: str                       # for the user: one plain sentence, no internal name, no member or value
    planner: str | None = None      # for the planner prompt


_NOT_MODELLED = ", when no measure or dimension already holds it"

# The order counts: when a question holds several refused parts, the first code of this list is the one given.
REFUSALS: dict[str, Refusal] = {
    # ---- parts of a query plan (TABLE, CONFLICTS): every one needs a planner text
    RULE_ONLY_ONE: Refusal("Only one business rule can be used in one question.",
                           "more than one entry in rules in one query plan"),
    RULE_WITH_SHARE: Refusal("A share of the total cannot be combined with a business rule yet.",
                             "a share together with rules in one query plan"),
    BENCHMARK_WITH_OTHER_PARTS: Refusal(
        "A benchmark can be used for one number at a time, without a ranking, a share or another comparison.",
        "a benchmark together with several measures, compare, rank, share or compared query plans. For usual_change and "
        "for a benchmark, leave compare out: code makes the comparison"),
    HAVING: Refusal("A filter on a calculated value is not supported yet.",
                    "a filter on the value of a measure (having)"),
    HAVING_DERIVED: Refusal("A filter on a calculated difference or ratio is not supported yet.",
                            "having on a calculated value such as diff in one query plan"),
    HAVING_NOT_SELECTED: Refusal(
        "A filter on a value that is not shown in the answer is not supported yet.",
        "having on a measure that the query plan does not select: select that measure too"),
    VALUES_UNCLEAR: Refusal("A filter in the question does not have one clear value to compare with.",
                            "a filter with gt, gte, lt or lte and more than one value"),
    FISCAL_BUCKETS: Refusal(
        "Grouping by quarter or year is not supported yet when the fiscal year does not start in January.",
        "time_grain quarter or year when the fiscal year does not start in month 1"),
    TIME_FILTER_MULTI_VALUE: Refusal("A date filter with several separate dates is not supported yet.",
                                     "a date filter with several values, other than between"),
    SINGLE_VIEW_COMPARE: Refusal(
        "This kind of comparison is not supported yet.",
        "compare inside one query plan of route data: use named query plans and combine_request instead"),
    COMPARE_TREND: Refusal("A comparison of two periods over time is not supported yet.",
                           "compare together with a time_grain in one query plan"),
    RANK: Refusal("A ranking is not available.", "a ranking (rank)"),
    RANK_PARTITION: Refusal("A ranking inside each group is not supported yet.",
                            "a ranking inside groups (rank.partition_by) in one query plan"),
    RANK_BY_DERIVED: Refusal("A ranking by a calculated difference or ratio is not supported yet.",
                             "a ranking by a calculated value such as diff in one query plan"),
    RANK_BY_NOT_SELECTED: Refusal("A ranking by a value that is not shown in the answer is not supported yet.",
                                  "a ranking by a measure that the query plan does not select"),
    ORDER_BY_NOT_SELECTED: Refusal("An order by a value that is not shown in the answer is not supported yet.",
                                   "order_by a measure or dimension that the query plan does not select: select it too"),
    RANK_WITH_TIME_GRAIN: Refusal("A ranking together with a breakdown over time is not supported yet.",
                                  "a ranking together with a time_grain in one query plan"),
    RANK_GROUP_NOT_SHOWN: Refusal(
        "A ranking inside groups needs those groups in the answer too.",
        "a ranking inside groups (rank.partition_by) that the query plan does not group by: add them to dimensions too"),
    RANK_WITH_SHARE: Refusal(
        "A share of the total is not supported together with a ranking inside each group or over time.",
        "a share together with rank.partition_by, or together with a ranking and a time_grain"),
    COMPARE_RANK_NOT_SELECTED: Refusal(
        "A ranking of a comparison by a value that is not shown in the answer is not supported yet.",
        "compare together with a ranking by a measure that the query plan does not select: select that measure too"),
    STOCK_WITH_OTHERS: Refusal(
        "A measure of a level on a day, such as a balance, cannot be read together with these other measures in one "
        "query.",
        "a semi_additive measure in one query plan with a measure that is not, or with one of another table or rule: use "
        "one query plan for each"),
    ORDER_BY_DERIVED: Refusal("Sorting by a calculated difference or ratio is not supported yet.",
                              "order_by a calculated value such as diff in one query plan"),
    SHARE: Refusal("A share of the total is not available.", "a share of the total (share)"),
    CROSS_VIEW: Refusal("A comparison of several queries is not available.", "comparing query plans with each other"),
    CROSS_OPS_SIDES: Refusal("A calculation over more than two queries is not supported yet.",
                             "ops over more than two compared query plans"),
    CROSS_SHARE: Refusal("A share of the total is not supported in a comparison of several queries.",
                         "a share of the total in compared query plans"),
    TOTALS_HAVING: Refusal("A filter on a calculated value is not supported when the comparison gives only totals.",
                           "having in compared query plans that have no common grouping"),
    TOTALS_RANK: Refusal("A ranking is not supported when the comparison gives only totals.",
                         "a ranking in compared query plans that have no common grouping"),
    TOTALS_LIMIT: Refusal("A row limit is not supported when the comparison gives only totals.",
                          "a limit in compared query plans that have no common grouping"),
    TOTALS_ORDER_BY: Refusal("A sort order is not supported when the comparison gives only totals.",
                             "an order_by in compared query plans that have no common grouping"),
    NON_ADDITIVE_OP: Refusal("These values cannot be added together in a meaningful way.",
                             "the op sum on measures that are not additive"),
    CROSS_STOCK_ROWS: Refusal(
        "A breakdown that compares a balance or stock value with another query is not supported yet.",
        "a breakdown of compared query plans with a semi_additive measure"),
    # ---- questions that no query plan can hold: only the planner can tell
    "forecast_not_supported": Refusal("A forecast is not supported.", "a forecast"),
    "action_not_supported": Refusal("Only questions can be answered; an action cannot be carried out.", "an action"),
    "language_not_supported": Refusal("Only questions in English are supported.", "a language other than English"),
    "no_matching_member": Refusal("No matching data was found for this question.", "an unmodelled member"),
    "detail_list_v1_1": Refusal("A list of single records is not supported yet.", "a detail list of single records"),
    "dependent_question_v1_1": Refusal("A question that needs the answer of another question is not supported yet.",
                                       "a question that depends on another answer"),
    "complex_boolean_filter_v1_1": Refusal("Joining different filters with \"or\" is not supported yet.",
                                           "filters on different fields joined with or"),
    "anti_join_v1_1": Refusal("A search for items that have no matching records is not supported yet.",
                              "items that have no matching records" + _NOT_MODELLED),
    "two_stage_agg_v1_1": Refusal("A calculation on already grouped results is not supported yet.",
                                  "an aggregate of an aggregate" + _NOT_MODELLED),
    "bucket_or_cohort_v1_1": Refusal("Grouping into value ranges or cohorts is not supported yet.",
                                     "value ranges or cohorts" + _NOT_MODELLED),
    "date_diff_not_modeled": Refusal("The time between two dates is not available in this data.",
                                     "the time between two dates" + _NOT_MODELLED),
    # ---- found by code; the planner gets no text for them
    "no_shared_dimension": Refusal("The compared data has no common grouping, so it cannot be shown side by side."),
    "incompatible_grain": Refusal("The compared data uses different time periods that cannot be matched."),
    "cannot_prorate_grain": Refusal("The data is not detailed enough for the time period you asked for."),
    "unit_mismatch": Refusal("The compared values have different units, so they cannot be calculated together."),
    CUSTOM_FORMULA: Refusal("This calculation between several queries is not supported yet."),
    "rank_incomplete": Refusal("The result has too many rows to rank all of them, so the ranking could be wrong."),
    "cross_fact_truncated_v1_1": Refusal(
        "One side of the comparison has more rows than its row limit allows, so the sides cannot be compared."),
    "row_level_fact_filter_v1_1": Refusal("A filter on the amount of a single record is not supported for this field."),
    "merge_key_ambiguous": Refusal(
        "Some names differ only by capital letters or spaces, so the sides cannot be matched safely."),
    "merge_key_repeated": Refusal("The sides of the comparison could not be matched safely."),
    "merge_width_mismatch": Refusal("The sides of the comparison could not be matched safely."),
    "mixed_currency": Refusal("The result holds more than one currency, so it cannot be shown as one number."),
    "mixed_unit": Refusal("The result holds more than one unit, so it cannot be shown as one number."),
    "unknown_currency": Refusal("Some of the data has no currency, so the result could be wrong."),
    "unknown_unit": Refusal("Some of the data has no unit, so the result could be wrong."),
    "no_allowed_members": Refusal("No data is available to you."),
    PREFIX + "target_baseline": Refusal("A comparison with a target is not supported yet."),
    PREFIX + "ambiguous_value_multi_plan": Refusal(
        "A value in the question has more than one match, and this cannot be clarified in a comparison yet."),
    PREFIX + "value_resolution_dimension_not_allowed": Refusal("A value in the question could not be checked."),
    PREFIX + "value_resolution_dimension_excluded": Refusal("A value in the question could not be checked."),
    PREFIX + "value_resolution_value_resolution_mismatch": Refusal("A value in the question could not be checked."),
    # ---- settings of the model (MODEL_SETTINGS)
    RETAIL_CALENDAR: Refusal("Retail calendars are not supported yet."),
    PREFIX + "k_anonymity": Refusal("The protection of small groups is not supported yet."),
    PREFIX + "max_bytes_scanned": Refusal("A limit on the amount of data read is not supported yet."),
    PREFIX + "entitlement_rls": Refusal("Access rules from a separate table are not supported yet."),
    PREFIX + "column_mask": Refusal("Partly hidden fields are not supported yet."),
    PII_MASK: Refusal("Partly hidden private data is not supported yet."),
    PREFIX + "semi_additive_first": Refusal("Values taken at the start of a period are not supported yet."),
    PREFIX + "semi_additive_avg": Refusal("Average balances over a period are not supported yet."),
    PII_COUNT_ONLY: Refusal("Private data that may only be counted is not supported yet."),
    # ---- declarations of a model that are not built yet (DECLARATIONS)
    DATE_NOT_SUPPORTED: Refusal("A number that has its own date cannot be calculated by that date yet."),
    RULE_NOT_SUPPORTED: Refusal("A business rule that needs its own calculation is not supported yet."),
    MEANING_NOT_SUPPORTED: Refusal("A column whose stored values have business words cannot be used yet."),
    BENCHMARK_NOT_SUPPORTED: Refusal("A comparison with a benchmark is not supported yet."),
    # ---- value meanings, business rules and benchmarks: the text with the names of the model is in USER_TEXTS
    "value_meaning_order": Refusal(
        'This field holds words, so "more than", "less than" and "between" cannot be used on it.'),
    "rule_period_not_complete": Refusal(
        "This business rule needs one complete period, or numbers for each such period."),
    "rule_measure_not_counted": Refusal("This number cannot be calculated together with a business rule."),
    "rule_count_measure_missing": Refusal(
        "The data has no approved count for this business rule, so it cannot be counted."),
    "rule_not_in_area": Refusal("This business rule cannot be used for this part of the data."),
    "rule_not_used": Refusal("The question names a business rule that the calculation did not use, so please ask the "
                             "question again in other words."),
    "rule_too_many_rows": Refusal("There is too much data in this period to calculate the business rule safely."),
    "benchmark_kind_not_supported": Refusal("This kind of benchmark is not supported yet."),
    "benchmark_not_used": Refusal("The question names a benchmark that the calculation did not use, so please ask the "
                                  "question again in other words."),
    # ---- personal data (flow/b7_personal.py, spec 5)
    NO_PERSONAL_FILTER: Refusal("Personal data cannot be searched, filtered, sorted or listed."),
    COUNT_ONLY: Refusal("This personal data can be counted but not shown."),
    MASK_NEEDS_KEY: Refusal("A list by this personal data is not available, because people with the same name could "
                            "not be kept apart."),
    MASKED_COMPARISON: Refusal("A list of people with hidden names cannot be compared side by side."),
    SMALL_GROUP_FILTER: Refusal("A filter that separates very small groups of people is not allowed."),
    "deferred_feature": Refusal("This question is not supported yet."),
}
SENTENCES: dict[str, str] = {code: r.says for code, r in REFUSALS.items()}

# the full text for the user, where it names something of the model or has two sentences (spec block D). Names go in only
# when the user may see the rule; without them the sentence above is used.
USER_TEXTS: dict[str, str] = {
    **{c: SENTENCES[c] for c in ("value_meaning_order", RULE_ONLY_ONE, RULE_WITH_SHARE, BENCHMARK_WITH_OTHER_PARTS,
                                 "benchmark_kind_not_supported")},
    "rule_period_not_complete": 'The rule "{rule}" is counted per {period}. Ask for one complete {period}, or ask for the '
                                'numbers by {period}.',
    "rule_measure_not_counted": 'This number cannot be calculated together with the rule "{rule}".',
    "rule_count_measure_missing": 'The data has no approved count for the rule "{rule}", so it cannot be counted.',
    "rule_not_in_area": 'The rule "{rule}" cannot be used for this part of the data.',
    "rule_not_used": 'The question uses the rule "{rule}", but the calculation did not use it. Please ask the question '
                     'again in other words.',
    "rule_too_many_rows": "There are too many {entity} in this period to calculate the rule safely.",
    "benchmark_not_used": "The question names a benchmark, but the calculation did not use it. Please ask the question "
                          "again in other words.",
}


def user_text(code: str, **names: str) -> str:
    return USER_TEXTS[code].format(**names)


# ================================================================ the table
@dataclass(frozen=True)
class On:
    """Built; refused with `code` when config.FEATURES_OFF names it."""
    code: str


BUILT = None
Cell = Any                          # None | code | On | dict[measure type or dialect, Cell]
Cells = dict[str, Cell]             # by path; every path is present


def _all(cell: Cell) -> Cells:
    return dict.fromkeys(PATHS, cell)


def _by(single: Cell, rows: Cell, totals: Cell) -> Cells:
    """A comparison inside one view has the limits of a single view, unless its cell is written out."""
    return {"single": single, "same_view_compare": single, "cross_rows": rows, "cross_totals": totals}


def _single(cell: Cell) -> Cells:
    """Refused in one query, built on compared rows: a value calculated from two sides."""
    return {**_all(BUILT), "single": cell}


_OPS = "diff abs_diff pct_diff ratio"
_NOT_SUMMABLE = {m: NON_ADDITIVE_OP for m in MEASURE_TYPES if m != "additive"}

# (operation, its fixed values, cells): one entry covers the operation and each `operation:value`
_ENTRIES: list[tuple[str, str, Cells]] = [
    ("ir_version", "1", _all(BUILT)),
    ("view", "", _all(BUILT)),
    ("measures", "", _by(BUILT, {"stock": On(CROSS_STOCK_ROWS)}, BUILT)),       # the sides run apart
    ("measures:not_one_query", "", _all(STOCK_WITH_OTHERS)),        # semi_additive.prepare reads one kind only
    ("dimensions", "", _all(BUILT)),
    ("time", "", _all(BUILT)),
    ("time_grain", "day week month quarter year", _all(BUILT)),
    ("time_grain_calendar", "gregorian fiscal", _all(BUILT)),
    ("time_grain:fiscal_bucket", "", _all(On(FISCAL_BUCKETS))),     # quarter / year, fiscal year not from January
    ("filters", "", _all(BUILT)),
    ("filters.member", "", _all(BUILT)),
    ("filters.op", "eq neq in not_in gt gte lt lte between contains is_null is_not_null", _all(BUILT)),
    ("filters.values", "", _all(BUILT)),
    ("filters.values:several_dates", "", _all(On(TIME_FILTER_MULTI_VALUE))),    # eq, neq, in, not_in on a date
    ("filters.values:unclear", "", _all(VALUES_UNCLEAR)),           # gt, gte, lt, lte: not one value; eq, in: none
    ("filters.null_policy", "include exclude", _all(BUILT)),
    ("having", "", _by(On(HAVING), On(HAVING), TOTALS_HAVING)),
    ("having.measure", "", _all(BUILT)),
    *((f"having.measure:{op}", "", _single(HAVING_DERIVED)) for op in _OPS.split()),
    ("having.measure:not_selected", "", _by(HAVING_NOT_SELECTED, HAVING_NOT_SELECTED, BUILT)),
    ("having.op", "gt gte lt lte between eq neq", _all(BUILT)),
    ("having.values", "", _all(BUILT)),
    ("having.values:unclear", "", _by(VALUES_UNCLEAR, VALUES_UNCLEAR, BUILT)),      # not one value, other than between
    ("compare", "", _by(On(SINGLE_VIEW_COMPARE), BUILT, BUILT)),    # split into two sides: engine/period_sides.py
    ("compare.kind", "previous_period same_period_last_year arbitrary_periods segments", _all(BUILT)),
    ("compare.compare_mode", "same_elapsed_days full_prior_period", _all(BUILT)),
    ("compare.period_a", "", _all(BUILT)),
    ("compare.period_b", "", _all(BUILT)),
    ("compare.filter_left", "", _all(BUILT)),
    ("compare.filter_right", "", _all(BUILT)),
    ("compare.ops", _OPS + " sum", _all(BUILT)),
    ("rank", "", _by(On(RANK), On(RANK), TOTALS_RANK)),
    ("rank.by", "", _all(BUILT)),
    ("rank.by:not_selected", "", _by(On(RANK_BY_NOT_SELECTED), BUILT, BUILT)),
    ("rank.by:derived", "", _single(RANK_BY_DERIVED)),    # each value of ir.Derived, and any other name
    ("rank.direction", "desc asc", _all(BUILT)),
    ("rank.n", "", _all(BUILT)),
    ("rank.rank_mode", "rank dense_rank row_number", _all(BUILT)),
    ("rank.partition_by", "", _by(On(RANK_PARTITION), BUILT, BUILT)),
    ("rank.partition_by:not_grouped", "", _by(RANK_GROUP_NOT_SHOWN, BUILT, BUILT)),
    ("share", "", {**_all(CROSS_SHARE), "single": On(SHARE)}),
    ("share.measure", "", _all(BUILT)),
    ("share.by", "", _all(BUILT)),
    ("share.share_scope", "filtered unfiltered", _all(BUILT)),
    ("share.remainder_row", "", _all(BUILT)),
    ("order_by", "asc desc", _all(BUILT)),
    ("order_by:derived", "", _single(ORDER_BY_DERIVED)),
    ("order_by:not_selected", "", _by(ORDER_BY_NOT_SELECTED, BUILT, BUILT)),      # the database would drop the order
    ("limit", "", _all(BUILT)),
    ("rules", "", _all(BUILT)),
    ("rules:several", "", _all(RULE_ONLY_ONE)),
    ("benchmark", "", {**_all(BENCHMARK_WITH_OTHER_PARTS), "single": BUILT}),
    ("combine", "", _by(On(SINGLE_VIEW_COMPARE), On(CROSS_VIEW), On(CROSS_VIEW))),
    ("combine.side_indices", "", _all(BUILT)),
    ("combine.shared_dimensions", "", _all(BUILT)),
    ("combine.ops", _OPS, _all(BUILT)),
    ("combine.ops:sum", "", _all(_NOT_SUMMABLE)),
    ("combine.ops:many_sides", "", _all(CROSS_OPS_SIDES)),          # an op reads two sides, the rest would be lost
    ("combine.missing_key_policy", "keep_null zero_fill", _all(BUILT)),
    ("combine.baseline_side_index", "", _all(BUILT)),
    ("combine.row_level_requested", "", _all(BUILT)),
]
TABLE: dict[str, Cells] = {name: cells for op, values, cells in _ENTRIES
                           for name in (op, *(f"{op}:{v}" for v in values.split()))}

# operations that do not work together -> cells. By path, because a pair refused on one path works on another.
# On the totals path the groups of a side are not shown, so its limit and order would be lost. A share has one row for
# all that a ranking leaves out: inside groups or over time it is not clear what that row holds.
CONFLICTS: dict[frozenset[str], Cells] = {
    frozenset({"compare", "time_grain"}): {**_all(BUILT), "same_view_compare": On(COMPARE_TREND)},
    frozenset({"rank", "time_grain"}): {**_all(BUILT), "single": On(RANK_WITH_TIME_GRAIN),
                                       "same_view_compare": RANK_WITH_TIME_GRAIN},
    frozenset({"compare", "rank.by:not_selected"}): {**_all(BUILT), "same_view_compare": COMPARE_RANK_NOT_SELECTED},
    frozenset({"rank.partition_by", "share"}): {**_all(BUILT), "single": RANK_WITH_SHARE},
    frozenset({"rank", "time_grain", "share"}): {**_all(BUILT), "single": RANK_WITH_SHARE},
    frozenset({"rules", "share"}): _all(RULE_WITH_SHARE),
    frozenset({"benchmark", "rank"}): _all(BENCHMARK_WITH_OTHER_PARTS),
    frozenset({"benchmark", "share"}): _all(BENCHMARK_WITH_OTHER_PARTS),
    frozenset({"limit", "dimensions"}): _by(BUILT, BUILT, TOTALS_LIMIT),
    frozenset({"limit", "time_grain"}): _by(BUILT, BUILT, TOTALS_LIMIT),
    frozenset({"order_by", "dimensions"}): _by(BUILT, BUILT, TOTALS_ORDER_BY),
    frozenset({"order_by", "time_grain"}): _by(BUILT, BUILT, TOTALS_ORDER_BY),
}

# what a published model may set -> cell (no path, measure type or dialect); read it with `setting`
MODEL_SETTINGS: dict[str, Cell] = {
    "calendar:gregorian": None, "calendar:fiscal_month": None,
    "calendar:4-4-5": RETAIL_CALENDAR, "calendar:4-5-4": RETAIL_CALENDAR, "calendar:5-4-4": RETAIL_CALENDAR,
    "min_group_size": On(PREFIX + "k_anonymity"),
    "max_bytes_scanned": PREFIX + "max_bytes_scanned",
    "entitlement_table": PREFIX + "entitlement_rls",
    "column_masks": PREFIX + "column_mask",
    "pii:mask": On(PII_MASK),
    "pii:allow_aggregate_only": On(PII_COUNT_ONLY),
    "semi_additive_rule:last": None, "semi_additive_rule:latest_snapshot": None,
    "semi_additive_rule:first": On(PREFIX + "semi_additive_first"),
    "semi_additive_rule:avg": On(PREFIX + "semi_additive_avg"),
}

# a declaration of a model that changes how a question must be calculated or disclosed (GEN-5) -> None when it is
# built, else the code that refuses the question (flow/b7_gates.py). Change the entry in the commit that builds it.
DECLARATIONS: dict[str, str | None] = {
    "measure.date": None,
    "calculated_rules": None,
    "dimension.dirty_value_map": None,  # built in step 8 (VAL-25)
    "measure.benchmarks": None,         # built in step 9 (BEN-47); kinds not built are refused by BEN-7
}


def not_built(ir: IRv1) -> str | None:
    """The refusal code of a part of the plan whose declaration is not built. The engine asks it too: a rule or a
    benchmark is never left out silently."""
    return (DECLARATIONS["calculated_rules"] if ir.rules else None) or \
        (DECLARATIONS["measure.benchmarks"] if ir.benchmark is not None else None)


# ================================================================ reading the table
def _codes_in(cell: Cell) -> Iterable[str]:
    if isinstance(cell, dict):
        for c in cell.values():
            yield from _codes_in(c)
    elif cell is not None:
        yield cell.code if isinstance(cell, On) else cell


def _off() -> frozenset[str]:
    """The codes that config turns off. An unknown name is an error: a typing mistake must not leave a feature on."""
    if not config.FEATURES_OFF:
        return frozenset()
    known = {c.removeprefix(PREFIX): c
             for cells in (*TABLE.values(), *CONFLICTS.values(), MODEL_SETTINGS) for c in _codes_in(cells)}
    unknown = config.FEATURES_OFF - set(known)
    if unknown:
        raise ValueError(f"FEATURES_OFF: unknown feature {sorted(unknown)}; known: {sorted(known)}")
    return frozenset(known[n] for n in config.FEATURES_OFF)


def _read(cell: Cell, measure: str, dialect: str) -> str | None:
    if isinstance(cell, dict):
        return next((_read(cell[k], measure, dialect) for k in (measure, dialect) if k in cell), None)
    if isinstance(cell, On):
        return cell.code if cell.code in _off() else None
    return cell


def setting(name: str) -> str | None:
    """None when this setting of a model is built, else its refusal code."""
    return _read(MODEL_SETTINGS[name], "", "")


def decide(op: str, measure: MeasureType, path: Path, dialect: str) -> str | None:
    """None when the operation is built, else its refusal code. A refused parent decides first. An operation that is
    not in the table raises KeyError: it is never taken as built."""
    if op not in TABLE:
        raise KeyError(f"no capability entry for {op}")
    parents = [op[:i] for i, ch in enumerate(op) if ch in ".:"]
    return next((code for name in (*parents, op)
                 if (code := _read(TABLE[name][path], measure, dialect)) is not None), None)


def measure_type(info: policy.ModelInfo, member: str, dialect: str) -> MeasureType:
    """The type of a measure of the model. An id that is not a measure gets a type that allows no sum; the validator
    and the translator refuse the id itself. A combined sum is a "ratio" too: no path may add its values (policy)."""
    ext = info.metric_ext(member)
    if ext is None:
        return "ratio"
    if ext.additivity != "non_additive":
        return "additive" if ext.additivity == "additive" else "stock"
    tree = measure_shapes.classify(info.field(member)["expression"]["sql"], ext.additivity, None, dialect).tree
    kind = measure_shapes.aggregate_type(tree.unnest()) if tree is not None else None
    return {"avg": "average", "count_distinct": "distinct", "min": "min_max", "max": "min_max"}.get(kind, "ratio")


# ================================================================ the operations of a question
_NESTED = ("filters", "having", "compare", "rank", "share")


def literals(annotation) -> set:
    """Every fixed value of a type annotation, also inside a list, a tuple or an optional type."""
    args = get_args(annotation)
    if get_origin(annotation) is Literal:
        return set(args)
    return set().union(*(literals(a) for a in args)) if args else set()


def _flat(value) -> Iterable:
    if isinstance(value, (list, tuple)):
        for v in value:
            yield from _flat(v)
    else:
        yield value


def _walk(model: Contract, prefix: str = "") -> Iterable[str]:
    for name, field in type(model).model_fields.items():
        value = getattr(model, name)
        if value is None or value == [] or value is False:
            continue
        op = prefix + name
        yield op
        if not prefix and name in _NESTED:
            for part in _flat(value):
                yield from _walk(part, f"{name}.")
            continue
        fixed = literals(field.annotation)
        if op == "rank.by":                             # its fixed values are the derived names, one entry below
            continue
        yield from (f"{op}:{v}" for v in _flat(value) if isinstance(v, str) and v in fixed)


def operations_of(ir: IRv1, combine: CrossFactCombine | None) -> frozenset[str]:
    """The operations that one query plan (and the comparison it is a side of) asks for. Those that depend on the
    model, `time_grain:fiscal_bucket`, `rank.partition_by:not_grouped`, `order_by:not_selected` and `filters.values:<x>`, are added by
    `refusal`."""
    ops = set(_walk(ir))
    if combine is not None:
        ops |= {"combine", *_walk(combine, "combine.")}
        if len(combine.side_indices) > 2 and (combine.ops or any("." not in h.measure for h in ir.having)):
            ops.add("combine.ops:many_sides")
    if any("." in h.measure and h.measure not in ir.measures for h in ir.having):
        ops.add("having.measure:not_selected")
    if any(h.op != "between" and len(h.values) != 1 for h in ir.having):
        ops.add("having.values:unclear")
    if ir.rank is not None:
        if "." not in ir.rank.by:                       # a derived name (diff, pct_diff, ...), not a member
            ops.add("rank.by:derived")
        elif ir.rank.by not in ir.measures:
            ops.add("rank.by:not_selected")
    if any("." not in member for member, _ in ir.order_by):
        ops.add("order_by:derived")
    if len(ir.rules) > 1:
        ops.add("rules:several")
    return frozenset(ops)


def _stock_source(info: policy.ModelInfo, measure: str) -> tuple[str, str | None] | None:
    """What the stock measures of one query must have in common: the table and the rule. None for every other measure."""
    ext = info.metric_ext(measure)
    return (measure.split(".", 1)[0], ext.semi_additive_rule) if ext and ext.additivity == "semi_additive" else None


def _model_operations(ir: IRv1, info: policy.ModelInfo) -> Iterable[str]:
    if len({_stock_source(info, m) for m in ir.measures}) > 1:
        yield "measures:not_one_query"
    if ir.time_grain in ("quarter", "year") and bucket_calendar(ir, info.tenant.calendar).fiscal_year_start_month != 1:
        yield "time_grain:fiscal_bucket"
    if ir.view in info.views:
        bucket = (ir.time and ir.time.time_dim) or info.views[ir.view].ext.default_time_dim
        groups = {*ir.dimensions, *([bucket] if ir.time_grain else [])}
        if ir.rank is not None and set(ir.rank.partition_by) - groups:
            yield "rank.partition_by:not_grouped"
        if groups and {m for m, _ in ir.order_by if "." in m} - groups - {*ir.measures, *([ir.rank.by] if ir.rank else [])}:
            yield "order_by:not_selected"
    defaults = [df.filter for df in info.views[ir.view].ext.default_filters] if ir.view in info.views else []
    for f in [*ir.filters, *defaults]:                  # the default filters of the view go through the same filter
        if (f.op in ("gt", "gte", "lt", "lte") and len(f.values) != 1) or (f.op in ("eq", "in") and not f.values):
            yield "filters.values:unclear"                          # Cube would read only the first value
        elif info.kinds.get(f.member) == "time_dimension" and f.op != "between" and len(f.values) > 1:
            yield "filters.values:several_dates"


def refusal(ir: IRv1, combine: CrossFactCombine | None, manifest, dialect: str, *,
            paths: tuple[Path, ...] | None = None) -> str | None:
    """The code of the first part of `ir` that is not built, or None. A part is refused when EVERY path of `paths`
    refuses it. Without `paths`: the path of a plan on its own, or both joined paths for a side of a comparison
    (rows or totals is known only after the dispatch, which then gives the one path)."""
    if paths is None:
        paths = CROSS_PATHS if combine is not None else ("single" if ir.compare is None else "same_view_compare",)
    info = policy.get_model(manifest)
    ops = operations_of(ir, combine) | set(_model_operations(ir, info))
    found: set[str] = set()
    for measure in {measure_type(info, m, dialect) for m in ir.measures}:
        verdicts = [[decide(op, measure, p, dialect) for p in paths] for op in ops]
        verdicts += [[_read(cells[p], measure, dialect) for p in paths]
                     for pair, cells in CONFLICTS.items() if pair <= ops]
        found |= {codes[0] for codes in verdicts if all(codes)}
    return min(found, key=list(REFUSALS).index, default=None)       # a code without an entry is an error, not "built"


def op_refusal(info: policy.ModelInfo, op: str, measures: Iterable[str]) -> str | None:
    """The refusal code of one compare operator on these measures, on any joined path and dialect, or None. An operator
    outside the table is not in the closed set (spec 7A.2)."""
    if f"combine.ops:{op}" not in TABLE:
        return CUSTOM_FORMULA
    return next((code for m in measures for path in CROSS_PATHS for d in DIALECTS
                 if (code := _read(TABLE[f"combine.ops:{op}"][path], measure_type(info, m, d), d))), None)


# ================================================================ the planner prompt
_MODEL_PARTS = frozenset({"rules", "benchmark"})       # parts of a plan that only some models can use


def refused_codes(parts: frozenset[str] = frozenset()) -> list[str]:
    """The codes that the table gives now, on any path, for any measure type and dialect, in the order of REFUSALS.
    `parts`: those of _MODEL_PARTS that this planner may use; the codes of the others are left out."""
    left_out = _MODEL_PARTS - parts
    rows = [(frozenset({op}), row) for op, row in TABLE.items()] + list(CONFLICTS.items())
    cells = [(c, m, d) for ops, row in rows if not left_out & {op.partition(":")[0] for op in ops} for c in row.values()
             for m in MEASURE_TYPES for d in DIALECTS]
    found = {_read(*x) for x in cells}
    return [code for code in REFUSALS if code in found]


def prompt_rules(parts: frozenset[str] = frozenset()) -> str:
    """The limits of the product for the planner (`parts`: see refused_codes). A part that a plan can hold must stay in the plan: the product then
    refuses it with its own code, and nothing is dropped silently."""
    in_table = {c for row in (*TABLE.values(), *CONFLICTS.values()) for c in _codes_in(row)}
    no_plan = [f"  - {code}: {r.planner}" for code, r in REFUSALS.items() if r.planner and code not in in_table]
    refused = [f"  - {REFUSALS[code].planner}" for code in refused_codes(parts)]
    return "\n".join([
        "- A query plan cannot hold these. Return route not_covered with this not_covered_reason and a short",
        "  not_covered_detail:", *no_plan,
        "- These are not built yet. If a line names another way, use that way. Otherwise, if the question asks for one,",
        "  still write it in the plan and never leave it out: the product refuses it and tells the user why:",
        *refused])


_off()                              # a wrong name in config stops the start, not a question
