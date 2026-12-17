"""B2: deterministic normalization (spec 3.1). No LLM, no date parsing, no n-gram chopping."""
from __future__ import annotations

import re
import unicodedata

from phase_b.contracts.pack import Normalized

_SEPARATORS = set("-/._#")
_EDGE = ".,;:!?()[]{}\"'"          # punctuation around a token (not part of the code)


def _is_latin(ch: str) -> bool:
    return "LATIN" in unicodedata.name(ch, "")


def _script_ok(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return True
    return sum(_is_latin(c) for c in letters) / len(letters) >= 0.5


def normalize(question: str) -> Normalized:
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", question)).strip()
    codes: list[str] = []
    for raw in text.split(" "):
        tok = raw.strip(_EDGE)
        if not tok or not any(c.isalnum() for c in tok):
            continue
        if any(c.isdigit() for c in tok) or any(c in _SEPARATORS for c in tok):
            if tok not in codes:
                codes.append(tok)
    return Normalized(text=text, code_tokens=codes, script_ok=_script_ok(text))
