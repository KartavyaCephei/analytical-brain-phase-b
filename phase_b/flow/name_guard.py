"""Names with digits in a written text (v1.1 TXT-10 to TXT-12): "Ward 7B" is a name, "7 B" is an amount.

Pure code. A name is protected only when it joins letters and digits and cannot be read as an amount. Never protected:
- a plain number, a number with a unit, scale or currency ("2.5 K", "500m", "10%"), a number with a word after it
  ("30 days"), and an amount phrase ("Over 65", "Top 5", "May 5"). check_text accepts these only after the name of
  their dimension ("Zone 100");
- any name that is only a part of a longer word or number, or that has a unit or scale after its last digit."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from babel import Locale

from phase_b.config import ENGLISH_STOP_WORDS
from phase_b.flow.b13_check import _DIRECTION_WORDS, _GENERIC_SCALE_WORDS, _locale_scale_words
from phase_b.flow.naming import _looks_like_code, _raw_name, display_name
from phase_b.index import policy
from phase_b.index.cards import _synonyms

FILL = "\ufffc"             # not a space, a word character or a digit: no word or unit joins over a hidden name
CURRENCY = "$¢-¥\u058f\u060b\u09f2\u09f3\u0e3f\u20a0-\u20cf"        # for a character class
_CODES = frozenset(Locale("en").currencies)
_UNITS = _GENERIC_SCALE_WORDS | {"pp", "bps", "percent", "percentage"}
_MONTHS = frozenset(n.casefold() for w in ("wide", "abbreviated") for n in Locale("en").months["format"][w].values())
_DIRECTIONS = _DIRECTION_WORDS["en"]["up"] | _DIRECTION_WORDS["en"]["down"]
# words that make "word + number" an amount or a date in a normal sentence
_AMOUNT_WORDS = ENGLISH_STOP_WORDS | _DIRECTIONS | _MONTHS | frozenset(
    "over under above below more less fewer than least most about around nearly almost top bottom total last next "
    "first was were had has with only just per all between".split())
_PART = re.compile(r"\d+|[^\W\d_]+|\s+|.", re.DOTALL)
_MARK = "\u0300-\u036f"     # a letter may be followed by a combining accent
_MULTIPLE = re.compile(r"\s+(?:more|higher|larger|greater|bigger|less|lower|smaller|as|the|growth|increase|rise)(?!\w)",
                       re.IGNORECASE)


def _words(name: str) -> list[str]:
    return [p.casefold() for p in _PART.findall(name) if p[0].isalpha()]


def is_protectable(name: str, units: Iterable[str] = ()) -> bool:
    """TXT-11. `units`: more unit and scale words (tenant scales, units of the measures)."""
    words = _words(name)
    if not words or not re.search(r"\d", name):
        return False
    core = name.strip()
    if re.match(rf"[-+{CURRENCY}]?\s*\d[\d.,]*(?:\s|$)", core):
        return False                                            # "30 days", "2.5 K"
    amounts = _UNITS | {u.casefold() for u in units}
    if len(words) == 1 and re.fullmatch(r"\W*\d[\d.,]*[^\W\d_]+\W*", core) and \
            (words[0] in amounts or words[0].upper() in _CODES):
        return False                                            # "500m", "5EUR"
    if re.search(r"[^\W\d_]\s+\W?\d", core) and all(w in _AMOUNT_WORDS or w.upper() in _CODES for w in words):
        return False                                            # "Over 65", "EUR 5"
    return True


def _pattern(name: str, amounts: str) -> str:
    """The name as a whole. TXT-12: any case, and one space, one hyphen or nothing between letters and digits. Not when
    the changed form could be an amount: "A5" is not "a 5", and "3X" is not "3x"."""
    parts = _PART.findall(name)
    words = _words(name)
    digit_first = parts[0].isdigit()
    loose = not digit_first and not any(w in _AMOUNT_WORDS for w in words)
    out, i = [], 0
    while i < len(parts):
        part, after = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
        out.append(r"\s+" if part.isspace() else re.escape(part))
        skip = 1 if after in (" ", "-") else 0
        nxt = parts[i + 1 + skip] if i + 1 + skip < len(parts) else ""
        if loose and nxt and ((part.isdigit() and nxt.isalpha()) or (part.isalpha() and nxt.isdigit())):
            out.append("[ -]?")
            i += skip
        i += 1
    body = "".join(out)
    exact = digit_first or (not re.search(r"\d", name) and (len(name) <= 2 or name.casefold() in ENGLISH_STOP_WORDS))
    before = r"(?<!\w)" + (rf"(?<!\d[.,])(?<![-+−{CURRENCY}])(?<![{CURRENCY}]\s)" if digit_first else "")
    after = rf"(?![\w{_MARK}])"
    if parts[-1].isdigit():
        after += rf"(?![.,:/-]\d)(?!\s*(?:[%‰{CURRENCY}]|(?i:{amounts})(?!\w)))"
    return before + (body if exact else f"(?i:{body})") + after


def find_names(text: str, names: Iterable[str], units: Iterable[str] = ()) -> list[tuple[int, int, str]]:
    """(start, end, name) of each name written as a whole; the longest name wins."""
    folded = unicodedata.normalize("NFC", text).casefold()
    # only names whose every word is in the text: a result may have very many categories
    near = [n for n in set(names) if n.strip() and
            all(p.casefold() in folded for p in _PART.findall(unicodedata.normalize("NFC", n)) if p.isalnum())]
    if not near:
        return []
    amounts = "|".join(re.escape(u) for u in sorted(_UNITS | {u.casefold() for u in units if u}, key=len, reverse=True))
    forms = {unicodedata.normalize(form, n.strip()): n for n in sorted(near) for form in ("NFD", "NFC")}
    ordered = sorted(forms, key=lambda f: (-len(f), f))
    found = re.compile("|".join(f"({_pattern(f, amounts)})" for f in ordered))
    return [(m.start(), m.end(), forms[ordered[m.lastindex - 1]]) for m in found.finditer(text)]


def mask(text: str, spans: Iterable[tuple[int, int]]) -> str:
    out = list(text)
    for start, end in spans:
        out[start:end] = FILL * (end - start)
    return "".join(out)


def _is_multiple(text: str, start: int, end: int) -> bool:
    """"grew 3X", "3X more": here "3X" is a factor, also when it is the name of a category."""
    before = re.search(r"([^\W\d_]+)\s+$", text[:start])
    return text[start].isdigit() and (bool(before and before[1].casefold() in _DIRECTIONS | {"by"})
                                      or bool(_MULTIPLE.match(text, end)))


def name_spans(text: str, names: Iterable[str], units: Iterable[str] = (),
               words: Iterable[str] = ()) -> list[tuple[int, int, str]]:
    """The protected names in the text, and the names without digits (`words`)."""
    units = tuple(units)
    return [(s, e, n) for s, e, n in find_names(text, {*words, *(n for n in names if is_protectable(n, units))}, units)
            if not _is_multiple(text, s, e)]


def find_ids(text: str, dimension: str, ids: Iterable[str], units: Iterable[str] = ()) -> list[tuple[int, int, str]]:
    """Categories that read as a number ("00123", "2024", "18-25"): only exact and right after their dimension's name."""
    near = sorted((i for i in ids if i in text), key=len, reverse=True)
    if not near:
        return []
    amounts = "|".join(re.escape(u) for u in sorted(_UNITS | set(units), key=len, reverse=True))
    found = re.compile(rf"(?<!\w)(?i:{re.escape(dimension)})\s*[:=#]?\s*({'|'.join(map(re.escape, near))})"
                       rf"(?!\w)(?![.,:/-]\d)(?!\s*(?:[%‰{CURRENCY}]|(?i:{amounts})(?!\w)))")
    return [(m.start(), m.end(), m[1]) for m in found.finditer(text)]


