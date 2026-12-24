"""How a text is put right without an LLM (v1.1 TXT-18, 7.5): remove failed sentences, write the numbers of facts."""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from decimal import ROUND_HALF_UP, Decimal

from babel.numbers import format_decimal, get_currency_symbol

from phase_b.config import LIMITS
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow.b13_check import _CHANGES, _POINTS_BACK, CheckFailure, sentence_spans
from phase_b.flow.facts import Fact
from phase_b.flow.name_guard import _CODES

# a sentence that means nothing, or something else, without the one before it: these words at its start, or "it" and
# "they" anywhere (_POINTS_BACK). English only, as the check.
_LINKS_BACK = re.compile(r"\W*(?:however|but|yet|so|thus|therefore|hence|still|also|instead|otherwise|both|such|then|"
                         r"by\s+contrast|in\s+contrast|as\s+a\s+result|the\s+(?:former|latter))(?!\w)", re.IGNORECASE)
MARKER = re.compile(r"\{\s*(\w+)\s*\}")


def split_sentences(text: str) -> list[str]:
    """The sentences with the space around them: joined, they are the text again."""
    return [text[a:b] for a, b in sentence_spans(text)]


def drop_parts(parts: Sequence[str], failed: Iterable[int]) -> list[str]:
    """The parts without the failed ones, and without each next one that points back to a removed one."""
    failed, out, removed = set(failed), [], False
    for i, part in enumerate(parts):
        removed = i in failed or removed and bool(_LINKS_BACK.match(part) or _POINTS_BACK.match(part))
        if not removed:
            out.append(part)
    return out


def drop_failed(text: str, failures: Sequence[CheckFailure], sentences: Sequence[tuple[int, int]]) -> str | None:
    """The text without its failed sentences. `sentences`: CheckResult.sentences, where the check has cut the text (it
    knows the names, so the dot of "St. A" ends nothing). None: nothing is left, or the failure has no place."""
    failed = {f.sentence for f in failures}
    if not failed or max(failed) >= len(sentences):
        return None
    parts = drop_parts([text[a:b] for a, b in sentences], failed)
    while parts and parts[-1].rstrip().endswith(":"):           # a heading without its list
        parts.pop()
    return "".join(parts).strip() or None


# ================================================================ the number of a fact as text
def _rounded(value: Decimal, places: int) -> Decimal:
    """Half up, as the number check. A small value keeps two digits: it is not zero."""
    if value and abs(value) < Decimal(1).scaleb(-places):
        places = 1 - value.adjusted()
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP).normalize()


def _ordinal(n: int) -> str:
    last = "th" if n % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{last}"


def number_text(fact: Fact, locale: LocaleConfig, *, full: bool = False) -> str:
    """The one way a fact is written, for the prompt and for a marker, in the tenant's locale. A change is written as its
    size: the words around it say "up" or "down". `full`: never a scale ("95,250", not "95.25 K")."""
    value, unit = fact.value, fact.unit
    if fact.kind == "rank":
        return _ordinal(int(value))
    if fact.kind in _CHANGES:
        value = abs(value)
    scale = ""
    if unit in ("pct", "pp"):
        value *= 100
    elif abs(value) >= LIMITS.compact_numbers_from and fact.kind != "row_count" and not full:
        size, scale = max(((Decimal(str(s)), f" {name}") for s, name in locale.compact_scales if abs(value) >= s),
                          default=(Decimal(1), ""))
        value /= size
    text = format_decimal(_rounded(value, locale.decimal_places), locale=locale.babel_locale,
                          decimal_quantization=False) + scale
    if unit in (None, "pct"):
        return text + ("%" if unit else "")
    if unit in _CODES and locale.currency_placement == "prefix" and value >= 0:
        symbol = get_currency_symbol(unit, locale.babel_locale)
        if not symbol.isalpha():
            return symbol + text
    return f"{text} {unit}"


def fill_markers(text: str, facts: Sequence[Fact], locale: LocaleConfig) -> str:
    """"{f1}" becomes the number of the first fact, with its unit. A marker of no fact stays as it is, and the check
    then refuses its sentence."""
    numbers = {f"f{i}": number_text(f, locale) for i, f in enumerate(facts, 1)}
    out, end = "", 0
    for m in MARKER.finditer(text):
        number = numbers.get(m[1])
        if number is None:
            continue
        before = text[end:m.start()]
        for sign in re.findall(r"^\W*?(?=\d)", number):         # "${f1}": the symbol is a part of the number
            before = before.removesuffix(sign) if sign.strip("-") else before
        out, end = out + before + number, m.end()
        unit = re.search(r"\D*$", number)[0].strip()
        if unit and (again := re.match(r"\s*" + re.escape(unit) + r"(?!\w)", text[end:])):
            end += again.end()
    return out + text[end:]
