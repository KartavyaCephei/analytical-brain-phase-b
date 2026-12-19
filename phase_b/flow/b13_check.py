"""Pure card-local B13 grounding. Explicit units/raw_id_dims override shaped defaults.

Percentages require a known pct unit. CardResult supplies cross-view derivations.
Question exemptions apply only to bare tokens; years need subtitle provenance.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
import re
from typing import Iterable, Mapping

from babel import Locale
from babel.numbers import (NumberFormatError, get_decimal_symbol, get_group_symbol,
                           get_minus_sign_symbol, parse_decimal)
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow.b10_shape import CardResult
from phase_b.flow.steps import ShapedRun


_GENERIC_SCALE_WORDS = frozenset({'thousand', 'million', 'billion', 'trillion', 'k', 'm', 'mn', 'mio', 'mrd',
                                  'bn', 'b', 't', 'tn'})


@lru_cache(maxsize=None)
def _locale_scale_words(babel_locale: str) -> frozenset[str]:
    """Scale words and suffixes from Babel's compact decimal patterns (short and long) plus generic words."""
    words = set(_GENERIC_SCALE_WORDS)
    try:
        formats = Locale.parse(babel_locale).compact_decimal_formats
    except Exception:  # unknown locale: generic words only
        return frozenset(words)
    for style in ('short', 'long'):
        for plurals in formats.get(style, {}).values():
            for pattern in plurals.values():
                words.update(w.lower() for w in re.findall(r'[^\W\d_]+', re.sub(r"'[^']*'", '', getattr(pattern, 'pattern', str(pattern)))))
    return frozenset(words)


@dataclass(frozen=True)
class CheckFailure:
    text: str
    reason: str


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    failures: list[CheckFailure]


