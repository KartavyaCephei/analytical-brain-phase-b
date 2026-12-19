"""Fill placeholder grant values in a model YAML from one values file.

    uv run python -m scripts.apply_grant_values --model tenants/X/model.yaml --values tenants/X/grant_values.yaml

The values file maps a placeholder token to a list of values. Every grant (tenant row_grants and
role deny_rules) whose values hold that token gets the list. Refuses an unknown/unused token, an
empty list, and any placeholder left over. Writes only under tenants/, editing the text line by line (comments, order and layout stay). Prints counts only."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
PLACEHOLDER_PREFIX = "TODO_"


_ITEM = re.compile(r'^(?P<pre>\s*-\s+)(?:"(?P<tok>[^"]*)"|(?P<tok2>[^\s"\'#]+))(?P<tail>[ \t]*(?:#.*)?)\r?\n?$')


class GrantValuesError(Exception):
    pass


def _grants(model: dict):
    for ext in model.get("nonportable_extensions") or []:
        tenant = (ext.get("data") or {}).get("tenant") or {}
        yield from tenant.get("row_grants") or []
        for role in tenant.get("roles") or []:
            yield from role.get("deny_rules") or []


def apply(model_path: Path, values_path: Path, *, allow_test_path: bool = False) -> dict:
    model_path = Path(model_path).resolve()
    if not allow_test_path and not model_path.is_relative_to(REPO / "tenants"):
        raise GrantValuesError("the model must be under tenants/")
    mapping = yaml.safe_load(Path(values_path).read_text(encoding="utf-8")) or {}
    if not isinstance(mapping, dict):
        raise GrantValuesError("the values file must map a placeholder to a list")
    for token, vals in mapping.items():
        if not isinstance(vals, list) or not vals:
            raise GrantValuesError("empty or invalid value list for a placeholder")
    text = model_path.read_bytes().decode("utf-8")
    original = yaml.safe_load(text)
    used: set[str] = set()
    updated = 0
    expected = yaml.safe_load(text)
    for g in _grants(expected):
        vals = g.get("values") or []
        hits = [v for v in vals if v in mapping]
        if hits:
            if len(vals) != 1:
                raise GrantValuesError("a placeholder grant must hold only the placeholder")
            g["values"] = [str(v) for v in mapping[hits[0]]]
            used.add(hits[0])
            updated += 1
    unused = set(mapping) - used
    if unused:
        raise GrantValuesError(f"unused or unknown placeholders: {len(unused)}")
    left = sum(1 for g in _grants(expected) for v in g.get("values") or []
               if str(v).startswith(PLACEHOLDER_PREFIX))
    if left:
        raise GrantValuesError(f"placeholders left over: {left}")
    # Line-based edit: only the placeholder list items change; all other bytes stay.
    out, replaced = [], 0
    for line in text.splitlines(keepends=True):
        m = _ITEM.match(line)
        if m and (m.group("tok") or m.group("tok2")) in mapping:
            tok = m.group("tok") or m.group("tok2")
            eol = line[len(line.rstrip("\r\n")):]
            lines = [f'{m.group("pre")}{json.dumps(str(v), ensure_ascii=False)}' for v in mapping[tok]]
            lines[0] += m.group("tail")
            out.append(eol.join(lines) + eol)
            replaced += 1
        else:
            out.append(line)
    new_text = "".join(out)
    if replaced != updated or yaml.safe_load(new_text) != expected or yaml.safe_load(text) != original:
        raise GrantValuesError("the text edit does not match the expected model; nothing written")
    model_path.write_bytes(new_text.encode("utf-8"))
    return {"placeholders": len(used), "grants_updated": updated}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--values", required=True)
    ap.add_argument("--allow-test-path", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    try:
        c = apply(Path(a.model), Path(a.values), allow_test_path=a.allow_test_path)
    except GrantValuesError as e:
        print(f"refused: {e}")
        return 2
    print(f"placeholders={c['placeholders']} grants_updated={c['grants_updated']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
