"""Engine gate only (not product code): turn a Phase B Ossie document (the fixture model.yaml, as a dict)
into a Cube data model (YAML text). Deterministic; every name comes from the document.

- one cube per dataset (sql_table from CEPHEI ident.parts);
- a primary-key dimension per dataset (Cube needs it to de-duplicate one-to-many joins);
- Ossie relationships -> Cube joins on the `from` dataset (ManyToOne -> many_to_one, OneToMany -> one_to_many);
- Ossie fields with a `dimension` key -> dimensions (is_time -> time); metrics `SUM/COUNT/AVG/MIN/MAX(col)` -> measures
  (other metrics, such as ratios, are skipped and listed in the returned `skipped`);
- CEPHEI views -> Cube views, members included by join path (BFS from the first dataset of the view).
`refresh_key` (optional): {"every": "1 second"} puts a refresh_key on every cube; add "sql_count": true to also poll
`SELECT COUNT(*)` of the cube's table (a data-based key).
"""
from __future__ import annotations

import re
from collections import deque

import yaml

VENDOR = "CEPHEI"
REL = {"ManyToOne": "many_to_one", "OneToMany": "one_to_many", "OneToOne": "one_to_one"}
DTYPE = {"String": "string", "Integer": "number", "Decimal": "number", "Date": "time", "Boolean": "boolean"}
AGG = {"SUM": "sum", "COUNT": "count", "AVG": "avg", "MIN": "min", "MAX": "max"}
_AGG_RE = re.compile(r"^\s*(SUM|COUNT|AVG|MIN|MAX)\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)\s*$", re.I)
_COL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ext(entity: dict) -> dict:
    for e in entity.get("nonportable_extensions", []):
        if e.get("vendor_name") == VENDOR:
            return e["data"]
    return {}


def table_of(ds: dict) -> str:
    parts = _ext(ds)["ident"]["parts"]
    return ".".join(parts)


def views_of(doc: dict) -> list[dict]:
    return _ext(doc)["views"]


def _pk_sql(cols: list[str]) -> str:
    if len(cols) == 1:
        return "{CUBE}." + cols[0]
    return " || '|' || ".join(f"CAST({{CUBE}}.{c} AS TEXT)" for c in cols)


def to_cube_yaml(doc: dict, refresh_key: dict | None = None) -> tuple[str, list[str]]:
    """Return (cube YAML text, list of skipped member ids)."""
    skipped: list[str] = []
    cubes: dict[str, dict] = {}
    col_of: dict[str, dict[str, str]] = {}          # dataset -> field name -> column
    kind_of: dict[str, dict[str, str]] = {}         # dataset -> member name -> measure | dimension
    for ds in doc["datasets"]:
        name = ds["name"]
        tbl = table_of(ds)
        cube = {"name": name, "sql_table": tbl, "joins": [], "dimensions": [], "measures": []}
        if refresh_key:
            rk: dict = {"every": refresh_key["every"]}
            if refresh_key.get("sql_count"):
                rk["sql"] = f"SELECT COUNT(*) FROM {tbl}"
            cube["refresh_key"] = rk
        pk = ds.get("primary_key") or []
        if pk:
            cube["dimensions"].append({"name": "pk__", "sql": _pk_sql(pk), "type": "string",
                                       "primary_key": True, "public": False})
        col_of[name], kind_of[name] = {}, {}
        for f in ds.get("fields", []):
            sql = f["expression"]["sql"].strip()
            col_of[name][f["name"]] = sql
            if "dimension" not in f:
                continue
            is_time = bool((f["dimension"] or {}).get("is_time"))
            if not _COL_RE.match(sql):
                skipped.append(f"{name}.{f['name']}")
                continue
            cube["dimensions"].append({"name": f["name"], "sql": "{CUBE}." + sql,
                                       "type": "time" if is_time else DTYPE[f["datatype"]]})
            kind_of[name][f["name"]] = "dimension"
        for m in ds.get("metrics", []):
            hit = _AGG_RE.match(m["expression"]["sql"])
            if not hit:
                skipped.append(f"{name}.{m['name']}")
                continue
            agg, col = hit.group(1).upper(), hit.group(2)
            item = {"name": m["name"], "type": AGG[agg]}
            if agg != "COUNT":
                item["sql"] = "{CUBE}." + col
            cube["measures"].append(item)
            kind_of[name][m["name"]] = "measure"
        cubes[name] = cube

    edges: dict[str, list[str]] = {}
    for r in doc.get("relationships", []):
        on = " AND ".join(f"{{CUBE}}.{a} = {{{r['to']}}}.{b}" for a, b in zip(r["from_columns"], r["to_columns"]))
        cubes[r["from"]]["joins"].append({"name": r["to"], "relationship": REL[r["cardinality"]], "sql": on})
        edges.setdefault(r["from"], []).append(r["to"])

    def paths(root: str) -> dict[str, list[str]]:
        out, todo = {root: []}, deque([root])
        while todo:
            t = todo.popleft()
            for n in edges.get(t, []):
                if n not in out:
                    out[n] = out[t] + [n]
                    todo.append(n)
        return out

    views = []
    for v in views_of(doc):
        root = v["datasets"][0]
        pth = paths(root)
        members: dict[str, list[str]] = {}
        for mid in [*v.get("measures", []), *v.get("dimensions", []), *v.get("time_dimensions", [])]:
            ds, nm = mid.split(".", 1)
            if nm not in kind_of[ds]:
                continue                                  # skipped member (e.g. a ratio)
            if ds not in pth:
                raise ValueError(f"{mid} not reachable from {root}")
            members.setdefault(".".join([root, *pth[ds]]), []).append(nm)
        views.append({"name": v["name"], "cubes": [{"join_path": jp, "includes": inc}
                                                   for jp, inc in members.items()]})
    out = [{k: val for k, val in c.items() if val != []} for c in cubes.values()]
    return yaml.safe_dump({"cubes": out, "views": views}, sort_keys=False, allow_unicode=True), skipped
