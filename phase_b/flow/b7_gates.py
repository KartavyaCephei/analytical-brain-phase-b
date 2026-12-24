"""B7 gates for the declarations of a model (spec 3.5, GAT-1..4, GEN-3..6). A question that a declaration would change is
refused while that is not built (capabilities.DECLARATIONS); other questions run. `rule_use`, `benchmark_use`: what the
question names, and the plan does not use or cannot use.

The text for the user names the rule, date, column or benchmark by its business name. When the user may not see a
member of the declaration, the refusal is the general one, without any name (GEN-6)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Collection, Sequence

from phase_b.config import ENGLISH_STOP_WORDS
from phase_b.contracts.ir import Filter, IRv1
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.contracts.s1_ext import Benchmark
from phase_b.contracts.user import UserContext
from phase_b.engine import calculated_rules, capabilities
from phase_b.flow import b4_ambiguity, benchmarks
from phase_b.flow.naming import display_name
from phase_b.index import policy, s2
from phase_b.s1 import value_meaning
from phase_b.s1.item_checks import _word

GENERAL = "deferred_feature"


@dataclass(frozen=True)
class Refused:
    code: str
    text: str            # for the user


# ---------------------------------------------------------------- words
def _stem(word: str) -> str:
    """Without the simple English plural ending."""
    if len(word) > 3 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith(("ses", "xes", "zes", "ches", "shes")):
        return word[:-2]
    if len(word) > 2 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _words(text: str) -> set[str]:
    return {_stem(t) for t in b4_ambiguity.tokens(text)}


def _content(text: str) -> set[str]:
    return {_stem(t) for t in b4_ambiguity.tokens(text) if t not in ENGLISH_STOP_WORDS}


def _in_text(name: str, sq: PlannedSubQuestion, question: str | None, spans: Sequence[str]) -> bool:
    """Do all content words of `name` stand in the text of this card? Its own part; or the whole question, when its part
    is not a literal part of it, or no other card's part has the words (a planner that drops the word cannot pass)."""
    want = _content(name)
    if not want:
        return False
    if want <= _words(sq.question_span):
        return True
    if question is None or not want <= _words(question):
        return False
    if sq.question_span.casefold() not in question.casefold():
        return True
    others = list(spans)
    if sq.question_span in others:
        others.remove(sq.question_span)
    return not any(want <= _words(other) for other in others)


# ---------------------------------------------------------------- what the card uses
def _used_measures(info, plans: Sequence[IRv1]) -> list[str]:
    out: list[str] = []
    for ir in plans:
        named = [*ir.measures, *(h.measure for h in ir.having), *(k for k, _ in ir.order_by)]
        if ir.rank is not None:
            named.append(ir.rank.by)
        if ir.share is not None:
            named.append(ir.share.measure)
        out += [x for x in named if info.is_metric(x) and x not in out]
    return out


def _all_filters(ir: IRv1) -> list[Filter]:
    extra = [*ir.compare.filter_left, *ir.compare.filter_right] if ir.compare is not None else []
    return [*ir.filters, *extra]


def _dates_used(info, ir: IRv1) -> set[str]:
    """The date columns that give this plan its periods; empty: no period."""
    view = info.views[ir.view].ext
    periods = [p for p in ([ir.time] + ([ir.compare.period_a, ir.compare.period_b] if ir.compare else []))
               if p is not None]
    time = ir.time
    if time is None and view.default_time_range is not None:        # B6 takes this default
        time = view.default_time_range
        periods.append(time)
    own = (time.time_dim if time is not None else None) or view.default_time_dim
    used = {p.time_dim or own for p in periods if p.kind != "all_time"}
    if ir.time_grain is not None or ir.compare is not None:
        used.add(own)
    used |= {f.member for f in _all_filters(ir) if info.kinds.get(f.member) == "time_dimension"}
    return used