def protect(text: str, names: frozenset[str], units: Iterable[str] = ()) -> str:
    """The text with each protected name hidden. The length stays the same, so positions stay correct."""
    return mask(text, ((s, e) for s, e, _ in name_spans(text, names, units)))


def unit_words(locale, units: Iterable[str | None]) -> frozenset[str]:
    """Words that make the number before them an amount for this tenant."""
    return frozenset(_locale_scale_words(locale.babel_locale) | {s for _, s in locale.compact_scales} |
                     {u for u in units if u})


def protected_names(info, shaped, question: str, user) -> frozenset[str]:
    """TXT-10: names with digits from this result (categories, column names, filter values) and from the members and
    views the user may see (labels, approved synonyms). A spelling of the question counts only for such a name."""
    allowed = policy.allowed_members(info, user)
    found = {display_name(info, m) for m in allowed}
    found |= {s for m in allowed for s in [*_synonyms(info.field(m) or {}), *info.glossary_names(m)]}
    columns = [c for sr in shaped for c in sr.columns]
    found |= {c.name for c in columns}
    for sr in shaped:
        keys = [c.key for c in sr.columns if c.kind == "dimension"]
        found |= {str(row[k]) for row in sr.rows for k in keys if row.get(k) is not None}
        ir = sr.run.ir
        if ir is not None:
            compare = [*ir.compare.filter_left, *ir.compare.filter_right] if ir.compare else []
            found |= {str(v) for f in [*ir.filters, *compare] if f.member in allowed for v in f.values}
    units = unit_words(info.tenant.locale, (c.unit for c in columns))
    measures = {w for c in columns if c.kind == "measure" for w in _words(c.name)}

    def safe(name: str) -> bool:        # "Amount 100" as a category: the same words state an amount
        apart = re.search(r"[^\W\d_]\s+\d", name)
        return is_protectable(name, units) and not (apart and set(_words(name)) <= measures | _AMOUNT_WORDS)

    names = {n for n in found if safe(n)}
    for name in list(names):
        loose = r"[\W_]*".join(re.escape(p) for p in _PART.findall(name) if p.isalnum())
        names |= {m[0] for m in re.finditer(rf"(?<!\w){loose}(?!\w)", question, re.IGNORECASE) if safe(m[0])}
    return frozenset(names)


def raw_names(info) -> frozenset[str]:
    """TXT-16: internal names that no text may show, also those of hidden members. A raw name that is a normal word
    ("area"), or that is itself the shown name of a member without a label, is no finding."""
    members = [m for m in (*info.kinds, *info._m.fields) if m]
    names = {_raw_name(m) for m in members} | set(info.datasets) | set(info.views)
    shown = {display_name(info, m).casefold() for m in (*members, *(policy.view_member_id(v) for v in info.views))}
    return frozenset(members) | {n for n in names if _looks_like_code(n) and n.casefold() not in shown}
