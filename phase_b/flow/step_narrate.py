"""4e adapters: B12Narrate (NarrateStep) and B13NumberCheck (NumberCheckStep) over narrate_card and check_card.
Thin glue only. Rows stay in memory: nothing here logs rows or narrative text. Synthetic names only (spec 0.1)."""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Iterable, Mapping

from phase_b import config
from phase_b.config import LIMITS, Limits
from phase_b.contracts.response import AnswerCard
from phase_b.contracts.run import QueryRun
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.engine.hidden import Hidden
from phase_b.flow.b12_narrate import narrate_card, summarize_turn
from phase_b.flow.b10_shape import split_derived_key
from phase_b.flow.b13_check import (CheckFailure, CheckResult, _any_word, _numbers, check_card, check_text, is_count,
                                      raw_names_in, sentence_spans)
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.facts import build_facts
from phase_b.flow.name_guard import find_names, is_protectable, mask, protect, protected_names, raw_names, unit_words
from phase_b.flow.steps import Narration, ShapedRun
from phase_b.flow.text_repair import MARKER
from phase_b.index import policy
from phase_b.llm.recording import recorded

# AnswerCard.route -> the kind word narrate_card knows (spec 7.6)
_KIND = {"acknowledge": "acknowledgment"}


def _sources(runs: Iterable[QueryRun], shaped: Mapping[str, ShapedRun]) -> list[ShapedRun]:
    return [shaped[r.run_id] for r in runs if r.run_id in shaped]


_PCT_OPS = {"pct_diff", "ratio"}            # calc.py: pct_diff is "pct"; ratio of equal units is "pct"
_MEASURE_UNIT_OPS = {"diff", "abs_diff", "sum"}  # calc.py: these keep the unit of side a


def _derived_units(sources: list[ShapedRun]) -> dict[str, str]:
    """Unit symbol per derived key, so a backed '5%' is not rejected for a missing unit (spec 9.3)."""
    units: dict[str, str] = {}
    for s in sources:
        for key in [*s.run.derived_metrics, *(s.rows[0] if s.rows else ())]:     # a breakdown: a column per op
            op, _ = split_derived_key(key)
            if op in _PCT_OPS:
                units[key] = "pct"
            elif op in _MEASURE_UNIT_OPS and s.unit:
                units[key] = s.unit
    return units


_NUMBER_REASONS = {"number_not_in_facts", "number_of_another_fact"}


def _question_numbers(question: str, names: Iterable[str], locale: LocaleConfig) -> list:
    """The numbers that the user typed, without the digits of names: the text may repeat them."""
    return [abs(n.value) for n in _numbers(protect(question, frozenset(names)), locale, set()) if n.bare and n.value is not None]


def _without_hidden(text: str, sources: list[ShapedRun]) -> str:
    """The text without "fewer than N" where the result says so (PRV-18), so that its N is not read as a number.
    Spaces keep every place. A sentence that names only groups with a number keeps the words, and fails."""
    groups: dict[str, list[set[str]]] = {}
    known: set[str] = set()
    for s in sources:
        dims = [c.key for c in s.columns if c.kind == "dimension"]
        for row in s.rows:
            names = {str(row[k]).casefold() for k in dims if row.get(k) is not None}
            known |= names
            for v in {str(v) for v in row.values() if isinstance(v, Hidden)}:
                groups.setdefault(v, []).append(names)
        for v in {str(v) for v in s.run.derived_labels.values() if isinstance(v, Hidden)}:
            groups.setdefault(v, []).append(set())
    for words, where in groups.items():
        for start, end in sentence_spans(text):
            sentence = text[start:end].casefold()
            named = {n for n in known if n in sentence}
            if named and not any(not g or g & named for g in where):
                continue
            part = re.sub(rf"(?<!\w){re.escape(words)}(?!\w|[.,]\d)", lambda m: " " * len(m[0]), text[start:end],
                          flags=re.IGNORECASE)
            text = text[:start] + part + text[end:]
    return text


