"""Cube's bind placeholders -> the gateway's form (never inside a string literal: sqlglot tokens decide).

Cube Postgres:  $1, $2 ...   (a number may repeat or come out of order)
Cube T-SQL:     @_1, @_2 ...
Gateway form:   Postgres %s (psycopg)   |   T-SQL ?   (pyodbc), params expanded in order of occurrence.

psycopg reads every `%` of the text once a params list is passed, so each literal `%` of the SQL text
(Cube writes `ILIKE '%' || $1 || '%'`) is doubled, and Postgres always gets a list, also an empty one."""
from __future__ import annotations

import re

from sqlglot.dialects.postgres import Postgres
from sqlglot.dialects.tsql import TSQL
from sqlglot.tokens import TokenType

_TSQL_NAME = re.compile(r"^_(\d+)$")


def gateway_form(sql: str, params: list, dialect: str) -> tuple[str, list]:
    if dialect not in ("postgres", "tsql"):
        raise ValueError("unsupported dialect")
    tok = (Postgres if dialect == "postgres" else TSQL).Tokenizer().tokenize(sql)
    spans: list[tuple[int, int, int]] = []                     # (start, end exclusive, 1-based index)
    for a, b in zip(tok, tok[1:]):
        if a.token_type != TokenType.PARAMETER or b.start != a.end + 1:
            continue
        if dialect == "postgres" and a.text == "$" and b.token_type == TokenType.NUMBER and b.text.isdigit():
            spans.append((a.start, b.end + 1, int(b.text)))
        elif dialect == "tsql" and a.text == "@" and (m := _TSQL_NAME.match(b.text)):
            spans.append((a.start, b.end + 1, int(m.group(1))))
    out, last, expanded = [], 0, []
    mark = "%s" if dialect == "postgres" else "?"
    for start, end, n in spans:
        out.append(_text(sql[last:start], dialect))
        out.append(mark)
        if not 1 <= n <= len(params):
            raise ValueError(f"placeholder {n} has no parameter")
        expanded.append(params[n - 1])
        last = end
    out.append(_text(sql[last:], dialect))
    return "".join(out), expanded


def _text(piece: str, dialect: str) -> str:
    return piece.replace("%", "%%") if dialect == "postgres" else piece
