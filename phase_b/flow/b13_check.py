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
_GENERIC_SCALE_MAGNITUDES = {
    'k': Decimal(1000), 'm': Decimal(1000000), 'mn': Decimal(1000000), 'mio': Decimal(1000000),
    'b': Decimal(1000000000), 'bn': Decimal(1000000000), 't': Decimal(1000000000000),
    'tn': Decimal(1000000000000), 'thousand': Decimal(1000), 'million': Decimal(1000000),
    'billion': Decimal(1000000000), 'trillion': Decimal(1000000000000), 'mrd': Decimal(1000000000),
}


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


@lru_cache(maxsize=None)
def _locale_scale_word_magnitudes(babel_locale: str) -> dict[str, Decimal]:
    """Map each compact scale word/suffix to its magnitude from Babel's compact decimal patterns
    (the exponent key is the magnitude), plus generic English words. A word's magnitude is only
    meaningful when that magnitude is declared in LocaleConfig.compact_scales.
    When a word appears under several exponent keys, its magnitude is the smallest key
    (the base unit of that word)."""
    mags: dict[str, Decimal] = dict(_GENERIC_SCALE_MAGNITUDES)
    try:
        formats = Locale.parse(babel_locale).compact_decimal_formats
    except Exception:  # unknown locale: generic words only
        return mags
    pending: dict[str, list[Decimal]] = {}
    for style_dict in formats.values():
        for plurals in style_dict.values():
            for exponent_key, pattern in plurals.items():
                try:
                    magnitude = Decimal(str(exponent_key))
                except Exception:
                    continue
                pat = re.sub(r"'[^']*'", '', getattr(pattern, 'pattern', str(pattern)))
                for w in re.findall(r'[^\W\d_]+', pat):
                    pending.setdefault(w.lower(), []).append(magnitude)
    for w, ms in pending.items():
        mags[w] = min(ms)
    return mags


# Direction words per language (Q4). English only: v1 is English-only (owner decision, 19 Dec 2026). Absolute value is used only when one sits directly before the number.
_DIRECTION_WORDS = {
    'en': {'up': frozenset({'up', 'rose', 'risen', 'rise', 'rises', 'increased', 'increase', 'increases', 'grew', 'grown',
                            'grow', 'grows', 'climbed', 'gained', 'jumped', 'higher', 'surged'}),
           'down': frozenset({'down', 'fell', 'fallen', 'fall', 'falls', 'decreased', 'decrease', 'decreases', 'dropped',
                              'drop', 'drops', 'declined', 'decline', 'declines', 'lower', 'shrank', 'shrunk', 'lost'}),
           'links': frozenset({'by'}), 'negations': frozenset({'not', 'no'})},
}


def _direction_before(text: str, babel_locale: str) -> int:
    """+1 / -1 when a direction word (optionally plus a link word such as 'by') directly precedes the number.

    A negation word directly before the direction word cancels it (0: the number is checked with its plain sign).
    """
    words = _DIRECTION_WORDS.get(babel_locale.split('_')[0].lower(), _DIRECTION_WORDS['en'])
    neg = '|'.join(map(re.escape, words['negations']))
    link = '|'.join(map(re.escape, words['links']))
    m = re.search(r'(?<![^\W\d_])(?:(' + neg + r')\s+)?([^\W\d_]+)\s+(?:(?:' + link + r')\s+)?$', text, re.IGNORECASE)
    if not m or m.group(1):
        return 0
    word = m.group(2).lower()
    return 1 if word in words['up'] else -1 if word in words['down'] else 0


_DATE_SKELETONS = ('yMd', 'yMMMd', 'yMMMMd', 'yMMMEd', 'yMMMMEd', 'MMMd', 'MMMMd', 'MMMEd', 'yM', 'yMMM',
                   'yMMMM', 'yQQQ', 'yQQQQ', 'Hm', 'Hms', 'hm', 'hms')
