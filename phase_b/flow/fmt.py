"""Number and date display with Babel and the tenant's LocaleConfig (spec 9.3 / 10: formats come only from Babel
+ LocaleConfig). The scales (K / M / lakh / crore ...) are the model's `compact_scales`, never hard-coded."""
from __future__ import annotations

import re
from datetime import date

from babel import Locale
from babel.dates import format_date
from babel.numbers import format_decimal

from phase_b.contracts.s1_ext import LocaleConfig

_ISO = re.compile(r"(?<![\d-])(\d{4}-\d{2}-\d{2})(?![\d-])")
_FALLBACK = "en_US"


def _locale(cfg: LocaleConfig) -> Locale:
    try:
        return Locale.parse(cfg.babel_locale)
    except Exception:        # noqa: BLE001 - an unknown locale name must not break an answer
        return Locale.parse(_FALLBACK)


def number(v: float | int, cfg: LocaleConfig) -> str:
    return format_decimal(v, locale=_locale(cfg))


def compact(v: float | int, cfg: LocaleConfig) -> str:
    """The largest model scale that is <= |v|: 150000 with (1e5, "L") -> "1.5 L". Below the smallest scale: plain."""
    loc = _locale(cfg)
    fits = [(s, suffix) for s, suffix in sorted(cfg.compact_scales) if abs(v) >= s]
    if not fits:
        return format_decimal(v, locale=loc)
    scale, suffix = fits[-1]
    return f"{format_decimal(v / scale, format='#,##0.##', locale=loc)} {suffix}"


def local_date(d: date, cfg: LocaleConfig) -> str:
    return format_date(d, format="medium", locale=_locale(cfg))


def localize_dates(text: str, cfg: LocaleConfig) -> str:
    """Replace every valid ISO date in the text by the local date; anything else stays as it is."""
    def one(m: re.Match) -> str:
        try:
            return local_date(date.fromisoformat(m.group(1)), cfg)
        except ValueError:
            return m.group(1)
    return _ISO.sub(one, text)
