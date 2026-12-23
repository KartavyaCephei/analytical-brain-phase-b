"""Pure card-local B13 grounding. Explicit units/raw_id_dims override shaped defaults.

Percentages require a known pct unit. CardResult supplies cross-view derivations.
Question exemptions apply only to bare tokens; years need subtitle provenance.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from os.path import commonprefix
import re
from typing import Iterable, Mapping

from babel import Locale
from babel.numbers import (NumberFormatError, get_currency_symbol, get_decimal_symbol, get_group_symbol,
                           get_minus_sign_symbol, parse_decimal)
from phase_b.config import LIMITS
from phase_b.contracts.s1_ext import CalendarConfig, LocaleConfig
from phase_b.flow.b10_shape import CardResult
from phase_b.flow.facts import OVERALL, Fact
from phase_b.flow.naming import readable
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


def _date_values(match, fields, lookups) -> dict | None:
    """Field -> value of a date match; None for an unknown month or quarter name."""
    values = dict.fromkeys(_FIELDS)
    for name, text in zip(fields, match.groups()):
        if name == 'year2':
            values['year'] = str(2000 + int(text))
        elif name == 'year':
            values['year'] = text
        elif name in ('monthname', 'quartername'):
            number = lookups[name].get(text.lower())
            if number is None:
                return None
            values[name[:-4]] = int(number)
        else:
            values[name] = int(text)
    return values


def _valid_date_match(match, fields, lookups, allowed_years: set[str], ranges=(), work: str = '',
                      has_period: bool = False) -> bool:
    """Fail closed: True only when the span is a valid date/time that is grounded.

    Yearless numeric dates never qualify; yearless month-name dates only inside the card's date range;
    years only inside the allowed years; times only with a marker (AM/PM, h, at) around them.
    """
    values = _date_values(match, fields, lookups)
    if values is None:
        return False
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


def _blank(work: str, spans) -> str:
    out = list(work)
    for start, end in spans:
        out[start:end] = ' ' * (end - start)
    return ''.join(out)


def _day_ranges(work: str, babel_locale: str, allowed_years: set[str]) -> list[tuple[int, int, date, date]]:
    """(start, end, first day, last day) of each day range written with its month and year ("1 to 31 October 2026", "1-31 October 2026",
    "October 1-31, 2026") when both days are valid dates of that month and the year has provenance, the same rule
    as every other date (live finding, 19 Dec 2026: the bare start day failed as number_not_in_card)."""
    months = _month_numbers(babel_locale)
    if not months:
        return []
    name = '(?P<month>' + '|'.join(re.escape(m) for m in sorted(months, key=len, reverse=True)) + r')\.?'
    day_first = re.compile(r'(?<!\w)(?P<d1>\d{1,2})' + _RANGE_JOIN + r'(?P<d2>\d{1,2})\s+' + name
                           + r',?\s+(?P<year>\d{4})(?!\w)', re.IGNORECASE)
    month_first = re.compile(r'(?<!\w)' + name + r'\s+(?P<d1>\d{1,2})' + _RANGE_JOIN + r'(?P<d2>\d{1,2})'
                             + r',?\s+(?P<year>\d{4})(?!\w)', re.IGNORECASE)

    found = []
    for regex in (day_first, month_first):
        for m in regex.finditer(_blank(work, (f[:2] for f in found))):
            if m.group('year') not in allowed_years:
                continue
            month = months.get(m.group('month').lower())
            try:
                first = date(int(m.group('year')), month, int(m.group('d1')))
                last = date(int(m.group('year')), month, int(m.group('d2')))
            except (TypeError, ValueError):
                continue
            if first <= last:
                found.append((m.start(), m.end(), first, last))
    return found


def _locale_dates(work: str, babel_locale: str, allowed_years: set[str], ranges=()) -> list[tuple[int, int, dict]]:
    """(start, end, values) of dates, month-years, quarters and times that are valid in the locale's Babel formats.

    A token with a year is exempt only when the year is in allowed_years (card date range or the question).
    Yearless numeric dates are never exempt; yearless month-name dates only inside `ranges`.
    """
    taken, found = [False] * len(work), []
    for regex, fields, lookups, has_period in _date_patterns(babel_locale):
        for match in regex.finditer(work):
            if any(taken[match.start():match.end()]) or not _valid_date_match(
                    match, fields, lookups, allowed_years, ranges, work, has_period):
                continue
            taken[match.start():match.end()] = [True] * (match.end() - match.start())
            found.append((match.start(), match.end(), _date_values(match, fields, lookups)))
    return found


@dataclass(frozen=True)
class CheckFailure:
    text: str
    reason: str
    sentence: int = 0       # index in CheckResult.sentences; check_card reads the text as one


@dataclass(frozen=True)
class _Number:
    """One number token of a text, read in the tenant's locale."""
    match: re.Match
    token: str
    suffix: str | None              # a unit or scale symbol
    word: str                       # text of the scale word after it, when its magnitude is not declared
    value: Decimal | None           # with its sign; None: not a number in this locale
    factor: Decimal
    required_unit: str | None
    end: int                        # after the unit or scale
    attached: bool
    bare: bool

    @property
    def text(self) -> str:
        return self.match.group()

    def rounds_from(self, value: Decimal, printed: Decimal) -> bool:
        """Owner 19 Dec 2026: one rule, round half up (away from zero) to the printed decimals."""
        step = Decimal(1).scaleb(printed.as_tuple().exponent)
        return (value / self.factor).quantize(step, rounding=ROUND_HALF_UP) == printed


def _plain_minus(work: str, babel_locale: str) -> str:
    """One minus sign, without losing a sign placed before a currency symbol."""
    for sign in sorted({get_minus_sign_symbol(babel_locale), '−'}, key=len, reverse=True):
        work = work.replace(sign, '-')
    return work


def is_count(before: str, after: str) -> bool:
    """The number counts what the user asked for: "the top 5", "the last 30 days". It is not a value of the result."""
    return bool(_TOP_CUE.search(before) or _TIME_UNIT.match(after))


def _question_values(question_numbers: Iterable[object], babel_locale: str) -> set[Decimal]:
    questions: set[Decimal] = set()
    for n in question_numbers:
        if isinstance(n, bool):
            continue
        try:
            questions.add(parse_decimal(n, locale=babel_locale, strict=True) if isinstance(n, str)
                          else Decimal(str(n)))
        except (NumberFormatError, InvalidOperation):
            continue
    return questions


def _years_of(questions: set[Decimal]) -> set[str]:
    return {str(int(q)) for q in questions if q == q.to_integral_value() and 1000 <= q <= 9999}


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    failures: list[CheckFailure]
    sentences: list[tuple[int, int]] = field(default_factory=list)      # check_text: (start, end) by CheckFailure.sentence
    stated: frozenset[int] = frozenset()        # check_text: the sentences that state a fact (a number or a comparison)


