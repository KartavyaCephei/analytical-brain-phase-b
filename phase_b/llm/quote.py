"""One quote for data in prompts (SEC-13; step 4e fix F1). B4, tools.py and B12 use it.

The body is JSON. Every "<", ">" and "&", and the angle lookalikes below, become JSON \\u escapes.
JSON syntax itself uses none of these characters, so they only occur inside strings, where a
\\u escape is valid: the body stays valid JSON and json.loads gives the original data. No tag of
any kind (closing, opening, other names, attributes, "/>", zero-width or lookalike tricks) can
appear inside the quote, so a value can never end the wrapper or open a new one."""
from __future__ import annotations

import json
import re
from typing import Any

_ESCAPES = {ch: f"\\u{ord(ch):04x}" for ch in (
    "<", ">", "&",
    "\uff1c", "\uff1e",        # fullwidth less-than / greater-than
    "\ufe64", "\ufe65",        # small less-than / greater-than
    "\u2329", "\u232a",        # angle brackets
    "\u3008", "\u3009",        # CJK angle brackets
    "\u27e8", "\u27e9",        # mathematical angle brackets
    "\u2039", "\u203a",        # single angle quotation marks
    "\u02c2", "\u02c3",        # modifier letter arrowheads
    "\u276c", "\u276d", "\u276e", "\u276f", "\u2770", "\u2771",   # ornamental angle brackets
    "\u29fc", "\u29fd",        # curved angle brackets
    "\ufe3f", "\ufe40",        # presentation-form angle brackets
    "\u226e", "\u226f",        # not less-than / not greater-than
)}
_ESCAPE_RE = re.compile("[" + "".join(re.escape(c) for c in _ESCAPES) + "]")
_TAG = re.compile(r"[a-z_]+")


def quote_data(tag: str, payload: Any) -> str:
    """`<tag>` + JSON of `payload` with every angle character escaped + `</tag>`."""
    if not _TAG.fullmatch(tag):
        raise ValueError("tag must be a plain lower-case name")
    body = json.dumps(payload, default=str, ensure_ascii=False)
    body = _ESCAPE_RE.sub(lambda m: _ESCAPES[m.group(0)], body)
    return f"<{tag}>{body}</{tag}>"