def check_card(text: str, sources: Iterable[ShapedRun], *, locale: LocaleConfig,
               units: Mapping[str, str] | None = None,
               raw_id_dims: Iterable[str] | None = None,
               question_numbers: Iterable[object] = (),
               card_result: CardResult | None = None) -> CheckResult:
    """A printed number matches when the scaled source value, rounded half up to the printed decimals, equals it.

    Raw identifiers are accepted as the entire text or after their column name.
    Unknown contexts are checked numerically, never blanked by identifier value.
    No interpretation of directional prose or accounting parentheses is made.
    """
    if text is None:
        return CheckResult(True, [])
    sources = list(sources)
    failures: list[CheckFailure] = []
    values: list[tuple[Decimal, str | None]] = []
    raw_values: dict[str, set[str]] = {}
    raw_keys = (set(raw_id_dims) if raw_id_dims is not None else
                {key for s in sources for key, fmt in s.display_formats.items() if fmt == 'raw_id'})
    explicit_units = dict(units or {})
    work = text
    years = {m.group(1) for s in sources
             for m in re.finditer(r'\b(\d{4})-\d{2}-\d{2}\b', s.subtitle or '')}

    def add(key, value, fallback=None):
        if key in raw_keys:
            if value is not None:
                raw_values.setdefault(key, set()).add(str(value))
            return
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            return
        number = Decimal(str(value))
        if number.is_finite():
            values.append((number, explicit_units.get(key, fallback)))

    def derived(metrics, labels):
        nonlocal work
        for key, value in metrics.items():
            add(key, value)
            if value is None:
                label = labels.get(key)
                if label and label in text:
                    work = work.replace(label, ' ' * len(label))

    for shaped in sources:
        fallback = shaped.unit
        for row in shaped.rows:
            for key, value in row.items():
                add(key, value, fallback)
        if shaped.run.rows_meta is not None:
            for key, value in (shaped.run.rows_meta.grand_total or {}).items():
                add(key, value, fallback)
        derived(shaped.run.derived_metrics, shaped.run.derived_labels)
    if card_result is not None:
        derived(card_result.derived_metrics, card_result.derived_labels)

    def blank_iso(m):
        try:
            date.fromisoformat(m.group())
        except ValueError:
            return m.group()
        return ' ' * len(m.group())
    work = re.sub(r'(?<!\w)\d{4}-\d{2}-\d{2}(?!\w)', blank_iso, work)
    decimal = get_decimal_symbol(locale.babel_locale)
    group = get_group_symbol(locale.babel_locale)
    # Normalize signs without losing a sign placed before a currency symbol.
    for sign in sorted({get_minus_sign_symbol(locale.babel_locale), '−'}, key=len, reverse=True):
        work = work.replace(sign, '-')
    currency = re.escape(locale.currency_symbol) if locale.currency_symbol else None
    currency_part = '(?:' + currency + r'\s*)?' if currency else ''
    mantissa = r'(?:\d+(?:[' + re.escape(decimal + group) + r']\d+)*|' + re.escape(decimal) + r'\d+)'
    pattern = re.compile(r'(?P<sign>[+-]?)' + currency_part + r'(?P<number>' + mantissa + r')(?P<exponent>[eE][+-]?\d+)?')
    scales = {symbol: Decimal(str(scale)) for scale, symbol in locale.compact_scales}
    unit_symbols = {unit for _, unit in values if unit} | set(explicit_units.values())
    symbols = unit_symbols | set(scales) | {'%', 'pp', 'bps'}
    symbols.discard('')
    suffix_pattern = re.compile(r'\s*(' + '|'.join(re.escape(s) for s in sorted(symbols, key=len, reverse=True)) + r')(?!\w)')
    scale_words = _locale_scale_words(locale.babel_locale)
    word_pattern = re.compile(r'\s*([^\W\d_]+)(?!\w)')
    questions: set[Decimal] = set()
    for n in question_numbers:
        if isinstance(n, bool):
            continue
        try:
            questions.add(parse_decimal(n, locale=locale.babel_locale, strict=True) if isinstance(n, str)
                          else Decimal(str(n)))
        except (NumberFormatError, InvalidOperation):
            continue

    for match in pattern.finditer(work):
        token = match.group('number')
        suffix_match = suffix_pattern.match(work, match.end())
        suffix = suffix_match.group(1) if suffix_match else None
        if suffix is None:
            word_match = word_pattern.match(work, match.end())
            if word_match and word_match.group(1).lower() in scale_words:
                failures.append(CheckFailure(match.group() + word_match.group(), 'unknown_scale'))
                continue
        attached = ((match.start() > 0 and work[match.start() - 1].isalnum()) or
                    (match.end() < len(work) and work[match.end()].isalnum()))
        bare = suffix is None and not attached and not match.group('exponent') and match.group() == token
        raw_position = [key for key in raw_keys if
                        re.search(r'(?<!\w)' + re.escape(key) + r'\s*[:=]?\s*$', work[:match.start()])]
        if bare and (raw_position or work.strip() == token):
            candidates = set().union(*(raw_values.get(key, set()) for key in (raw_position or raw_keys)))
            if token in candidates:
                continue
            if raw_position or (candidates and not values):
                failures.append(CheckFailure(token, 'raw_id_mismatch'))
                continue
        try:
            number = parse_decimal(match.group('sign') + token, locale=locale.babel_locale, strict=True)
        except NumberFormatError:
            failures.append(CheckFailure(match.group(), 'invalid_number_format'))
            continue
        if bare and (number in questions or token in years):
            continue
        exponent = int(match.group('exponent')[1:]) if match.group('exponent') else 0
        factor = Decimal(10) ** exponent
        required_unit = None
        if suffix == '%':
            factor *= Decimal('0.01')
            required_unit = 'pct'
        elif suffix in unit_symbols or suffix in {'pp', 'bps'}:
            required_unit = suffix
        elif suffix in scales:
            factor *= scales[suffix]
        places = len(token.rsplit(decimal, 1)[1]) if decimal in token else 0
        step = Decimal(1).scaleb(-places)

        def rounds_to_printed(value):
            # Owner 19 Dec 2026: one rule, round half up (away from zero).
            return (value / factor).quantize(step, rounding=ROUND_HALF_UP) == number
        if not any(rounds_to_printed(value) and
                   (unit == required_unit if required_unit is not None else unit != 'pct')
                   for value, unit in values):
            failures.append(CheckFailure(match.group(), 'number_not_in_card'))
    return CheckResult(not failures, failures)
