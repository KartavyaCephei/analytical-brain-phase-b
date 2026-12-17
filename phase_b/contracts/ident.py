"""Warehouse identifiers (spec 4.2). Exact case; quoted by the dialect; no default schema."""
from __future__ import annotations

from typing import Literal

from pydantic import Field
from phase_b.contracts.base import Contract


class Ident(Contract):
    # [table] | [schema, table] | [catalog, schema, table]
    parts: list[str] = Field(min_length=1, max_length=3)

    def quoted(self, dialect: Literal["tsql", "postgres"]) -> str:
        """Quote every part by the dialect. Exact case; no default schema is ever added."""
        if dialect == "tsql":
            return ".".join("[" + p.replace("]", "]]") + "]" for p in self.parts)
        if dialect == "postgres":
            return ".".join('"' + p.replace('"', '""') + '"' for p in self.parts)
        raise ValueError(f"unknown dialect {dialect!r}")
