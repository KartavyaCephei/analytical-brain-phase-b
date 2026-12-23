"""Value meanings (onboarding item `dirty_value_map`, spec block D.2): business word -> stored values.

The one place that turns a stored value into its business word: `to_word` in Python, `business_sql` in SQL. The Cube
model, the value index, the value list and the load report all ask here. Rights, joins, keys, formulas and the currency
guard never do: they use stored values (VAL-9 to VAL-11). It imports no module of the flow, the index or the engine.

No text of a model stands in the SQL as it is: `_literal` writes only the letters a to z, digits, space and underscore,
and every other character as its number (VAL-5)."""
from __future__ import annotations

import re
import unicodedata

Meanings = dict[str, list[str]]

ORDER_CODE = "value_meaning_order"
CHARACTER_CODE = "value_meaning_character"
ORDER_OPS = frozenset({"gt", "gte", "lt", "lte", "between"})
_WORD_OPS = frozenset({"eq", "neq", "in", "not_in"})
_LAST_CHARACTER = 0xFFFF            # NCHAR(n) of T-SQL knows no higher number in every collation
_PIECES = re.compile(r"([A-Za-z0-9_ ]+)|([^A-Za-z0-9_ ])")       # plain text, or one other character
_A_TO_Z = str.maketrans({chr(c): chr(c + 32) for c in range(ord("A"), ord("Z") + 1)})


class MeaningRefusal(Exception):
    """`code` is a refusal code; the text names no value."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- in Python
def of(info, member: str) -> Meanings:
    """The meanings of a dimension of a policy.ModelInfo; empty: it has none."""
    ext = info.dim_ext.get(member) if info.kinds.get(member) == "dimension" else None
    return ext.dirty_value_map if ext is not None else {}


def match_form(text: str) -> str:
    return text.strip(" ").lower()


def to_word(meanings: Meanings, value: str) -> str:
    form = match_form(value)
    return next((word for word, stored in meanings.items() if any(match_form(t) == form for t in (word, *stored))), value)


def filter_in_words(meanings: Meanings, f):
    """A filter (contracts.ir.Filter) on a column with these meanings, with business words for its values. The column is
    a text, so a number is compared as text. "More than" and the like have no meaning for words (VAL-16)."""
    if not meanings:
        return f
    if f.op in ORDER_OPS:
        raise MeaningRefusal(ORDER_CODE)
    if f.op not in _WORD_OPS:
        return f
    return f.model_copy(update={"values": [v if v is None else to_word(meanings, str(v)) for v in f.values]})


# ---------------------------------------------------------------- in SQL
def _literal(text: str, dialect: str) -> str:
    if any(ord(c) > _LAST_CHARACTER for c in text):
        raise MeaningRefusal(CHARACTER_CODE)
    quote, char, plus = ("N'", "NCHAR", " + ") if dialect == "tsql" else ("'", "CHR", " || ")
    pieces = [f"{quote}{plain}'" if plain else f"{char}({ord(other)})" for plain, other in _PIECES.findall(text)]
    return plus.join(pieces) or f"{quote}'"


def _forms(text: str) -> list[str]:
    """What LOWER may give for a stored spelling of `text`: some databases change only A to Z (VAL-6)."""
    text = text.strip(" ")
    upper = "".join(c.upper() if c.upper().lower() == c else c for c in text)      # not "ß": its capital form is "SS"
    return list(dict.fromkeys([match_form(text), text.translate(_A_TO_Z), upper.translate(_A_TO_Z)]))


def business_sql(raw_sql: str, meanings: Meanings, dialect: str) -> str:
    """The expression that gives the business word for the raw expression; the raw expression when there are no meanings.
    Literals, no parameters: the same text must stand in SELECT and in GROUP BY (VAL-4)."""
    if dialect not in ("postgres", "tsql"):
        raise ValueError("unsupported dialect")
    if not meanings:
        return raw_sql
    text = f"CAST({raw_sql} AS {'NVARCHAR(4000)' if dialect == 'tsql' else 'TEXT'})"
    form = f"LOWER(LTRIM(RTRIM({text})))" if dialect == "tsql" else f"LOWER(TRIM({text}))"
    whens = []
    for word, stored in meanings.items():
        forms = dict.fromkeys(x for t in (word, *stored) for x in _forms(t))
        whens.append(f"WHEN {form} IN ({', '.join(_literal(x, dialect) for x in forms)}) THEN {_literal(word, dialect)}")
    return f"CASE {' '.join(whens)} ELSE {text} END"


# ---------------------------------------------------------------- at load
def _loose(text: str) -> str:
    """The text as the most tolerant database compares it: without accents, case and characters that are not shown.
    Spaces inside stay."""
    return "".join(c for c in unicodedata.normalize("NFKD", match_form(text))
                   if not unicodedata.combining(c) and unicodedata.category(c) != "Cf").casefold()


def problem(meanings: Meanings) -> str | None:
    """The refusal code of meanings that the SQL cannot hold safely, or None (VAL-17 to VAL-19)."""
    texts = [t for word, stored in meanings.items() for t in (word, *stored)]
    if any(not stored for stored in meanings.values()) or any(not _loose(t).strip() for t in texts):
        return "value_meaning_empty"
    if any(ord(c) > _LAST_CHARACTER or unicodedata.category(c) in ("Cc", "Cs") for t in texts for c in t):
        return CHARACTER_CODE
    owner: dict[str, str] = {}
    if any(owner.setdefault(_loose(t), word) != word for word, stored in meanings.items() for t in (word, *stored)):
        return "value_meaning_repeated"
    return None
