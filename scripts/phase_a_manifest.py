"""Write the list of tables and columns of Phase A (onboarding) from its own migrations. Read only: it opens the
SQL files of a clone and changes nothing there. The list is the independent source of the inventory test.

    uv run python scripts/phase_a_manifest.py <clone>/backend/migrations/versions <commit> > tests/fixtures/phase_a/fields.json
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

NOT_A_COLUMN = {"primary", "unique", "check", "constraint", "foreign", "exclude", "like"}


def _parts(body: str) -> list[str]:
    """The comma-separated parts of a CREATE TABLE body, commas inside parentheses or quotes excluded."""
    out, depth, quoted, cur = [], 0, False, ""
    for ch in body:
        if ch == "'":
            quoted = not quoted
        if not quoted and ch == "(":
            depth += 1
        if not quoted and ch == ")":
            depth -= 1
        if ch == "," and depth == 0 and not quoted:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return [*out, cur]


def _body(sql: str, start: int) -> str:
    depth, quoted = 1, False
    for i in range(start, len(sql)):
        ch = sql[i]
        if ch == "'":
            quoted = not quoted
        elif not quoted:
            depth += (ch == "(") - (ch == ")")
            if depth == 0:
                return sql[start:i]
    raise ValueError("CREATE TABLE without an end")


def read(folder: Path) -> dict[str, list[str]]:
    tables: dict[str, list[str]] = {}
    for path in sorted(p for p in folder.iterdir()
                       if p.suffix in (".sql", ".py") and not p.stem.endswith("_down")):
        sql = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8"))
        if path.suffix == ".py":                        # only the upgrade part of a Python migration
            sql = sql.split("def downgrade", 1)[0]
        for m in re.finditer(r"CREATE TABLE\s+(?:IF NOT EXISTS\s+)?(?:\w+\.)?(\w+)\s*\(", sql, re.I):
            cols = [p.split()[0].strip('"').lower() for p in _parts(_body(sql, m.end())) if p.split()]
            tables[m[1].lower()] = [c for c in cols if c not in NOT_A_COLUMN]
        for m in re.finditer(r"ALTER TABLE\s+(?:ONLY\s+)?(?:\w+\.)?(\w+)([^;]*?ADD COLUMN[^;]*);", sql, re.I):
            for c in re.findall(r"ADD COLUMN\s+(?:IF NOT EXISTS\s+)?(\w+)", m[2], re.I):
                if c.lower() not in tables.setdefault(m[1].lower(), []):
                    tables[m[1].lower()].append(c.lower())
    return tables


if __name__ == "__main__":
    found = read(Path(sys.argv[1]))
    print(json.dumps({"commit": sys.argv[2], "tables": dict(sorted(found.items()))}, indent=1))