def _numbers(work: str, locale: LocaleConfig, unit_symbols: set[str],
             aliases: Mapping[str, str] | None = None) -> Iterable[_Number]:
    """Every number of the text. `aliases`: words that stand for a unit symbol ("percent" -> "%")."""
    aliases = aliases or {}
    decimal = get_decimal_symbol(locale.babel_locale)
    group = get_group_symbol(locale.babel_locale)
    currency = re.escape(locale.currency_symbol) if locale.currency_symbol else None
    currency_part = '(?:' + currency + r'\s*)?' if currency else ''
    mantissa = r'(?:\d+(?:[' + re.escape(decimal + group) + r']\d+)*|' + re.escape(decimal) + r'\d+)'
    pattern = re.compile(r'(?P<sign>[+-]?)' + currency_part + r'(?P<number>' + mantissa + r')(?P<exponent>[eE][+-]?\d+)?')
    scales = {symbol: Decimal(str(scale)) for scale, symbol in locale.compact_scales}
    symbols = unit_symbols | set(scales) | {'%', 'pp', 'bps'} | set(aliases)
    symbols.discard('')
    suffix_pattern = re.compile(r'\s*(' + '|'.join(re.escape(s) for s in sorted(symbols, key=len, reverse=True)) + r')(?!\w)')
    # Declared magnitudes and symbol -> magnitude, plus Babel/generic word -> magnitude.
    # A word suffix is a valid scale only when its magnitude is declared in compact_scales;
    # a known scale word whose magnitude is not declared fails as unknown_scale (safety deny-list).
    declared_magnitudes = {Decimal(str(scale)) for scale, _symbol in locale.compact_scales}
    symbol_to_scale = {symbol.lower(): Decimal(str(scale)) for scale, symbol in locale.compact_scales}
    babel_word_magnitudes = _locale_scale_word_magnitudes(locale.babel_locale)
    word_pattern = re.compile(r'\s*([^\W\d_]+)(?!\w)')

    for match in pattern.finditer(work):
        token = match.group('number')
        suffix_match = suffix_pattern.match(work, match.end())
        suffix = suffix_match.group(1) if suffix_match else None
        suffix = aliases.get(suffix, suffix)
        end = suffix_match.end() if suffix_match else match.end()
        word_scale, undeclared = None, ''
        if suffix is None:
            word_match = word_pattern.match(work, match.end())
            if word_match:
                w = word_match.group(1).lower()
                magnitude = symbol_to_scale.get(w) or babel_word_magnitudes.get(w)
                if magnitude is not None:
                    if magnitude in declared_magnitudes:
                        word_scale, end = magnitude, word_match.end()   # valid scale suffix: apply below
                    else:
                        undeclared = word_match.group()
        attached = ((match.start() > 0 and work[match.start() - 1].isalnum()) or
                    (match.end() < len(work) and work[match.end()].isalnum()))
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
        try:
            value = parse_decimal(match.group('sign') + token, locale=locale.babel_locale, strict=True)
        except NumberFormatError:
            value = None
        yield _Number(match, token, suffix, undeclared, value, factor, required_unit, end, attached,
                      suffix is None and not attached and not match.group('exponent') and match.group() == token)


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
    work = _plain_minus(work, locale.babel_locale)
    unit_symbols = {unit for _, unit in values if unit} | set(explicit_units.values())
    questions = _question_values(question_numbers, locale.babel_locale)
    allowed_years = years | _years_of(questions)
    work = _blank(work, (r[:2] for r in _day_ranges(work, locale.babel_locale, allowed_years)))
    work = _blank(work, (d[:2] for d in _locale_dates(work, locale.babel_locale, allowed_years, ranges)))

    for n in _numbers(work, locale, unit_symbols):
        match, token = n.match, n.token
        if n.word:
            failures.append(CheckFailure(n.text + n.word, 'unknown_scale'))
            continue
        raw_position = [key for key in raw_keys if
                        re.search(r'(?<!\w)' + re.escape(key) + r'\s*[:=]?\s*$', work[:match.start()])]
        if n.bare and (raw_position or work.strip() == token):
            candidates = set().union(*(raw_values.get(key, set()) for key in (raw_position or raw_keys)))
            if token in candidates:
                continue
            if raw_position or (candidates and not values):
                failures.append(CheckFailure(token, 'raw_id_mismatch'))
                continue
        number = n.value
        if number is None:
            failures.append(CheckFailure(n.text, 'invalid_number_format'))
            continue
        if n.bare and (number in questions or token in years):
            continue
        direction = _direction_before(work[:match.start()], locale.babel_locale)
        if match.group('sign'):
            if direction and (number < 0) != (direction < 0):
                failures.append(CheckFailure(n.text, 'direction_sign_conflict'))
                continue
        else:
            number *= direction or 1
        if not any(n.rounds_from(value, number) and
                   (unit == n.required_unit if n.required_unit is not None else unit != 'pct')
                   for value, unit in values):
            failures.append(CheckFailure(n.text, 'number_not_in_card'))
    return CheckResult(not failures, failures)


# ================================================================ v1.1: a text against typed facts (TXT-13 to TXT-16)
# English only, as _DIRECTION_WORDS (v1 is English-only).
_PERCENT_WORDS = {'percent': '%', 'per cent': '%', 'percentage point': 'pp', 'percentage points': 'pp',
                  'basis point': 'bps', 'basis points': 'bps'}
_SHORT_FORMS = frozenset('eg ie vs approx no etc incl excl st dr mr mrs ms inc ltd co corp dept est fig max min avg'.split())
_CHANGES = frozenset({'diff', 'pct_change', 'biggest_rise', 'biggest_fall'})
_ABSOLUTE = 'absolute difference'       # facts.py label: a difference without a direction


def _any_word(words: str) -> re.Pattern:
    return re.compile(r'(?<!\w)(?:' + words + r')(?!\w)', re.IGNORECASE)


_CLAUSE = re.compile(r'[;()]|[,:](?!\d)|\s[-–—]\s|(?<!\w)(?:compared\s+(?:with|to)|and|or|but|while|whereas|with|against|'
                     r'versus|vs|followed|ahead|behind|than|to|from|then|before|plus|by)(?!\w)', re.IGNORECASE)
_CONTRAST = re.compile(r'\s*(?:compared|against|versus|vs|than|from)(?!\w)', re.IGNORECASE)
_REFERENCE = re.compile(r'(?<!\w)(?:compared\s+(?:with|to)|versus|vs\.?|than|against|over|from)\s+(?:in\s+|the\s+)*$',
                        re.IGNORECASE)
# "a lead of 5", "the increase in May was 5", "ahead by 5" / "5 more", "a 5 K drop": the number is a difference
_UP = _DIRECTION_WORDS['en']['up'] | {'gain', 'gains'}
_DOWN = _DIRECTION_WORDS['en']['down'] | {'loss', 'losses'}
_DIFFERENCE = 'change|difference|gap|margin|swing|growth|lead|' + '|'.join(sorted(_UP | _DOWN))
_DIFFERENCE_BEFORE = re.compile(r'(?<!\w)(?:by|(?:' + _DIFFERENCE + r')(?!\w)[^.;,]*?(?:of|is|was|were|at|:))\s*$', re.IGNORECASE)
_DIFFERENCE_AFTER = re.compile(r'\s+(?:more|less|fewer|ahead|behind|above|below|larger|smaller|' + _DIFFERENCE + r')(?!\w)',
                               re.IGNORECASE)
# the same, so sure that the number can be no amount and no share
_CHANGE_NOUN = 'change|difference|gap|margin|swing|growth|lead|increase|decrease|rise|fall|drop|decline|gain|loss'
_ONLY_DIFFERENCE = (
    re.compile(r'(?<!\w)(?:(?<!followed\s)by|(?:' + _CHANGE_NOUN + r')(?!\w)[^.;,]*?(?:of|is|was|were|at|:))\s*$', re.IGNORECASE),
    re.compile(r'\s+(?:more|less|fewer|ahead|behind|higher|lower|larger|smaller|' + _CHANGE_NOUN + r')(?!\w)', re.IGNORECASE))
# words between "rose by" and its number that do not change what kind of number it is
_HEDGES = re.compile(r'(?<!\w)(?:(?:about|around|nearly|almost|roughly|approximately|some|only|just|over|above|under|below|'
                     r'more\s+than|less\s+than|fewer\s+than|at\s+least|at\s+most|an?|the)\s+)+$', re.IGNORECASE)