_FIELDS = ('year', 'month', 'day', 'quarter', 'hour24', 'hour12', 'minute', 'second')


def _alternation(values) -> str:
    return '|'.join(re.escape(v) for v in sorted(set(values), key=len, reverse=True))


@lru_cache(maxsize=None)
def _date_patterns(babel_locale: str):
    """Regexes for dates, month-year, quarters and times in the Babel formats of the locale.

    Each entry is (compiled regex, field names in group order, name lookups); values are validated later.
    """
    try:
        loc = Locale.parse(babel_locale)
    except Exception:
        return ()
    raw = list(loc.date_formats.values()) + list(loc.time_formats.values())
    raw += [loc.datetime_skeletons[k] for k in _DATE_SKELETONS if k in loc.datetime_skeletons]
    patterns = {str(getattr(p, 'pattern', p)) for p in raw}
    months = {w: loc.months['format'][w] for w in ('abbreviated', 'wide')}
    days = {w: loc.days['format'][w] for w in ('abbreviated', 'wide')}
    quarters = {w: loc.quarters['format'][w] for w in ('abbreviated', 'wide')}
    lookups = {'monthname': {v.lower(): k for t in months.values() for k, v in t.items()},
               'quartername': {v.lower(): k for t in quarters.values() for k, v in t.items()}}
    compiled = []
    for pattern in patterns:
        parts, fields, ok, has_period = [], [], True, False
        for m in re.finditer(r"'([^']*)'|(([A-Za-z])\3*)|(.)", pattern):
            if m.group(1) is not None:
                parts.append(re.escape(m.group(1)) if m.group(1) else "'")
                continue
            if m.group(2) is None:
                lit = m.group(4)
                parts.append(r'\s+' if lit.isspace() else re.escape(lit))
                continue
            tok, letter = m.group(2), m.group(3)
            size = 'abbreviated' if len(tok) == 3 else 'wide'
            if letter in 'yu':
                parts.append(r'(\d{2})' if len(tok) == 2 else r'(\d{4})')
                fields.append('year2' if len(tok) == 2 else 'year')
            elif letter in 'ML' and len(tok) <= 2:
                parts.append(r'(\d{1,2})'); fields.append('month')
            elif letter in 'ML':
                parts.append('(' + _alternation(months[size].values()) + ')'); fields.append('monthname')
            elif letter == 'd':
                parts.append(r'(\d{1,2})'); fields.append('day')
            elif letter in 'Ec':
                parts.append('(?:' + _alternation(days['abbreviated' if len(tok) <= 3 else 'wide'].values()) + ')')
            elif letter in 'Qq' and len(tok) <= 2:
                parts.append(r'(\d)'); fields.append('quarter')
            elif letter in 'Qq':
                parts.append('(' + _alternation(quarters[size].values()) + ')'); fields.append('quartername')
            elif letter in 'hHKk':
                parts.append(r'(\d{1,2})'); fields.append('hour24' if letter in 'Hk' else 'hour12')
            elif letter == 'm':
                parts.append(r'(\d{2})'); fields.append('minute')
            elif letter == 's':
                parts.append(r'(\d{2})'); fields.append('second')
            elif letter in 'abB':
                parts.append('(?:' + _alternation(loc.periods.values()) + ')'); has_period = True
            else:
                ok = False
                break
        if ok and fields:
            compiled.append((re.compile(r'(?<!\w)' + ''.join(parts) + r'(?!\w)', re.IGNORECASE), tuple(fields), lookups,
                             has_period))
    compiled.sort(key=lambda item: -len(item[0].pattern))
    return tuple(compiled)


_TIME_FIELDS = frozenset({'hour24', 'hour12', 'minute', 'second'})
_TIME_MARKERS_AFTER = re.compile(r'\s*(?:h|am|pm|a\.m\.|p\.m\.)(?!\w)', re.IGNORECASE)
_TIME_MARKERS_BEFORE = re.compile(r'(?<!\w)(?:at|@)\s*$', re.IGNORECASE)