def _check_result(text: str, sources: list[ShapedRun], ctx: LoadedContext, question: str = "") -> CheckResult:
    """The full B13 result (ok + failures): B12 logs the failure codes of a rejected attempt.

    A result with described columns is checked against its typed facts, also when it has none: then no number is right
    (for example two currencies). Results without columns (the steps of a "why" card) are checked against their values.
    A text over both kinds (the turn summary) needs each sentence to pass one of the two."""
    text = _without_hidden(text, sources)
    described = [s for s in sources if s.columns]
    others = [s for s in sources if not s.columns and (s.rows or s.run.derived_metrics)]
    if not described:
        return _check_values(text, sources, ctx, question)
    info = policy.get_model(ctx.manifest)
    locale = info.tenant.locale
    facts, subjects = [], set()
    for card in dict.fromkeys(s.run.sub_question_id for s in described):        # the limit is per card
        facts += build_facts(info, [s for s in described if s.run.sub_question_id == card], limit=LIMITS.max_facts_per_card)
    for s in described:
        subjects |= {(c.name, str(row[c.key])) for c in s.columns if c.kind == "dimension" for row in s.rows
                     if row.get(c.key) is not None}
    # the N of the plan as well: "the top regions" gives no number, and a follow-up takes it from the turn before
    top_n = {s.run.ir.rank.n for s in described if s.run.ir is not None and s.run.ir.rank is not None}
    names = protected_names(info, described, question, ctx.user)
    result = check_text(text, facts, locale=locale, calendar=info.tenant.calendar, names=names, top_n=top_n, raw_names=raw_names(info), subjects=subjects,
                        question_numbers=_question_numbers(question, names, locale))
    if not others or result.ok:
        return result
    # only a sentence whose number is not in the facts can be about the other kind
    right = {i for i in {f.sentence for f in result.failures if f.reason in _NUMBER_REASONS}
             if _check_values(text[slice(*result.sentences[i])], others, ctx, question).ok}
    left = [f for f in result.failures if f.reason == "raw_name" or f.sentence not in right]
    return CheckResult(not left, left, result.sentences, result.stated | right)


def _check_values(text: str, sources: list[ShapedRun], ctx: LoadedContext, question: str) -> CheckResult:
    """The number check by value alone, sentence by sentence. The names of a "why" step are known from its numbers
    ("delta:<category>"), so their digits are no numbers and an internal name is refused, as on a data card."""
    info = policy.get_model(ctx.manifest)
    locale, names, raw = info.tenant.locale, frozenset(), frozenset()
    steps = [s for s in sources if s.run.purpose == "rca_step"]
    if steps:
        units = unit_words(locale, (s.unit for s in steps))
        shown = {key.partition(":")[2] for s in steps for key in s.run.derived_metrics if ":" in key} - set(info.kinds)
        names = protected_names(info, steps, question, ctx.user) | {n for n in shown if is_protectable(n, units)}
        raw = {n.casefold() for n in raw_names(info)} - {n.casefold() for n in shown}
    asked, failures, stated = _question_numbers(question, names, locale), [], set()
    work, spans = protect(text, names), sentence_spans(text)
    for i, (start, end) in enumerate(spans):
        part = work[start:end]
        counts = {n.value for n in _numbers(part, locale, set()) if n.value in asked
                  and is_count(part[:n.match.start()], part[n.end:])}
        found = check_card(part, sources, locale=locale, units=_derived_units(sources), question_numbers=counts)
        failures += [CheckFailure(f.text, f.reason, i) for f in found.failures]
        failures += [CheckFailure(name, "raw_name", i) for name in raw_names_in(work[start:end], raw)]
        if re.search(r"\d", work[start:end]):
            stated.add(i)
    return CheckResult(not failures, failures, spans, frozenset(stated))


# English only, as the comparison words of the check
_CAUSE = _any_word(r"because|caused\s+by|due\s+to|owing\s+to|thanks\s+to|as\s+a\s+result\s+of|driven\s+by|led\s+to|"
                   r"attributable\s+to")