_TOP_CUE = re.compile(r'(?<!\w)(?:top|bottom|first|last|largest|highest|biggest|smallest|lowest)\s+$', re.IGNORECASE)
_MADE_UP = re.compile(r'(?<!\w)(?:made|make|makes|making)\s+up\s+$', re.IGNORECASE)
_POINTS_BACK = re.compile(r"\W*(?:this|that|these|those)(?!\w)|.*?(?<!\w)(?:it|its|they|their|them)(?!\w)",
                          re.IGNORECASE | re.DOTALL)
_BASELINE_CUE = _any_word('previous|previously|prior|earlier|ago|baseline|before|last|from|against|compared|versus|vs|than|with')
_EARLIER = re.compile(r'(?<!\w)(?:previous|previously|prior|earlier|ago|baseline)(?!\w)|(?<!\w)from\s+$', re.IGNORECASE)
_TOTAL_CUE = _any_word('total|totals|totalled|totaled|overall|altogether|combined|together|whole|sum')
_OF_TOTAL = re.compile(r'(?<!\w)(?:of|from)\s+(?:the\s+|a\s+|an\s+)?(?:\w+\s+)?total(?:\s+of)?\s*$', re.IGNORECASE)
_IS_TOTAL = re.compile(r'(?<!\w)total(?:s|led|ed)?(?:\s+[^\W\d_]+)?(?:\s+(?:of|is|was|were|at|reached))?\s*$', re.IGNORECASE)
_RATIO_CUE = _any_word('ratio|times|per|rate')
_RANK_CUE = re.compile(r'(?:(?<!\w)(?:rank|ranks|ranked|ranking|place|position|number|no\.)|#)\s*$', re.IGNORECASE)
_BOUND = re.compile(r'(?<!\w)(?:(more\s+than|over|above)|(?:less\s+than|fewer\s+than|under|below))\s+$', re.IGNORECASE)
_THRESHOLD = re.compile(r'(?<!\w)(?:(more\s+than|over|above|at\s+least|exceed(?:s|ed|ing)?)|(?:less\s+than|fewer\s+than|under|below|'
                        r'at\s+most|up\s+to))\s+$', re.IGNORECASE)
_TIME_UNIT = re.compile(r'[\s-]+(?:day|week|month|quarter|year|hour|minute)s?(?!\w)', re.IGNORECASE)
_ORDINALS = {w: i for i, w in enumerate('second third fourth fifth sixth seventh eighth ninth tenth'.split(), 2)}
_SUPERLATIVE = re.compile(r'(?<!\w)(?<!at\s)(?:(' + '|'.join(_ORDINALS) + r')[\s-]+)?(?:(most(?!\s+(?:of|recent|likely))|largest|'
                          r'highest|biggest|greatest|leads|led|leading)|(least|smallest|lowest|fewest))(?!\w)', re.IGNORECASE)
_HALF = re.compile(r'(?<!\w)(?<!first\s)(?<!second\s)(?<!last\s)(?:(half|halved)|(twice|double|doubled))(?![\s-]+year)(?!\w)',
                   re.IGNORECASE)