def _in_ranges(month: int, day: int, ranges) -> bool:
    for start, end in ranges:
        for year in range(start.year, end.year + 1):
            try:
                if start <= date(year, month, day) <= end:
                    return True
            except ValueError:
                continue
    return False


def _valid_date_match(match, fields, lookups, allowed_years: set[str], ranges=(), work: str = '',
                      has_period: bool = False) -> bool:
    """Fail closed: True only when the span is a valid date/time that is grounded.

    Yearless numeric dates never qualify; yearless month-name dates only inside the card's date range;
    years only inside the allowed years; times only with a marker (AM/PM, h, at) around them.
    """
    values = dict.fromkeys(_FIELDS)
    for name, text in zip(fields, match.groups()):
        if name == 'year2':
            values['year'] = str(2000 + int(text))
        elif name == 'year':
            values['year'] = text
        elif name in ('monthname', 'quartername'):
            number = lookups[name].get(text.lower())
            if number is None:
                return False
            values[name[:-4]] = int(number)
        else:
            values[name] = int(text)
    if values['year'] is not None and values['year'] not in allowed_years:
        return False
    if values['month'] is not None and not 1 <= values['month'] <= 12:
        return False
    if values['quarter'] is not None and not 1 <= values['quarter'] <= 4:
        return False
    if values['day'] is not None:
        if values['month'] is None:
            return False
        try:  # leap year when no year is printed, so 29 Feb stays valid
            date(int(values['year'] or 2000), values['month'], values['day'])
        except ValueError:
            return False
    limits = {'hour24': 23, 'hour12': 12, 'minute': 59, 'second': 59}
    if not all(values[k] is None or 0 <= values[k] <= limit for k, limit in limits.items()):
        return False
    if _TIME_FIELDS & set(fields):
        return (has_period or bool(_TIME_MARKERS_AFTER.match(work, match.end()))
                or bool(_TIME_MARKERS_BEFORE.search(work[:match.start()])))
    if values['year'] is not None:
        return True
    if 'monthname' in fields:
        return values['day'] is None or _in_ranges(values['month'], values['day'], ranges)
    return False


_RANGE_JOIN = r'\s*(?:-|–|—|to|through|until)\s*'


@lru_cache(maxsize=None)
def _month_numbers(babel_locale: str) -> dict[str, int]:
    """Month name (wide and abbreviated, lower case) -> month number, from Babel."""
    try:
        loc = Locale.parse(babel_locale)
    except Exception:  # unknown locale: no month names, so no day range is recognised
        return {}
    out: dict[str, int] = {}
    for width in ('wide', 'abbreviated'):
        for context in ('format', 'stand-alone'):
            for number, name in loc.months.get(context, {}).get(width, {}).items():
                out[name.lower().rstrip('.')] = number
    return out


def _blank_day_ranges(work: str, babel_locale: str, allowed_years: set[str]) -> str:
    """Blank a day range written with its month and year ("1 to 31 October 2026", "1-31 October 2026",
    "October 1-31, 2026") when both days are valid dates of that month and the year has provenance, the same rule
    as every other date (live finding, 19 Dec 2026: the bare start day failed as number_not_in_card)."""
    months = _month_numbers(babel_locale)
    if not months:
        return work
    name = '(?P<month>' + '|'.join(re.escape(m) for m in sorted(months, key=len, reverse=True)) + r')\.?'
    day_first = re.compile(r'(?<!\w)(?P<d1>\d{1,2})' + _RANGE_JOIN + r'(?P<d2>\d{1,2})\s+' + name
                           + r',?\s+(?P<year>\d{4})(?!\w)', re.IGNORECASE)
    month_first = re.compile(r'(?<!\w)' + name + r'\s+(?P<d1>\d{1,2})' + _RANGE_JOIN + r'(?P<d2>\d{1,2})'
                             + r',?\s+(?P<year>\d{4})(?!\w)', re.IGNORECASE)

    def blank(m):
        if m.group('year') not in allowed_years:
            return m.group()
        month = months.get(m.group('month').lower())
        try:
            first = date(int(m.group('year')), month, int(m.group('d1')))
            last = date(int(m.group('year')), month, int(m.group('d2')))
        except (TypeError, ValueError):
            return m.group()
        return ' ' * len(m.group()) if first <= last else m.group()
    return month_first.sub(blank, day_first.sub(blank, work))