def _writer_check(ctx: LoadedContext, question: str = ""):
    """The check of a text that B12 has just written: B13, and what only a writer can do wrong: a marker of no fact
    (7.5), and a cause without a "why" step that found it (TXT-8)."""
    def check(text: str, sources: Iterable[ShapedRun]) -> CheckResult:
        sources = list(sources)
        result = _check_result(text, sources, ctx, question)
        shown = {str(v) for s in sources for c in s.columns if c.kind == "dimension" for row in s.rows
                 if (v := row.get(c.key)) is not None} | {c.name for s in sources for c in s.columns}
        work = mask(text, ((a, b) for a, b, _ in find_names(text, shown)))
        found = [(m, "unknown_marker") for m in MARKER.finditer(work)]
        if not any(s.run.purpose == "rca_step" for s in sources):
            found += [(m, "cause_not_known") for m in _CAUSE.finditer(work)]
        failures = result.failures + [CheckFailure(m.group(), code, i) for m, code in found
                                      for i, (start, end) in enumerate(result.sentences) if start <= m.start() < end]
        return CheckResult(not failures, failures, result.sentences, result.stated)
    return check


class B13NumberCheck:
    """NumberCheckStep. Numbers are parsed with the tenant locale of `ctx` (owner Q1, 19 Dec 2026)."""

    def check(self, ctx: LoadedContext, narrative: str | None, runs: list[QueryRun],
              shaped: Mapping[str, ShapedRun], question: str = "") -> bool:
        if narrative is None:
            return True
        return _check_result(narrative, _sources(runs, shaped), ctx, question).ok


class TurnSummarizer:
    """AnswerBuilder(summarize=...): the turn summary (TXT-21) from the accepted texts of the data and why cards, checked
    against the results of those cards. The call is counted in the returned Narration, also without a text."""

    def __init__(self, llm: Any, *, limits: Limits = LIMITS) -> None:
        self._llm = llm
        self._limits = limits

    async def __call__(self, ctx: LoadedContext, cards: list[AnswerCard], runs_by_card: Mapping[str, list[QueryRun]],
                       shaped: Mapping[str, ShapedRun]) -> tuple[str | None, Narration]:
        heads = [SimpleNamespace(verified=True, text=c.narrative, runs=_sources(runs_by_card.get(c.sub_question_id, []), shaped))
                 for c in cards if c.route in ("data", "why") and c.narrative and not c.narrative_notice]
        res = await summarize_turn(heads, ctx, recorded(self._llm, "summary"), _writer_check(ctx), limits=self._limits)
        return res.text, Narration(text=res.text, llm_calls=res.llm_calls, tokens_in=res.tokens_in,
                                   tokens_out=res.tokens_out, cost_usd=res.cost_usd)


class B12Narrate:
    """NarrateStep.
    `number_style`: how the writer gives numbers (7.5; None: the setting)."""
    def __init__(self, llm: Any, *, limits: Limits = LIMITS, number_style: config.NumberStyle | None = None) -> None:
        self._llm = llm
        self._limits = limits
        self._style = number_style or config.NUMBER_STYLE

    async def narrate(self, ctx: LoadedContext, card: AnswerCard, runs: list[QueryRun],
                      shaped: Mapping[str, ShapedRun], question: str) -> Narration:
        kind = "empty" if card.status == "empty" else _KIND.get(card.route, card.route)
        sources = _sources(runs, shaped)
        described = [s for s in sources if s.columns]
        facts = build_facts(policy.get_model(ctx.manifest), described, limit=LIMITS.max_facts_per_card) if described else []
        like = SimpleNamespace(kind=kind, runs=sources, visuals=list(card.kpi_cards) + list(card.charts), definitions={},
                               question=question, part=card.question_span, facts=facts, number_style=self._style)
        res = await narrate_card(like, ctx, recorded(self._llm, "narrate", card=card.sub_question_id), _writer_check(ctx, question), limits=self._limits)
        return Narration(text=res.narrative, llm_calls=res.llm_calls, tokens_in=res.tokens_in, tokens_out=res.tokens_out,
                         cost_usd=res.cost_usd, notice=res.narrative_notice, reason=res.reason,
                         headline=res.headline, follow_ups=tuple(res.follow_ups))