_MOVE = _any_word('(' + '|'.join(sorted((_UP | _DOWN) - {'higher', 'lower'})) + ')')
_FROM = re.compile(r'(?<!\w)(?:from|compared\s+(?:with|to)|against|versus|vs\.?|than)\s+$', re.IGNORECASE)
_TO = re.compile(r'(?<!\w)to\s+$', re.IGNORECASE)
_STEADY = _any_word('steady|steadily|consistent|consistently|continuous|continuously|constantly|every|each|throughout')
_NO_MOVE = re.compile(r'(?<!\w)(?:made|make|makes|making|set|broken|break|breaks|breaking|add|adds|added)\s+$', re.IGNORECASE)
_NEGATED = re.compile(r"(?:(?<!\w)(?:not|no|never|without)|n['’]t)\s+(?:\w+\s+)?$", re.IGNORECASE)
_MORE_THAN = re.compile(r'(?<!\w)(?:(?:(more|higher|greater|larger|bigger)|(?:less|lower|fewer|smaller))(?!\w)[^.;]*?\sthan|'
                        r'(above|ahead\s+of|beats?|exceed(?:s|ed)|surpass(?:es|ed)|outperform(?:s|ed))|'
                        r'(?:below|behind|trail(?:s|ed)))\s+(?:in\s+|the\s+|that\s+of\s+)*$', re.IGNORECASE)


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of each sentence, in order. A short form, a decimal and a next word in lower case end nothing."""
    out, start = [], 0
    for m in re.finditer(r'\n+|[.!?…]+["\')\]]*(?=\s)', text):
        if '\n' not in m.group():
            following = text[m.end():].lstrip(' \t')[:1]
            word = re.search(r'(\S*)$', text[start:m.start()])[1].lstrip('("\'[').replace('.', '').lower()
            dotted = '.' in re.search(r'(\S*)$', text[start:m.start()])[1]
            if following.islower() or m.group() == '.' and (word in _SHORT_FORMS or dotted and word.isalpha()):
                continue
        if text[start:m.end()].strip():
            out.append((start, m.end()))
        start = m.end()
    if text[start:].strip():
        out.append((start, len(text)))
    return out


@dataclass(frozen=True)
class _Mention:
    """A name or a period in the text. `keys`: the categories, measures or sides it can mean, or [first day, end)."""
    start: int
    end: int
    axis: tuple[str, str]
    keys: frozenset
    reference: bool = False         # "compared with X": X is what a change is measured from
    ranged: bool = False            # "from X to Y"


_MEASURE, _SIDE_AXIS, _PERIOD = ('measure', ''), ('side', ''), ('period', '')


def _iso_day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if re.fullmatch(r'\d{4}-\d{2}-\d{2}', text) else None
    except ValueError:
        return None


def _measures(fact: Fact) -> frozenset[str]:
    return frozenset(m.removesuffix(' (baseline)') for m in fact.measure.split(' / '))


def _categories(fact: Fact) -> dict[tuple[str, str], str]:
    return {('category', d): c for d, c in fact.subject if _iso_day(c) is None}


def _bucket(fact: Fact) -> date | None:
    return next((day for _, c in fact.subject if (day := _iso_day(c)) is not None), None)


def _month(year: int, month: int, months: int = 1) -> tuple[date, date]:
    y, m = divmod(year * 12 + month - 1 + months, 12)
    return date(year, month, 1), date(y, m + 1, 1)


# "FY2026 Q1", "Q1 of FY26", "fiscal year 2026"
_FY = r'(?:FY|fiscal\s+year)\s?(?P<year>\d{4}|\d{2})(?![\w%])(?![.,]\d)'
_FISCAL = re.compile(rf'(?<!\w)(?:Q(?P<before>[1-4])(?:\s+of|,)?\s+(?:the\s+)?{_FY}|{_FY.replace("year>", "year2>")}(?:[\s,-]+Q(?P<after>[1-4])(?!\w))?)',
                     re.IGNORECASE)


def _fiscal_period(m: re.Match, cal: CalendarConfig) -> tuple[date, date]:
    """The days of a fiscal year or quarter: the reverse of calc.bucket_label."""
    year, quarter, first = m['year'] or m['year2'], m['before'] or m['after'], cal.fiscal_year_start_month
    start = int(year) + (2000 if len(year) == 2 else 0) - (cal.fiscal_year_label == 'end_year' and first > 1)
    y, month = divmod(start * 12 + first - 1 + (3 * (int(quarter) - 1) if quarter else 0), 12)
    return _month(y, month + 1, 3 if quarter else 12)


def _next_day(day: date) -> date:
    return date.fromordinal(day.toordinal() + 1)


class _FactText:
    """The text with its names and periods found and hidden, and the rules that bind a number to them."""

    def __init__(self, text: str, facts: list[Fact], *, locale: LocaleConfig, names, questions: set[Decimal], subjects, top_n,
                 calendar: CalendarConfig | None = None):
        self.fiscal = calendar if calendar is not None and calendar.type == "fiscal_month" else None
        from phase_b.flow import name_guard         # it reads the word lists of this module
        self.guard, self.locale, self.facts, self.questions = name_guard, locale, facts, questions
        self.text, self.top_n = text, set(top_n)
        self.failures: list[CheckFailure] = []
        self.stated: set[int] = set()
        self.id_dims: set[str] = set()
        self.dimensions = {d for f in facts for d, _ in f.subject} | {d for d, _ in subjects}
        self.units = name_guard.unit_words(locale, (f.unit for f in facts if f.unit not in ('pct', 'pp')))
        found = self._names(names, subjects)
        hidden = name_guard.mask(text, ((s, e) for s, e, _ in found))
        self.mentions = [_Mention(s, e, axis, frozenset(keys), bool(_REFERENCE.search(text[:s])))
                         for s, e, axes in found for axis, keys in axes.items()]
        self.mentions += self._periods(hidden)
        self.mentions.sort(key=lambda m: m.start)
        self.work = name_guard.mask(hidden, ((m.start, m.end) for m in self.mentions if m.axis == _PERIOD))
        self.sentences = sentence_spans(self.work)
        symbols = {f.unit for f in facts if f.unit and f.unit != 'pct'}
        self.numbers = list(_numbers(self.work, locale, symbols, _PERCENT_WORDS))

    # ------------------------------------------------------------ names and periods
    def _names(self, names, subjects) -> list[tuple[int, int, dict]]:
        """(start, end, axis -> keys) of each shown name; a protected name without facts has no axis."""
        def key(name: str) -> str:
            return ''.join(c for c in name.casefold() if c.isalnum())

        axes: dict[str, dict[tuple[str, str], set[str]]] = {}
        shown: set[str] = set()

        def add(name: str, axis, value: str) -> None:
            shown.add(name)
            axes.setdefault(key(name), {}).setdefault(axis, set()).add(value)

        measures = {m for f in self.facts for m in _measures(f)}
        for m in measures:
            add(m, _MEASURE, m)
            add(re.sub(r'\s*\([^()]*\)$', '', m), _MEASURE, m)      # "Amount (Line x)" is also "Amount"
        sides = {f.side for f in self.facts if f.side}
        for side in sides if len(sides) > 1 else ():
            add(readable(side), _SIDE_AXIS, side)
        ids: dict[str, set[str]] = {}
        for d, c in {(d, c) for f in self.facts for d, c in f.subject} | set(subjects):
            if _iso_day(c) is not None:
                continue
            if c in names or not re.search(r'\d', c):
                add(c, ('category', d), c)
            elif d not in measures:             # a category that reads as a number: only right after its dimension
                ids.setdefault(d, set()).add(c)
        self.id_dims = set(ids)
        spans = [(s, e, {('category', d): {c}}) for d, cs in ids.items()
                 for s, e, c in self.guard.find_ids(self.text, d, cs, self.units)]
        rest = self.guard.mask(self.text, ((s, e) for s, e, _ in spans))
        free = {n for n in shown if not re.search(r'\d', n)}
        for s, e, n in self.guard.name_spans(rest, set(names), self.units, words=free):
            spans.append((s, e, axes.get(key(n), {})))
        return spans

    def _spans(self) -> list[tuple[date, date]]:
        return [f.period for f in self.facts if f.period is not None]

    def _periods(self, work: str) -> list[_Mention]:
        locale = self.locale.babel_locale
        days = [(a, date.fromordinal(b.toordinal() - 1)) for a, b in set(self._spans())]        # last day inclusive
        years = {str(y) for a, b in days for y in range(a.year, b.year + 1)}
        allowed = years | _years_of(self.questions)
        found: list[tuple[int, int, set[tuple[date, date]]]] = []

        def left() -> str:
            return self.guard.mask(work, (f[:2] for f in found))

        for m in _FISCAL.finditer(work) if self.fiscal else ():
            span = _fiscal_period(m, self.fiscal)
            if any(a < span[1] and span[0] <= b for a, b in days):         # a year of the facts, as for `years`
                found.append((m.start(), m.end(), {span}))
        for m in re.finditer(r'(?<!\w)\d{4}-\d{2}-\d{2}(?!\w)', work):
            day = _iso_day(m.group())
            if day is not None and str(day.year) in allowed:
                found.append((m.start(), m.end(), {(day, _next_day(day))}))
        found += [(s, e, {(a, _next_day(b))}) for s, e, a, b in _day_ranges(left(), locale, allowed)]
        for s, e, v in _locale_dates(left(), locale, allowed, days):
            year, month, day, quarter = v['year'], v['month'], v['day'], v['quarter']
            if v['hour24'] is not None or v['hour12'] is not None:
                continue                                            # no fact has a time of day: its digits are checked
            in_years = [int(year)] if year else [int(y) for y in years]
            if day is not None:
                spans = {(d, _next_day(d)) for y in in_years for d in [_day_of(y, month, day)]
                         if d and (year or any(a <= d <= b for a, b in days))}
            elif month is not None:
                spans = {_month(y, month) for y in in_years}
            elif quarter is not None:
                spans = {_month(y, 3 * quarter - 2, 3) for y in in_years}
            else:
                spans = {_month(y, 1, 12) for y in in_years}
            found.append((s, e, spans))
        if years:
            names = {n: k for n, k in _month_names(locale).items() if len(n) > 2}
            month = re.compile(r'(?<!\w)(?:' + _alternation(names) + r')(?!\w)')        # as written in the locale: "May"
            found += [(m.start(), m.end(), {_month(int(y), names[m.group()]) for y in years})
                      for m in month.finditer(left())]
        if allowed:
            year = '(' + _alternation(allowed) + r')(?![\w%])(?![.,]\d)'
            cue = (r'(?<!\w)(?:in|for|during|since|until|through|year|vs\.?|versus|compared\s+(?:with|to)|than\s+in|'
                   r'(?:quarter|half|month|months|week|start|end|rest|year)\s+of)\s+(?:the\s+year\s+)?')
            pair = r'(?<!\w)(?:from|between)\s+' + year + r'\s+(?:to|and|until|through)\s+' + year
            for m in re.finditer(pair, left(), re.IGNORECASE):
                found += [(m.start(i), m.end(i), {_month(int(m[i]), 1, 12)}) for i in (1, 2)]
            found += [(m.start(1), m.end(1), {_month(int(m[1]), 1, 12)}) for m in re.finditer(cue + year, left(), re.IGNORECASE)]
        found.sort(key=lambda f: f[0])
        return self._joined(work, found)

    @staticmethod
    def _joined(work: str, found) -> list[_Mention]:
        """ "January to March 2030" is one period; "since" and "until" have one open end."""
        out: list[_Mention] = []
        i = 0
        while i < len(found):
            s, e, spans = found[i]
            before, ranged = work[:s], False
            if i + 1 < len(found):
                s2, e2, ends = found[i + 1]
                between = bool(re.search(r'(?<!\w)between\s+$', before, re.IGNORECASE))
                if re.fullmatch(_RANGE_JOIN + (r'|\s+and\s+' if between else ''), work[e:s2], re.IGNORECASE):
                    pairs = {(max(a for a, _ in spans if a <= b0), b) for b0, b in ends if any(a <= b0 for a, _ in spans)}
                    if pairs:
                        e, spans, ranged, i = e2, pairs, True, i + 1
            if not ranged and re.search(r'(?<!\w)since\s+$', before, re.IGNORECASE):
                spans = {(a, date.max) for a, _ in spans}
            elif not ranged and re.search(r'(?<!\w)(?:until|through|up\s+to|as\s+of)\s+$', before, re.IGNORECASE):
                spans = {(date.min, b) for _, b in spans}
            out.append(_Mention(s, e, _PERIOD, frozenset(spans), not ranged and bool(_REFERENCE.search(before)), ranged))
            i += 1
        return out

    # ------------------------------------------------------------ one sentence
    def check(self) -> list[CheckFailure]:
        self.here, last = [], {}
        for index, (start, end) in enumerate(self.sentences):
            self.start, self.stop, self.index = start, end, index
            # "A led. It was strong. It had 5.": the next sentences still speak of A
            if any(m.axis[0] == 'category' for m in self.here):
                last = {m.axis: m for m in reversed(self.here) if m.axis[0] == 'category'}
            self.carried = last if _POINTS_BACK.match(self.work[start:end]) else {}
            self.here = [m for m in self.mentions if start <= m.start < end]
            cuts = sorted({start, end, *(m.start() + start for m in _CLAUSE.finditer(self.work[start:end]))})
            self.clauses = list(zip(cuts, cuts[1:]))
            self.own_numbers = [n for n in self.numbers if start <= n.match.start() < end]
            for n in self.own_numbers:
                reason = self._number(n)
                if reason:
                    self._fail(self.work[n.match.start():n.end] + n.word, reason)
                elif not (n.bare and n.value in self.questions):
                    self.stated.add(index)
            for word, good in self._claims():
                self.stated.add(index)
                if not good:                    # one is enough to refuse it
                    self._fail(word, 'comparison_not_in_facts')
                    break
        return self.failures

    def _fail(self, text: str, reason: str) -> None:
        self.failures.append(CheckFailure(text, reason, self.index))

    def _clause(self, pos: int) -> int:
        return next(i for i, (a, b) in enumerate(self.clauses) if a <= pos < b)

    def _words(self, first: int, last: int | None = None) -> str:
        """The text of the clauses first..last."""
        last = first if last is None else last
        first, last = max(first, 0), min(last, len(self.clauses) - 1)
        return self.work[self.clauses[first][0]:self.clauses[last][1]]

    def _before(self, pos: int, start: int | None = None) -> str:
        """The words just before `pos` in the sentence, or since `start`."""
        return self.work[max(self.start if start is None else start, pos - LIMITS.check_words_before_chars):pos]

    def _bind(self, axis, pos: int) -> tuple[_Mention | None, str]:
        """The mention a number or word belongs to, and how: in its "own" clause, "back" or "forward" in the sentence.

        In its clause: the name that "in", "of" or "for" joins after it; else the first of the names nearest before it;
        else the next one. Outside: the nearest clause before, then the next clause that is no comparison."""
        mentions = [m for m in self.here if m.axis == axis]
        if not mentions:
            return (self.carried[axis], 'back') if axis in self.carried else (None, '')
        paired = self._paired(mentions, pos)
        if paired is not None:
            return paired, 'own'
        ci = self._clause(pos)
        a, b = self.clauses[ci]
        own = [m for m in mentions if a <= m.start < b]
        after = [m for m in own if m.start > pos]
        if after and re.fullmatch(r'\S*\s+(?:[^\W\d_]+\s+){0,2}?(?:for|in|of|at|during|on)\s+(?:the\s+)?',
                                  self.work[pos:after[0].start], re.IGNORECASE):
            return after[0], 'own'
        before = [m for m in own if m.start < pos]
        if before:
            stops = [n.match.start() for n in self.own_numbers if a <= n.match.start() < pos]
            group = lambda m: sum(s < m.start for s in stops)
            return next(m for m in before if group(m) == group(before[-1])), 'own'
        if after:
            return after[0], 'own'
        for i in range(ci - 1, -1, -1):
            inside = [m for m in mentions if self.clauses[i][0] <= m.start < self.clauses[i][1]]
            if inside:
                return inside[0], 'back'
        for i in range(ci + 1, len(self.clauses)):
            inside = [m for m in mentions if self.clauses[i][0] <= m.start < self.clauses[i][1]]
            if inside and not _CONTRAST.match(self._words(i)):
                if axis == _PERIOD and any(self.clauses[i][0] <= n.match.start() < inside[0].start for n in self.own_numbers):
                    break                       # "from 25 to 5 in May": May is the period of the 5
                return inside[0], 'forward'
        return None, ''

    def _bound(self, pos: int) -> dict:
        """The category mentions that bind at `pos`, by dimension."""
        axes = {m.axis for m in self.here if m.axis[0] == 'category'} | set(self.carried)
        return {x: b for x in axes if (b := self._bind(x, pos))[0] is not None}

    def _paired(self, mentions: list[_Mention], pos: int) -> _Mention | None:
        """ "A, B and C had 6, 3 and 1": the names and the numbers after them, each in its place."""
        def runs(items, start, end) -> list[list]:
            out: list[list] = []
            for x in items:
                if out and re.fullmatch(r'\s*(?:,|and|,\s*and|&)\s*', self.work[end(out[-1][-1]):start(x)], re.IGNORECASE):
                    out[-1].append(x)
                else:
                    out.append([x])
            return [r for r in out if len(r) > 1]

        for numbers in runs(self.own_numbers, lambda n: n.match.start(), lambda n: n.end):
            place = next((i for i, n in enumerate(numbers) if n.match.start() == pos), None)
            if place is not None:
                lists = [r for r in runs(mentions, lambda m: m.start, lambda m: m.end) if r[-1].end <= numbers[0].match.start()]
                if lists and len(lists[-1]) == len(numbers):
                    return lists[-1][place]
        return None

    # ------------------------------------------------------------ does a fact belong to what the sentence names
    def _belongs(self, fact: Fact, pos: int, *, free=None, extreme: bool = False) -> bool:
        """`free`: an axis that is not compared. `extreme`: the sentence says "largest" or the like."""
        cats = _categories(fact)
        bound = {x: b for x, b in self._bound(pos).items() if x != free}
        before = self._before(pos)
        of_total = not fact.subject and bool(_OF_TOTAL.search(before) or re.search(r'(?<!\w)of\s+(?:the|a)\s+$', before)
                                             and re.match(r'\S+\s+(?:\w+\s+)?total(?!\w)', self.work[pos:]))
        if fact.subject and not extreme and self._of_everything(fact, pos, before):
            return False
        if fact.kind != 'row_count' and not of_total:
            named_here = any(x in cats and how == 'own' for x, (_, how) in bound.items())
            for x, (mention, how) in bound.items():
                if x in cats:
                    if cats[x] not in mention.keys:
                        return False
                elif cats:
                    if how == 'own' or not named_here:
                        return False
                elif not self._stands_alone(pos, how):
                    return False
        if fact.kind != 'row_count' and _MEASURE != free:
            mention, _ = self._bind(_MEASURE, pos)
            if mention is not None and not mention.keys & _measures(fact):
                return False
        if fact.side and _SIDE_AXIS != free:
            mention, _ = self._bind(_SIDE_AXIS, pos)
            if mention is not None and fact.side not in mention.keys:
                return False
        return of_total or free == _PERIOD or self._in_period(fact, pos, extreme)

    def _of_everything(self, fact: Fact, pos: int, before: str) -> bool:
        """ "The total was 60", or "Amount was 60" without a category when the total is known: not one category's amount."""
        period = self._bind(_PERIOD, pos)[1]
        category = {how for _, how in self._bound(pos).values()}
        if period in ('own', 'back') or 'own' in category:
            return False
        if _IS_TOTAL.search(before):
            return True
        last = max((m for m in self.here if m.start < pos), key=lambda m: m.start, default=None)
        return (not category and last is not None and last.axis == _MEASURE and not _SUPERLATIVE.search(before)
                and bool(re.fullmatch(r'\s*(?:was|were|is|are|reached|came\s+to|:)?\s*', self.work[last.end:pos], re.IGNORECASE))
                and any(not f.subject and f.value is not None and f.kind in ('total', 'value') and
                        _measures(f) & _measures(fact) for f in self.facts))

    def _stands_alone(self, pos: int, how: str) -> bool:
        """A fact of the whole result in a sentence that also names a category: "the total was 100, and A led"."""
        if how == 'own':
            return False
        words = self._words(self._clause(pos))
        if _TOTAL_CUE.search(words):
            return True
        a, b = self.clauses[self._clause(pos)]
        measured = any(m.axis == _MEASURE and a <= m.start < b for m in self.here)
        return how == 'forward' and measured and not re.match(r'\W*(?:with|at|on|by)(?!\w)', words, re.IGNORECASE)

    def _in_period(self, fact: Fact, pos: int, extreme: bool) -> bool:
        if fact.period is None:
            return True
        mention, how = self._bind(_PERIOD, pos)
        if fact.kind not in _CHANGES:
            return mention is None or self._covers(mention, fact, extreme)
        if mention is not None and how == 'own' and not mention.reference:
            return self._covers(mention, fact, extreme)
        named = [m for m in self.here if m.axis == _PERIOD and not m.reference]
        if not named:           # one step of a trend is not the move of the trend
            return extreme or _bucket(fact) is None or bool(_SUPERLATIVE.search(self.work[self.start:self.stop]))
        return any(self._covers(m, fact, extreme) for m in named)

    def _covers(self, mention: _Mention, fact: Fact, extreme: bool) -> bool:
        """A period of the whole result may be named by a wider one ("in 2030", up to today). A time bucket must be
        named itself: a quarter does not have the value of one of its months."""
        first, end = fact.period
        bucket = _bucket(fact)
        if bucket is not None and bucket > first:       # a category that is a date, not a time bucket
            first, end = bucket, _next_day(bucket)
        for a, b in mention.keys:
            if (a, b) == (first, end):
                return True
            inside = a <= first and end <= b
            if bucket is None:
                if inside and not (mention.ranged and fact.label == OVERALL):
                    return True
            elif (a, b) == (bucket, _next_day(bucket)):
                return True
            elif inside and (extreme or mention.ranged and b == end and fact.kind in _CHANGES and any(
                                 f.kind == 'value' and f.period == (a, first) for f in self.facts)      # from the bucket before
                             or a == bucket and (first != bucket or fact.label == 'partial period')):
                return True
        return False

    # ------------------------------------------------------------ one number (TXT-13, TXT-14)
    def _number(self, n: _Number) -> str | None:
        """The reason why the number is refused, or None."""
        start, end = n.match.start(), n.end
        before, after = self._before(start), self.work[end:self.stop]
        if n.word:
            return 'unknown_scale'
        ordinal = re.match(r'(?:st|nd|rd|th)(?!\w)', after)
        if re.search(r'\w$', before) or (after[:1].isalnum() or after[:1] == '_') and not ordinal or n.match['exponent']:
            return 'number_in_unknown_word'
        if n.value is None:
            return 'invalid_number_format'
        if any(re.search(r'(?<!\w)' + re.escape(d) + r'\s*[:=#]?\s*$', before, re.IGNORECASE) for d in self.id_dims):
            return 'unknown_identifier'
        if n.bare and end == n.match.end() and not ordinal:
            if n.value in self.questions and (is_count(before, after) or self._dimension_word(after) and not self._bound(start)
                                              or self._threshold(n, before)):
                return None
            if n.value in self.top_n and (_TOP_CUE.search(before) or self._dimension_word(after) and not self._bound(start)):
                return None
        # "rose 10 (20%)": the number in brackets is stated like the one before it
        earlier = next((o for o in self.own_numbers if re.fullmatch(r'\s*\(\s*', self.work[o.end:start])), None)
        lead_end = earlier.match.start() if earlier else start
        lead = _HEDGES.sub('', self._before(lead_end))
        own = _HEDGES.sub('', self._before(lead_end, self.clauses[self._clause(lead_end)][0]))
        number = n.value
        direction = 0 if _MADE_UP.search(lead) else _direction_before(lead, self.locale.babel_locale)
        if not direction and not n.match['sign']:
            direction = self._stated_move(lead_end, own, after)
        if n.match['sign']:
            if direction and (number < 0) != (direction < 0):
                return 'direction_sign_conflict'
        else:
            number *= direction or 1
        if n.required_unit in ('pp', 'bps'):        # facts.py: points are a difference of two fractions
            n = replace(n, factor=n.factor * Decimal('0.01' if n.required_unit == 'pp' else '0.0001'), required_unit='pp')
        bound = _BOUND.search(before)
        same = [f for f in self.facts if self._unit_ok(n, f) and self._value_ok(n, number, f, bound)]
        if not same:
            return 'number_not_in_facts'
        good = any(self._kind_ok(n, f, direction, lead, own, after, bool(ordinal)) and self._belongs(f, start)
                   and self._gap_ok(f, start) for f in same)
        return None if good else 'number_of_another_fact'

    def _threshold(self, n: _Number, before: str) -> bool:
        """A limit of the question, "above 100", that a value of what the sentence names really passes. The number alone is
        never enough: the question can be wrong ("did A have 75?")."""
        limit, start = _THRESHOLD.search(before), n.match.start()
        return limit is not None and any(
            f.value is not None and (f.value >= n.value if limit[1] else f.value <= n.value)
            for f in self.facts if f.kind == 'value' and self._unit_ok(n, f) and self._belongs(f, start))

    def _stated_move(self, pos: int, own: str, after: str) -> int:
        """+1 / -1 when the number is the size of a move: "the fall was in May, by 20", "a loss of 20", "a 20 drop"."""
        if _ONLY_DIFFERENCE[0].search(own):
            i = self._clause(pos)
            while i and not re.search(r'\w', re.sub(r'(?i)(?<!\w)by(?!\w)', '', self.work[self.clauses[i][0]:pos])):
                i -= 1                          # "by" alone: the move is in the clause before
            moves = _MOVE.findall(self.work[self.clauses[i][0]:pos])
        else:
            moves = [m[1]] if (m := _MOVE.match(after.lstrip())) and after[:1].isspace() else []
        return 0 if not moves else 1 if moves[-1].lower() in _UP else -1

    def _value_ok(self, n: _Number, number: Decimal, fact: Fact, bound) -> bool:
        if fact.value is None:
            return False
        if not bound:
            return n.rounds_from(fact.value, number)
        # "more than 50" is right for 52 and says too little for 90
        value = fact.value
        if number < 0:                              # "fell by more than 5": the size of the fall
            number, value = -number, -value
        limit, slack = number * n.factor, abs(number * n.factor) * Decimal(str(LIMITS.comparison_tolerance))
        return limit < value <= limit + slack if bound[1] else limit - slack <= value < limit

    def _unit_ok(self, n: _Number, fact: Fact) -> bool:
        if n.required_unit is not None:
            if fact.unit != n.required_unit:
                return False
        elif fact.unit in ('pct', 'pp'):
            return False
        money = rf'([A-Z]{{3}}|[A-Z]{{0,2}}[{self.guard.CURRENCY}])'
        near = [re.search(r'(?<!\w)' + money + r'\s?[-+]?$', self._before(n.match.start('number'))),
                re.match(r'\s?' + money + r'(?!\w)', self.work[n.end:self.stop])]
        codes = Locale('en').currencies
        printed = {m[1] for m in near if m and (len(m[1]) != 3 or not m[1].isalpha() or m[1] in codes)}
        if not printed:
            return True
        known = {fact.unit, get_currency_symbol(fact.unit, self.locale.babel_locale)} if fact.unit in codes else \
            {fact.unit, self.locale.currency_symbol}
        return printed <= known

    def _dimension_word(self, after: str) -> bool:
        """ "3 wards": the word after the number is the name of a dimension."""
        word = re.match(r'\s+([^\W\d_]{3,})', after)
        if not word:
            return False
        said = word[1].casefold()
        return any(len(commonprefix([said, w])) >= max(3, len(w) - 1) and len(said) <= len(w) + 3
                   for d in self.dimensions for w in re.findall(r'[^\W\d_]{3,}', d.casefold()))

    def _kind_ok(self, n: _Number, fact: Fact, direction: int, before: str, own: str, after: str,
                 ordinal: bool) -> bool:
        """The words around the number say what kind of number it is: a rank is not an amount. `own`: the words before
        it in its clause."""
        if fact.kind == 'rank':
            return n.required_unit is None and (ordinal or bool(_RANK_CUE.search(before)))
        if ordinal:
            return False
        ci = self._clause(n.match.start())
        counted = self._dimension_word(after)
        if fact.kind == 'row_count':
            noun = bool(re.match(r'\s+[^\W\d_]{2,}', after))
            return n.bare and not direction and noun and (counted or not self._bound(n.match.start()))
        if counted:
            return False
        if direction and (fact.kind not in _CHANGES or fact.label == _ABSOLUTE):
            return False
        if fact.kind in _CHANGES or fact.kind == 'gap_to_next':
            return bool(direction or _DIFFERENCE_BEFORE.search(before) or _DIFFERENCE_AFTER.match(after))
        if _ONLY_DIFFERENCE[0].search(own) or _ONLY_DIFFERENCE[1].match(after):
            return False
        if fact.label == 'ratio':
            return bool(_RATIO_CUE.search(self._words(ci)))
        if fact.label == 'sum':
            return bool(_TOTAL_CUE.search(self._words(ci)))
        if any(f.label == 'baseline' for f in self.facts):
            here = self.work[self.clauses[max(ci - 1, 0)][0]:n.match.start()]
            mention, how = self._bind(_PERIOD, n.match.start())
            if fact.label == 'baseline':
                # "in February" can be the month of both periods: only a period with one meaning names the baseline
                named = mention is not None and how == 'own' and len(mention.keys) == 1
                return bool(_BASELINE_CUE.search(here) or _EARLIER.search(self._words(ci)) or named)
            return not (_EARLIER.search(self._words(ci)) or _EARLIER.search(here))
        return True

    def _gap_ok(self, fact: Fact, pos: int) -> bool:
        """ "A led C by 30": the gap to the next one is not the gap to C. The two values must differ by it."""
        if fact.kind != 'gap_to_next':
            return True
        cats = _categories(fact)
        for x in cats:
            others = {k for m in self.here if m.axis == x for k in m.keys} - {cats[x]}
            if others and not any(self._pair(fact, x, other, lambda a, b: a - b == fact.value) for other in others):
                return False
        return True

    def _pair(self, fact: Fact, axis, other: str, holds) -> bool:
        """`holds(value of the fact's subject, value of `other`)` for the same measure, side, period and run."""
        cats = _categories(fact)

        def values(category: str):
            return [f.value for f in self.facts if f.kind == 'value' and _categories(f) == {**cats, axis: category} and
                    (f.measure, f.side, f.period, f.run_id) == (fact.measure, fact.side, fact.period, fact.run_id)]
        return any(holds(a, b) for a in values(cats[axis]) for b in values(other))

    # ------------------------------------------------------------ comparison words (TXT-15)
    def _claims(self) -> Iterable[tuple[str, bool]]:
        words = self.work[self.start:self.stop]
        extremes = []
        for m in _SUPERLATIVE.finditer(words):
            extremes.append(m.end())
            yield m.group(), self._superlative(m, words)
        moves = [m for m in _MOVE.finditer(words) if not _NO_MOVE.search(words[:m.start()])
                 and not (m[1].lower() == 'up' and re.match(r'\s+to(?!\w)', words[m.end():]))]
        for i, m in enumerate(moves):
            if any(e <= m.start() and not re.search(r'[.;,]', words[e:m.start()]) for e in extremes):
                continue                        # "the largest fall": checked as such
            region = (self.start + (moves[i - 1].end() if i else 0),
                      self.start + moves[i + 1].start() if i + 1 < len(moves) else self.stop)
            up = (m[1].lower() in _UP) != bool(_NEGATED.search(words[:m.start()]))
            yield m.group(), self._moved(self.start + m.start(), region, up)
        for m in _HALF.finditer(words):
            yield m.group(), self._factor(m, words)
        for mention in self.here:
            before = self._before(mention.start)
            m = _MORE_THAN.search(before)
            if m and mention.axis[0] == 'category':
                pos = max(self.start, mention.start - len(before) + m.start() - 1)       # "ahead" itself starts a clause
                yield m.group(), self._compared(mention, pos, bool(m[1] or m[2]))

    def _moved(self, pos: int, region: tuple[int, int], up: bool) -> bool:
        """The move word at `pos` against the facts. `region`: the words up to the move words beside it. With a named start
        ("from 25 in May") the two values decide; else a change fact, or the bucket before the named one."""
        def side(items, at):
            """(start, end) of the move among the numbers or periods: first after the word, then before it."""
            near = [x for x in items if pos < at(x) < region[1]]
            near += [x for x in reversed(items) if region[0] <= at(x) < pos]
            begins = [x for x in near if not getattr(x, 'ranged', False) and _FROM.search(_HEDGES.sub('', self._before(at(x))))]
            others = [x for x in near if x not in begins]
            # "rose from 10 to 25 and fell": a start before the word belongs to the move before it
            return [x for x in begins if at(x) > pos or region[0] == self.start], others

        numbers, _ = side(self.own_numbers, lambda n: n.match.start())
        ends = [n for n in self.own_numbers if (region[0] if region[0] == self.start else pos) <= n.match.start() < region[1]
                and _TO.search(_HEDGES.sub('', self._before(n.match.start())))]
        begins, periods = side([m for m in self.here if m.axis == _PERIOD], lambda m: m.start)
        own = [m for m in periods if self._clause(m.start) == self._clause(pos)]
        target = next(iter(own or periods), None)
        begin = next(iter(begins), None)
        # "from 25 in May": the period in the clause of the starting number is the start
        if begin is None and numbers and target is not None:
            starts = [m for m in periods if self._clause(m.start) == self._clause(numbers[0].match.start())]
            if starts:
                begin, target = starts[0], next((m for m in periods if m not in starts), None)

        def states(ns, f: Fact) -> bool:
            return not ns or self._unit_ok(ns[0], f) and ns[0].rounds_from(f.value, ns[0].value)

        def starts_at(m: _Mention, f: Fact) -> bool:
            return self._covers(m, f, False) or m.ranged and any(f.period[0] == a for a, _ in m.keys)

        def ends_at(m: _Mention, f: Fact) -> bool:
            return self._covers(m, f, False) or m.ranged and any(f.period[1] == b for _, b in m.keys)

        values = [f for f in self.facts if f.kind == 'value' and f.period and f.label in (None, 'baseline')
                  and self._belongs(f, pos, free=_PERIOD, extreme=True)]
        if _STEADY.search(self.work[region[0]:region[1]]):
            return self._steady(values, target, up)
        ranged = target is not None and target.ranged
        known = begin is not None or bool(numbers) or ranged
        last = max((f.period[1] for f in values if f.label is None), default=None)
        pairs = []
        for a in values:
            for b in values:
                if (_measures(a), a.side, _categories(a)) != (_measures(b), b.side, _categories(b)) or b.label or \
                        not (a.label or a.period[1] <= b.period[0]) or not (states(numbers, a) and states(ends, b)):
                    continue
                if begin is not None and not starts_at(begin, a) or ranged and not starts_at(target, a):
                    continue
                if target is not None and not ends_at(target, b) or \
                        target is None and not ends and known and b.period[1] != last:
                    continue
                if known or not a.label and a.period[1] == b.period[0] and (target is not None or ends):
                    pairs.append((b.value > a.value) is up and b.value != a.value)
        if pairs and (known or ends):
            return any(pairs)
        trend = any(_bucket(f) for f in values)
        return any(pairs) or any(
            (f.value > 0) is up and f.value != 0 for f in self.facts if f.kind in _CHANGES and f.label != _ABSOLUTE
            and not (trend and known and _bucket(f) is not None)
            and (self._covers(target, f, False) if target is not None and f.period else _bucket(f) is None)
            and self._belongs(f, pos, free=_PERIOD, extreme=True))

    def _steady(self, values: list[Fact], target: _Mention | None, up: bool) -> bool:
        """Every step goes the same way, and no step is unknown."""
        whole = [f.period for f in self.facts if f.label == OVERALL] if target is None else \
            [(max(a, min(f.period[0] for f in values)), min(b, max(f.period[1] for f in values)))
             for a, b in target.keys] if values else []
        steps = sorted((f for f in values if _bucket(f) and any(a <= f.period[0] and f.period[1] <= b for a, b in whole)),
                       key=lambda f: f.period)
        return len(steps) > 1 and (steps[0].period[0], steps[-1].period[1]) in whole and all(
            a.period[1] == b.period[0] and a.value != b.value and (b.value > a.value) is up for a, b in zip(steps, steps[1:]))

    def _superlative(self, m, words: str) -> bool:
        pos = self.start + m.start()
        moved = _MOVE.search(self._words(self._clause(pos)), pos - self.clauses[self._clause(pos)][0])
        if m[1]:
            wanted = [f for f in self.facts if f.kind == 'rank' and m[2] and f.value == _ORDINALS[m[1].lower()]]
        elif moved:
            kind = 'biggest_rise' if moved[1].lower() in _UP else 'biggest_fall'
            wanted = [f for f in self.facts if f.kind == kind]
        else:
            wanted = [f for f in self.facts if f.kind == ('largest' if m[2] else 'smallest') or
                      m[2] and f.kind == 'rank' and f.value == 1]
        wanted = [f for f in wanted if self._belongs(f, pos, extreme=True)]
        if any(self._bind(x, pos)[0] for x in {x.axis for x in self.here} if x[0] in ('category', 'period')):
            return bool(wanted)
        # nobody is named: then the number of the sentence must be the largest one
        stated = [n for n in self.own_numbers if n.value is not None and not n.bare or
                  n.value is not None and n.value not in self.questions]
        stated = [n for n in stated if not self._dimension_word(self.work[n.end:self.stop])]
        size = abs if moved else Decimal            # "the largest fall was 20"
        return not stated or any(self._unit_ok(n, f) and n.rounds_from(size(f.value), size(n.value)) for n in stated for f in wanted)

    def _factor(self, m, words: str) -> bool:
        """ "half" and "twice": of the total (a share), of a second named category, or of the baseline."""
        pos = self.start + m.start()
        target = Decimal('0.5') if m[1] else Decimal(2)
        slack = target * Decimal(str(LIMITS.comparison_tolerance))
        bound = _BOUND.search(words[:m.start()])

        def near(ratio: Decimal) -> bool:
            if bound:
                return ratio > target if bound[1] else ratio < target
            return abs(ratio - target) <= slack

        for x in {m.axis for m in self.here if m.axis[0] == 'category'}:
            named = [m for m in self.here if m.axis == x]
            before, after = [m for m in named if m.start < pos], [m for m in named if m.start > pos]
            if len({m.keys for m in named}) > 1:        # "A had twice as much as C", "A and C: twice", "twice C's, A had"
                mine, other = (before[-1], after[0]) if before and after else \
                    (before[0], before[1]) if before else (after[1], after[0])
                return any(self._pair(f, x, o, lambda a, b: b != 0 and near(a / b)) for o in other.keys for f in self.facts
                           if f.kind == 'value' and _categories(f).get(x) in mine.keys and self._belongs(f, pos, free=x))
        mine = [f for f in self.facts if self._belongs(f, pos)]
        shares = [f.value for f in mine if f.kind == 'share']
        if m[1] and m[1].lower() == 'half' and shares:
            return any(near(v) for v in shares)
        return any(near(1 + f.value) for f in mine if f.kind == 'pct_change') or \
            any(near(f.value) for f in mine if f.label == 'ratio')

    def _compared(self, other: _Mention, pos: int, more: bool) -> bool:
        """ "A had more than C"."""
        mine = [f for f in self.facts if f.kind == 'value' and other.axis in _categories(f) and
                _categories(f)[other.axis] not in other.keys and self._belongs(f, pos)]
        return any(self._pair(f, other.axis, o, lambda a, b: a > b if more else a < b) for f in mine for o in other.keys)