def _written_by_the_model(info, ir: IRv1, f: Filter) -> bool:
    """A default filter of the area holds stored values that the model wrote."""
    def key(x: Filter):
        return x.member, x.op, sorted(s2.normalize(str(v)) for v in x.values)

    return any(key(f) == key(d.filter) for d in info.views[ir.view].ext.default_filters)


def _dimensions_used(info, sq: PlannedSubQuestion) -> list[str]:
    out: list[str] = []
    for ir in sq.query_plans:
        out += ir.dimensions
        out += [f.member for f in _all_filters(ir) if not _written_by_the_model(info, ir, f)]
        if ir.rank is not None:
            out += ir.rank.partition_by
        if ir.share is not None:
            out.append(ir.share.by)
    dv = sq.distinct_values
    if dv is not None:
        out += [dv.dimension, *(f.member for f in dv.filters)]
    return out


# ---------------------------------------------------------------- what a user may see
_hidden = calculated_rules.hidden


def _area(plans: Sequence[IRv1]) -> str | None:
    return plans[0].view if plans else None


def _named_benchmarks(info, sq, *, plans, question, spans):
    """(members, benchmark) of every typed benchmark of a used measure whose name is in the text of the card."""
    for mid in _used_measures(info, plans):
        for b in info.metric_ext(mid).benchmarks:
            if not isinstance(b, Benchmark) or not _in_text(b.name, sq, question, spans):
                continue
            members = [x for x in (mid, b.measure, b.by, *b.splits, *(f.member for f in b.filters)) if x]
            yield members + [x for r in info.rules if r.name == b.rule
                             for x in calculated_rules.members(info, r, _area(plans))], b


# ---------------------------------------------------------------- the gates
def _date(info, sq, *, plans, **_):
    for ir in plans:
        for mid in _used_measures(info, [ir]):
            date = info.metric_ext(mid).date
            if date is not None and _dates_used(info, ir) - {date}:
                yield [date], (f"{display_name(info, mid)} has its own date, {display_name(info, date)}. "
                               "A calculation by that date is not supported yet.")


def _words_of(rule) -> tuple[str, ...]:
    return rule.name, *rule.other_words, *(rule.labels or [])


def rule_use(info, user: UserContext, sq: PlannedSubQuestion, *, question: str | None = None, spans: Sequence[str] = (),
             options: Sequence[IRv1] | None = None, removed: Collection[str] = ()) -> Refused | None:
    """RUL-9, RUL-22, RUL-24, SHR-5: a rule that this plan cannot use, or that the question names and no query plan uses.
    `options`: the plans that the answer to a question back can give; then each of them must use it.
    `removed`: the rules that a follow-up takes away on purpose; the text may name them."""
    plans = sq.query_plans if options is None else options
    general = Refused(GENERAL, capabilities.SENTENCES[GENERAL])
    used: list[set[str]] = []                                       # by plan: the names of its rules
    phrases = [{_stem(t) for t in phrase} for mid in _used_measures(info, plans)
               for phrase in b4_ambiguity.phrases(info, mid)]
    for ir in plans:
        found = [calculated_rules.find(info, use.name) for use in ir.rules]
        if any(r is None or _hidden(info, user, calculated_rules.members(info, r, ir.view)) for r in found):
            return general
        for code, refused in ((capabilities.RULE_ONLY_ONE, len(found) > 1),
                              (capabilities.RULE_WITH_SHARE, found and ir.share is not None)):
            if refused:
                return Refused(code, capabilities.user_text(code))
        used.append({r.name for r in found})
        phrases += [_content(words) for r in found for words in _words_of(r)]   # "new active customers" has "active customers"
    enough = any if options is None else all
    gone = {_word(name) for name in removed}
    for rule in info.rules:
        if _word(rule.name) in gone or plans and enough(rule.name in names for names in used):
            continue
        if any(_in_text(words, sq, question, spans) and (options is not None and any(rule.name in n for n in used)
                                                         or not any(_content(words) <= p for p in phrases))
               for words in _words_of(rule)):
            if _hidden(info, user, calculated_rules.members(info, rule, _area(plans))):
                return general
            return Refused("rule_not_used", capabilities.user_text("rule_not_used", rule=rule.name))
    return None