def _blank_locale_dates(work: str, babel_locale: str, allowed_years: set[str], ranges=()) -> str:
    """Blank dates, month-years, quarters and times that are valid in the locale's Babel formats.

    A token with a year is exempt only when the year is in allowed_years (card date range or the question).
    Yearless numeric dates are never exempt; yearless month-name dates only inside `ranges`.
    """
    taken = [False] * len(work)
    for regex, fields, lookups, has_period in _date_patterns(babel_locale):
        for match in regex.finditer(work):
            if any(taken[match.start():match.end()]) or not _valid_date_match(
                    match, fields, lookups, allowed_years, ranges, work, has_period):
                continue
            taken[match.start():match.end()] = [True] * (match.end() - match.start())
    return ''.join(' ' if t else c for c, t in zip(work, taken))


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
    A direction word directly before a number (and no negation) gives it that sign; accounting parentheses are not read.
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
    ranges = []
    for s in sources:
        found = []
        for m in re.finditer(r'(?<!\w)\d{4}-\d{2}-\d{2}(?!\w)', s.subtitle or ''):
            try:
                found.append(date.fromisoformat(m.group()))
            except ValueError:
                continue
        if found:
            ranges.append((min(found), max(found)))
    years = {str(y) for start, end in ranges for y in range(start.year, end.year + 1)}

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
            # B12 is given row_count as card data ("across N zones"): it is a source value too
            add('row_count', shaped.run.rows_meta.row_count)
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
    # Declared magnitudes and symbol -> magnitude, plus Babel/generic word -> magnitude.
    # A word suffix is a valid scale only when its magnitude is declared in compact_scales;
    # a known scale word whose magnitude is not declared fails as unknown_scale (safety deny-list).
    declared_magnitudes = {Decimal(str(scale)) for scale, _symbol in locale.compact_scales}
    symbol_to_scale = {symbol.lower(): Decimal(str(scale)) for scale, symbol in locale.compact_scales}
    babel_word_magnitudes = _locale_scale_word_magnitudes(locale.babel_locale)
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

    allowed_years = years | {str(int(q)) for q in questions if q == q.to_integral_value() and 1000 <= q <= 9999}
    work = _blank_day_ranges(work, locale.babel_locale, allowed_years)
    work = _blank_locale_dates(work, locale.babel_locale, allowed_years, ranges)

    for match in pattern.finditer(work):
        token = match.group('number')
        suffix_match = suffix_pattern.match(work, match.end())
        suffix = suffix_match.group(1) if suffix_match else None
        word_scale = None
        if suffix is None:
            word_match = word_pattern.match(work, match.end())
            if word_match:
                w = word_match.group(1).lower()
                magnitude = symbol_to_scale.get(w) or babel_word_magnitudes.get(w)
                if magnitude is not None:
                    if magnitude in declared_magnitudes:
                        word_scale = magnitude   # valid scale suffix: apply below
                    else:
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
        direction = _direction_before(work[:match.start()], locale.babel_locale)
        if match.group('sign'):
            if direction and (number < 0) != (direction < 0):
                failures.append(CheckFailure(match.group(), 'direction_sign_conflict'))
                continue
        else:
            number *= direction or 1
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
        elif word_scale is not None:
            factor *= word_scale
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