def _day_of(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


@lru_cache(maxsize=None)
def _month_names(babel_locale: str) -> dict[str, int]:
    """Month name as the locale writes it -> month number."""
    months = Locale.parse(babel_locale).months['format']
    return {name.rstrip('.'): k for width in ('wide', 'abbreviated') for k, name in months[width].items()}


def raw_names_in(text: str, raw_names: Iterable[str]) -> list[str]:
    """TXT-16: the internal names in the text."""
    raw = {n.casefold() for n in raw_names}
    return [m.group() for m in re.finditer(r'\w+(?:\.\w+)*', text)
            if raw & {m.group().casefold(), *m.group().casefold().split('.')}]


_BROKEN_OFF = re.compile(r'\.{3}|…')             # the writer stopped in a sentence or corrects itself


def check_text(text: str, facts: list[Fact], *, locale: LocaleConfig, names: frozenset[str],
               calendar: CalendarConfig | None = None,
               question_numbers: Iterable[object] = (), raw_names: Iterable[str] = (),
               subjects: Iterable[tuple[str, str]] = (), top_n: Iterable[int] = ()) -> CheckResult:
    """TXT-10 to TXT-16: every number, and every comparison word, must be stated by a fact.

    A number of the question is right as a count or a limit, never as a value.
    A number must have the value, unit and kind of a fact, and that fact must belong to the category, period, side and
    measure that the sentence names for the number. When the sentence names none, the number alone decides.
    `names`: name_guard.protected_names. `raw_names`: internal names that no text may show. `subjects`: all
    (dimension name, category) of the result, also those the limit left without a fact. `calendar`: of the client, to read "FY2026 Q1".
    `top_n`: the N of a Top N in the query plan, right only as a count ("the top 5")."""
    if len(text) > LIMITS.max_checked_text_chars:
        return CheckResult(False, [CheckFailure('', 'text_too_long')], [(0, len(text))])
    for sign in (get_minus_sign_symbol(locale.babel_locale)[-1], '−'):
        text = text.replace(sign, '-')              # one character for one: positions stay correct
    subjects = set(subjects)
    reader = _FactText(text, facts, locale=locale, names=names, subjects=subjects, top_n=top_n,
                       questions=_question_values(question_numbers, locale.babel_locale), calendar=calendar)
    failures = reader.check()
    raw = {n.casefold() for n in raw_names} - {c.casefold() for _, c in subjects}
    for index, (start, end) in enumerate(reader.sentences):
        failures += [CheckFailure(name, 'raw_name', index) for name in raw_names_in(reader.work[start:end], raw)]
    known = {c for _, c in subjects} | {c for f in facts for _, c in f.subject} | names     # a category may have dots in its name
    failures += [CheckFailure(m[0], 'unfinished_sentence', index) for index, (start, end) in enumerate(reader.sentences)
                 if (m := _BROKEN_OFF.search(text[start:end])) and not any(m[0] in c for c in known)]
    failures.sort(key=lambda f: f.sentence)
    return CheckResult(not failures, failures, reader.sentences, frozenset(reader.stated))