def _meaning(info, sq, **_):
    for mid in _dimensions_used(info, sq):
        ext = info.dim_ext.get(mid)
        if ext is not None and ext.dirty_value_map:
            yield [mid], (f"{display_name(info, mid)} has business words for its stored values. "
                          "A question that uses it is not supported yet.")


def word_order(info, sq: PlannedSubQuestion) -> Refused | None:
    """VAL-16: "more than" and the like on a column whose values are business words."""
    filters = [f for ir in sq.query_plans for f in _all_filters(ir)]
    filters += sq.distinct_values.filters if sq.distinct_values is not None else []
    if any(f.op in value_meaning.ORDER_OPS and value_meaning.of(info, f.member) for f in filters):
        return Refused(value_meaning.ORDER_CODE, capabilities.user_text(value_meaning.ORDER_CODE))
    return None


def _benchmark(info, sq, *, plans, question, spans):
    if any(ir.benchmark is not None for ir in plans):               # the field: no name, whether it exists or not
        yield (), capabilities.SENTENCES[capabilities.BENCHMARK_NOT_SUPPORTED]
    for members, b in _named_benchmarks(info, sq, plans=plans, question=question, spans=spans):
        yield members, f"The question names the benchmark \"{b.name}\". A comparison with it is not supported yet."


def benchmark_use(info, user: UserContext, sq: PlannedSubQuestion, *, question: str | None = None,
                  spans: Sequence[str] = (), options: Sequence[IRv1] | None = None) -> Refused | None:
    """BEN-7 to BEN-9: a benchmark that the plan cannot use, or that the question names and the plan leaves out. Asks
    nothing until benchmarks are built."""
    if capabilities.DECLARATIONS["measure.benchmarks"] is not None:
        return None

    def refused(code: str) -> Refused:
        return Refused(code, capabilities.user_text(code))

    plans = sq.query_plans if options is None else options      # a question back: the plans its answer can give
    uses = [ir for ir in plans if ir.benchmark is not None]
    if any(sq.combine is not None or len(ir.measures) != 1 or ir.compare is not None or ir.rank is not None
           or ir.share is not None for ir in uses):
        return refused(capabilities.BENCHMARK_WITH_OTHER_PARTS)
    for ir in uses:
        chosen = benchmarks.choose(info, user, ir.measures[0], ir.benchmark) if ir.benchmark.kind == "benchmark" else None
        if chosen is not None and chosen.kind in ("seasonal_baseline", "peer"):
            return refused("benchmark_kind_not_supported")
    if not uses and any(not _hidden(info, user, members) for members, _ in
                        _named_benchmarks(info, sq, plans=plans, question=question, spans=spans)):
        return refused("benchmark_not_used")
    return None


_GATES = (("measure.date", _date), ("dimension.dirty_value_map", _meaning),
          ("measure.benchmarks", _benchmark))
# the gates that read the text: they also run before a question back, whose answer keeps only the part of the card
TEXT_GATES = frozenset({"measure.benchmarks"})


def check(info, user: UserContext, sq: PlannedSubQuestion, *, question: str | None = None,
          spans: Sequence[str] = (), plans: Sequence[IRv1] | None = None,
          only: frozenset[str] | None = None) -> Refused | None:
    """The first declaration that refuses this card, or None. Run it only after the policy and personal-data checks.
    `plans`: the query plans whose measures count (default: those of the card); `only`: run these gates only."""
    plans = sq.query_plans if plans is None else plans
    for key, gate in _GATES:
        code = capabilities.DECLARATIONS[key]
        if code is None or (only is not None and key not in only):
            continue
        found = next(gate(info, sq, plans=plans, question=question, spans=spans), None)
        if found is None:
            continue
        members, text = found
        return Refused(GENERAL, capabilities.SENTENCES[GENERAL]) if _hidden(info, user, members) else Refused(code, text)
    return None
