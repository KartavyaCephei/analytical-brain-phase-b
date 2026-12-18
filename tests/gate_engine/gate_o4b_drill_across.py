"""Gate G, O4(b): one-to-many joins inside one view, and drill-across over two unjoined fact views.

Run (project root):   uv run python -m tests.gate_engine.gate_o4b_drill_across [--fixtures alpha beta]

Every Cube result is compared with hand-written reference SQL on the same throw-away database (reader login), exact
match, Decimal-safe, NULL keys compared as NULL.
  Part 1: a one-to-many join inside one view; reference aggregates each table on its own, then joins (no fan-out).
  Part 2: two fact views with a shared key. First: what does Cube do natively (exact error or SQL)? Then the spec 7A.5
          step 3 wrapper: each side's Cube-compiled SQL (POST /sql) becomes a CTE; the two CTEs are joined by a
          deterministic FULL OUTER JOIN on the key (NULL key matches NULL key; no sentinel value).
  Part 2 checks: (1) no fan-out, both sides one-to-many; (2) keys on one side only are kept, other side NULL;
          (3) filters, time range and the NULL rule of each side stay on that side; (4) each side's row policy sits in
          the top-level WHERE of the select(s) that read the governed table (parsed with sqlglot).
Gate-only additions to the throw-away database and model are labelled "GATE-ONLY" in the output.
NULL-key rule used by wrapper and reference alike: the NULL-key group of side A is matched with the NULL-key group of
side B (one row), not shown as two rows. This is an assumption for the spec to confirm.
"""
from __future__ import annotations

import argparse
import json

import sqlglot
from sqlglot import exp

from tests.gate_engine import cube_model
from tests.gate_engine import gate_common as gc
from tests.gate_engine.gate_fixtures import FIXTURES

MEASURE_DEF = {
    "type": "measures",
    "part1": "view with a one-to-many child: Cube rows == reference (each table aggregated alone, then joined)",
    "part2": {
        "native": "record exact error or SQL for a single Cube query with measures from both sides (views; cubes; "
                  "Tesseract planner default and legacy planner)",
        "wrapper": "two /sql statements as CTEs + deterministic NULL-safe FULL OUTER JOIN, run on the reader login",
        "check1": "no fan-out: wrapper rows == reference rows (one-to-many on both sides)",
        "check2": "key only on A and key only on B present, other side NULL (not dropped, not 0); rows == reference",
        "check3": "A has filter+range, B none (and the reverse): rows == reference; the other side's SQL text and "
                  "params hold none of the first side's filter column, literal or range",
        "check4": "policy predicate (grant; deny for ledger) is a top-level WHERE conjunct of every select that "
                  "reads the governed table, with the bound value; rows == reference",
    },
    "null_key_rule": "NULL key of A matches NULL key of B (one row)",
}


# ---------------------------------------------------------------- helpers
def cols_of(side) -> list[str]:
    return [p.member for p in side.parts]


def run_cube_side(srv, token, side, key_member, key_expr, **kw):
    """Part 1 style: one Cube query on one side vs the reference of that side."""
    q = side.cube_query(key_member, kw.get("flt", False), kw.get("rng", False))
    r = srv.load(token, q)
    if not r["ok"]:
        return {"ok": False, "error": r["error"]}
    got = gc.table(r["data"], [(key_member, False)] + [(m, True) for m in cols_of(side)])
    ref = gc.table(srv_ref(side, key_expr, **kw), [("k", False), ("m0", True), ("m1", True)])
    return {"ok": True, "equal": got == ref, "got": got, "ref": ref, "query": q}


_READER = None


def srv_ref(side, key_expr, flt=False, rng=False, user=None):
    return _READER.rows(side.ref_sql(key_expr, flt, rng, user))


def inv(alias_to_member: dict) -> dict:
    return {v: k for k, v in alias_to_member.items()}


def wrapper(srv, token, side_a, side_b, flt_a=False, rng_a=False, flt_b=False, rng_b=False):
    """Spec 7A.5 step 3: Cube-compiled SQL of each side wrapped as CTEs, NULL-safe FULL OUTER JOIN on the key."""
    qa = side_a.cube_query(side_a.key_member, flt_a, rng_a)
    qb = side_b.cube_query(side_b.key_member, flt_b, rng_b)
    sa, sb = srv.sql(token, qa), srv.sql(token, qb)
    for s in (sa, sb):
        if not s["ok"]:
            return {"ok": False, "error": s["error"]}
    ia, ib = inv(sa["alias_to_member"]), inv(sb["alias_to_member"])
    sql_a = gc.inline_params(sa["sql"].strip().rstrip(";"), sa["params"])
    sql_b = gc.inline_params(sb["sql"].strip().rstrip(";"), sb["params"])
    ka, kb = ia[side_a.key_member], ib[side_b.key_member]
    sel = [f'COALESCE(a."{ka}", b."{kb}") AS k']
    sel += [f'a."{ia[m]}" AS a{i}' for i, m in enumerate(cols_of(side_a))]
    sel += [f'b."{ib[m]}" AS b{i}' for i, m in enumerate(cols_of(side_b))]
    final = (f"WITH a AS (\n{sql_a}\n), b AS (\n{sql_b}\n)\nSELECT {', '.join(sel)}\nFROM a FULL OUTER JOIN b ON "
             f'(a."{ka}" IS NULL) = (b."{kb}" IS NULL) AND COALESCE(a."{ka}"::text, \'\') = COALESCE(b."{kb}"::text, \'\')\n'
             f"ORDER BY 1")
    rows = _READER.rows(final)
    return {"ok": True, "rows": rows, "sql_a": sql_a, "sql_b": sql_b, "params_a": sa["params"],
            "params_b": sb["params"], "final": final,
            "got": gc.table(rows, [("k", False), ("a0", True), ("a1", True), ("b0", True), ("b1", True)])}


def ref_join(side_a, side_b, flt_a=False, rng_a=False, flt_b=False, rng_b=False, user=None):
    ra = side_a.ref_sql(side_a.key_expr, flt_a, rng_a, user)
    rb = side_b.ref_sql(side_b.key_expr, flt_b, rng_b, user)
    sql = ("SELECT COALESCE(l.k, r.k) AS k, l.m0 AS a0, l.m1 AS a1, r.m0 AS b0, r.m1 AS b1 FROM "
           + gc.nullsafe_full_join(ra, rb))
    return gc.table(_READER.rows(sql), [("k", False), ("a0", True), ("a1", True), ("b0", True), ("b1", True)])


# ---------------------------------------------------------------- SQL checks with sqlglot
def _conjuncts(e):
    while isinstance(e, exp.Paren):
        e = e.this
    if isinstance(e, exp.And):
        return _conjuncts(e.left) + _conjuncts(e.right)
    return [e]


def _is_grant(c, col: str, val: str) -> bool:
    if not isinstance(c, exp.EQ):
        return False
    cols = [x for x in (c.left, c.right) if isinstance(x, exp.Column)]
    lits = [x for x in (c.left, c.right) if isinstance(x, exp.Literal)]
    return bool(cols and lits and cols[0].name == col and lits[0].name == val)


def _is_deny(c, col: str, val: str) -> bool:
    txt = c.sql(dialect="postgres").lower()
    return col in txt and f"'{val}'" in txt and ("<>" in txt or "!=" in txt or "not" in txt)


def policy_check(sql: str, governed: dict[str, list[tuple]]) -> dict:
    """governed: table name -> [("grant"|"deny", column, value)]. Every select that reads a governed table directly
    must hold each of its predicates as a top-level WHERE conjunct."""
    tree = sqlglot.parse_one(sql, dialect="postgres")
    out, ok_all, seen = [], True, False
    for sel in tree.find_all(exp.Select):
        here = {t.name.lower() for t in sel.find_all(exp.Table) if t.find_ancestor(exp.Select) is sel}
        gov = {t: governed[t] for t in here if t in governed}
        if not gov:
            continue
        seen = True
        where = sel.args.get("where")
        conj = _conjuncts(where.this) if where else []
        need = [(kind, col, val, tbl) for tbl, preds in gov.items() for kind, col, val in preds]
        found = []
        for kind, col, val, tbl in need:
            ok = any((_is_grant if kind == "grant" else _is_deny)(c, col, val) for c in conj)
            found.append({"kind": kind, "table": tbl, "column": col, "value": val, "in_top_level_where": ok})
            ok_all &= ok
        out.append({"reads": sorted(here), "where": where.this.sql(dialect="postgres") if where else None,
                    "predicates": found})
    return {"ok": bool(seen and ok_all), "selects": out, "found_governed_select": seen}


def check3_leaks(own_sql, own_params, other_sql, other_params, side_own, side_other, rng_own_used, flt_own_used):
    """The other side's SQL/params must not hold this side's filter column, literal or range."""
    ev = {}
    other_txt = other_sql.lower() + " " + json.dumps(other_params).lower()
    leaks = []
    if flt_own_used:
        if side_own.opt_col.lower() in other_txt:
            leaks.append(f"column {side_own.opt_col}")
        if side_own.opt_lit and f"'{side_own.opt_lit}'" in other_sql:
            leaks.append(f"literal {side_own.opt_lit}")
    if rng_own_used:
        for d in side_own.range_:
            if d in other_txt:
                leaks.append(f"range bound {d}")
    present = []
    own_txt = own_sql.lower() + " " + json.dumps(own_params).lower()
    if flt_own_used and side_own.opt_col.lower() in own_txt:
        present.append("filter column")
    if rng_own_used and all(d in own_txt for d in side_own.range_):
        present.append("range")
    ev.update(leaks_in_other_side=leaks, present_in_own_side=present)
    return not leaks, ev


# ---------------------------------------------------------------- native attempts
def native_attempts(fx, srvs: dict, log) -> list[dict]:
    a, b = fx.sides
    cube_a, cube_b = a.parts[0].member.split(".")[1], b.parts[0].member.split(".")[1]
    root_a = {"alpha": "events_a", "beta": "flows_b"}[fx.name]
    root_b = {"alpha": "visits_a", "beta": "ledger_b"}[fx.name]
    shared = {"alpha": "segments_a.seg_name", "beta": "entities_b.entity_label"}[fx.name]
    attempts = {
        "N1 two views, key of view A": {"measures": [a.parts[0].member, b.parts[0].member],
                                        "dimensions": [a.key_member]},
        "N2 two views, each side's own key": {"measures": [a.parts[0].member, b.parts[0].member],
                                              "dimensions": [a.key_member, b.key_member]},
        "N3 two cubes (fact tables), shared dimension table": {
            "measures": [f"{root_a}.{cube_a}", f"{root_b}.{cube_b}"], "dimensions": [shared]},
    }
    out = []
    for planner, srv in srvs.items():
        tok = srv.token()
        for name, q in attempts.items():
            q = {**q, "limit": 50000}
            s = srv.sql(tok, q)
            rec = {"type": "native_attempt", "fixture": fx.name, "planner": planner, "attempt": name, "query": q}
            if not s["ok"]:
                rec.update(outcome="error", detail=s["error"])
            else:
                r = srv.load(tok, q)
                rec.update(outcome="ok" if r["ok"] else "error",
                           detail=r["error"] if not r["ok"] else f"{len(r['data'])} rows",
                           sql=gc.inline_params(s["sql"], s["params"]))
                if r["ok"]:
                    rec["data_head"] = r["data"][:3]
                    if name.startswith("N3"):    # root measures only: compare with a hand-written aggregate-first join
                        subs = [f"SELECT {sd.p1_key_expr} AS k, {sd.parts[0].agg} AS m FROM {sd.parts[0].frm} GROUP BY 1"
                                for sd in (a, b)]
                        ref = gc.table(_READER.rows("SELECT COALESCE(l.k, r.k) AS k, l.m AS a0, r.m AS b0 FROM "
                                                    + gc.nullsafe_full_join(*subs)), [("k", False), ("a0", True), ("b0", True)])
                        got = gc.table([{"k": d[shared], "a0": d.get(q["measures"][0]), "b0": d.get(q["measures"][1])}
                                        for d in r["data"]], [("k", False), ("a0", True), ("b0", True)])
                        rec["matches_reference_root_measures_only"] = got == ref
                        rec["detail"] += f"; equals aggregate-first FULL JOIN reference (root measures only): {got == ref}"
            log.write(rec)
            out.append(rec)
    return out


# ---------------------------------------------------------------- paths: wrapper and native
COLS = [("k", False), ("a0", True), ("a1", True), ("b0", True), ("b1", True)]


def eval_wrapper(srv, fx, scn: dict) -> dict:
    a, b = fx.sides
    user = scn.get("user")
    tok = srv.token(fx.user_filters(user), policy=True) if user else srv.token()
    kw = {k: scn.get(k, False) for k in ("flt_a", "rng_a", "flt_b", "rng_b")}
    w = wrapper(srv, tok, a, b, **kw)
    if not w["ok"]:
        return {"ok": False, "error": w["error"]}
    return {"ok": True, "got": w["got"], "ref": ref_join(a, b, user=user, **kw), "rows": w["rows"],
            "branches": {"A": w["sql_a"], "B": w["sql_b"]}, "final": w["final"],
            "params": {"A": w["params_a"], "B": w["params_b"]}, "only_a": fx.only_a_key, "only_b": fx.only_b_key}


def native_policy(fx, user: str) -> list[dict]:
    a, b = fx.sides
    out = [{**a.grants[user][0], "member": fx.nat_key}]
    if b.deny:
        out.append({**b.deny[0], "member": "ledger_b.zone_b"})
    return out


def eval_native(srv, fx, scn: dict) -> dict:
    """One Cube query on the CUBES (not the views): measures of both fact sides + the shared dimension table."""
    a, b = fx.sides
    user = scn.get("user")
    owner = {}
    for d in fx.doc(gate_only=True)["datasets"]:
        for m in d.get("metrics", []):
            owner[m["name"]] = d["name"]
    meas = [f"{owner[p.member.split('.')[1]]}.{p.member.split('.')[1]}" for s in (a, b) for p in s.parts]
    q: dict = {"measures": meas, "dimensions": [fx.nat_key], "limit": 50000}
    tds = [{"dimension": s.nat_range_member, "dateRange": list(s.range_)}
           for s, on in ((a, scn.get("rng_a")), (b, scn.get("rng_b"))) if on]
    if tds:
        q["timeDimensions"] = tds
    flts = [s.nat_filter for s, on in ((a, scn.get("flt_a")), (b, scn.get("flt_b"))) if on]
    if flts:
        q["filters"] = flts
    tok = srv.token(native_policy(fx, user), policy=True) if user else srv.token()
    r, sq = srv.load(tok, q), srv.sql(tok, q)
    if not r["ok"]:
        return {"ok": False, "error": r["error"], "query": q}
    rows = [{"k": d[fx.nat_key], **{c: d.get(m) for c, m in zip(("a0", "a1", "b0", "b1"), meas)}} for d in r["data"]]
    kw = {k: scn.get(k, False) for k in ("flt_a", "rng_a", "flt_b", "rng_b")}
    ra = a.ref_sql(a.p1_key_expr, kw["flt_a"], kw["rng_a"], user)
    rb = b.ref_sql(b.p1_key_expr, kw["flt_b"], kw["rng_b"], user)
    refsql = ("SELECT COALESCE(l.k, r.k) AS k, l.m0 AS a0, l.m1 AS a1, r.m0 AS b0, r.m1 AS b1 FROM "
              + gc.nullsafe_full_join(ra, rb))
    ref = gc.table(_READER.rows(refsql), COLS)
    return {"ok": True, "got": gc.table(rows, COLS), "ref": ref, "rows": rows, "query": q,
            "branches": {"ALL": gc.inline_params(sq["sql"].strip().rstrip(";"), sq["params"])},
            "params": {"ALL": sq["params"]}, "only_a": fx.only_a_native, "only_b": fx.only_b_native}


def side_texts(ev: dict, fx) -> dict:
    """SQL text that belongs to side A and to side B (native: the CTEs that read that side's tables)."""
    br = ev["branches"]
    if "A" in br:
        return {"A": br["A"], "B": br["B"]}
    tree = sqlglot.parse_one(br["ALL"], dialect="postgres")
    out = {"A": "", "B": ""}
    for cte in tree.find_all(exp.CTE):
        tabs = {t.name.lower() for t in cte.find_all(exp.Table)}
        for lab, side in (("A", fx.sides[0]), ("B", fx.sides[1])):
            if tabs & set(side.tables):
                out[lab] += cte.sql(dialect="postgres") + "\n"
    return out


def run_checks(fx, srv, pname: str, ev_fn, log, show_sql: bool = False) -> dict:
    """The four Part 2 checks on one path. ev_fn(srv, fx, scenario) -> evaluation."""
    a, b = fx.sides
    res = {"c1": None, "c2": None, "c3": None, "c4": None}
    tag = f"[{pname}]"
    ev = ev_fn(srv, fx, {})
    if not ev["ok"]:
        print(f"{tag} cannot run: {ev['error'][:300]}", flush=True)
        log.write({"type": "path_error", "fixture": fx.name, "path": pname, "error": ev["error"]})
        return {k: False for k in res}
    eq = ev["got"] == ev["ref"]
    res["c1"] = eq
    log.write({"type": "check1", "fixture": fx.name, "path": pname, "pass": eq, "rows": len(ev["got"]),
               "diff": None if eq else gc.diff(ev["got"], ev["ref"])})
    print(f"{tag} check 1 (no fan-out, one-to-many both sides): {'PASS' if eq else 'FAIL'}; rows={len(ev['got'])}"
          + ("" if eq else f"; {gc.diff(ev['got'], ev['ref'])}"), flush=True)
    by = {r["k"]: r for r in ev["rows"]}
    ra, rb = by.get(ev["only_a"]), by.get(ev["only_b"])
    ok2 = bool(eq and ra and rb and ra["a0"] is not None and ra["b0"] is None and ra["b1"] is None
               and rb["b0"] is not None and rb["a0"] is None and rb["a1"] is None)
    res["c2"] = ok2
    log.write({"type": "check2", "fixture": fx.name, "path": pname, "pass": ok2, "only_a_row": ra, "only_b_row": rb})
    print(f"{tag} check 2 (one-side-only keys kept, other side NULL): {'PASS' if ok2 else 'FAIL'}\n"
          f"   key only on A ({ev['only_a']!r}): {dict(ra) if ra else 'MISSING'}\n"
          f"   key only on B ({ev['only_b']!r}): {dict(rb) if rb else 'MISSING'}", flush=True)
    nullrow = by.get(None)
    print(f"   NULL-key row (both sides have NULL keys; matched into one row): {dict(nullrow) if nullrow else 'none'}",
          flush=True)

    c3_ok = True
    for label, scn, own, other in (("A has filter+range, B has none", dict(flt_a=True, rng_a=True), "A", "B"),
                                   ("B has filter+range, A has none", dict(flt_b=True, rng_b=True), "B", "A")):
        e3 = ev_fn(srv, fx, scn)
        if not e3["ok"]:
            c3_ok = False
            print(f"{tag} check 3 [{label}]: error {e3['error'][:300]}", flush=True)
            log.write({"type": "check3", "fixture": fx.name, "path": pname, "case": label, "pass": False,
                       "error": e3["error"]})
            continue
        eq3 = e3["got"] == e3["ref"]
        tx = side_texts(e3, fx)
        so, sx = (a, b) if own == "A" else (b, a)
        leak_ok, evd = check3_leaks(tx[own], [], tx[other], [], so, sx, True, True)
        ok3 = eq3 and leak_ok
        # negative control: the leak test must flag a leak when the two sides are swapped
        swapped_ok, _ = check3_leaks(tx[own], [], tx[own], [], so, sx, True, True)
        if swapped_ok:
            ok3 = False
            print(f"{tag}   NEGATIVE CONTROL FAILED: the leak test did not flag a leak", flush=True)
        c3_ok &= ok3
        log.write({"type": "check3", "fixture": fx.name, "path": pname, "case": label, "pass": ok3,
                   "numbers_equal": eq3, "evidence": evd, "diff": None if eq3 else gc.diff(e3["got"], e3["ref"])})
        print(f"{tag} check 3 [{label}]: {'PASS' if ok3 else 'FAIL'}; numbers == reference: {eq3}; "
              f"other side holds none of it: {leak_ok}; {evd}"
              + ("" if eq3 else f"; {gc.diff(e3['got'], e3['ref'])}"), flush=True)
    res["c3"] = c3_ok

    governed = {"alpha": {"segments_a": [("grant", "seg_name", None)]},
                "beta": {"entities_b": [("grant", "entity_label", None)],
                         "ledger_b": [("deny", "zone_b", "zone_3")]}}[fx.name]
    c4_ok = True
    for user in ("user_1", "user_2"):
        e4 = ev_fn(srv, fx, {"user": user})
        if not e4["ok"]:
            c4_ok = False
            print(f"{tag} check 4 [{user}]: error {e4['error'][:300]}", flush=True)
            log.write({"type": "check4", "fixture": fx.name, "path": pname, "user": user, "pass": False,
                       "error": e4["error"]})
            continue
        eq4 = e4["got"] == e4["ref"]
        gv = a.grants[user][0]["values"][0]
        gov = {t: [(k, c, (gv if k == "grant" else v)) for k, c, v in preds] for t, preds in governed.items()}
        pcs = {name: policy_check(sql, gov) for name, sql in e4["branches"].items()}
        ok4 = eq4 and all(p["ok"] for p in pcs.values())
        # negative control: with the WHERE clauses removed the policy check must fail
        broken = {}
        for name, sql in e4["branches"].items():
            t = sqlglot.parse_one(sql, dialect="postgres")
            for sel in t.find_all(exp.Select):
                sel.set("where", None)
            broken[name] = policy_check(t.sql(dialect="postgres"), gov)["ok"]
        if any(broken.values()):
            ok4 = False
            print(f"{tag}   NEGATIVE CONTROL FAILED: policy check passed with the predicates removed", flush=True)
        c4_ok &= ok4
        log.write({"type": "check4", "fixture": fx.name, "path": pname, "user": user, "pass": ok4,
                   "numbers_equal": eq4, "policy": pcs, "sql": e4["branches"], "params": e4["params"]})
        print(f"{tag} check 4 [{user}]: {'PASS' if ok4 else 'FAIL'}; numbers == reference: {eq4}; policy in own "
              f"branch: " + ", ".join(f"{n}={p['ok']}" for n, p in pcs.items())
              + f"; negative control (WHERE removed) passes policy check: {any(broken.values())} (must be False)"
              + ("" if eq4 else f"; {gc.diff(e4['got'], e4['ref'])}"), flush=True)
        for name, pc in pcs.items():
            for s in pc["selects"]:
                print(f"   branch {name}: select reads {s['reads']}: " + "; ".join(
                    f"{p['kind']} {p['column']}={p['value']!r}: {'in WHERE' if p['in_top_level_where'] else 'MISSING'}"
                    for p in s["predicates"]), flush=True)
        if user == "user_1" and show_sql:
            for name, sql in e4["branches"].items():
                print(f"\n--- {pname}: SQL '{name}' for user_1 (bound values inlined) ---\n"
                      + sqlglot.parse_one(sql, dialect="postgres").sql(dialect="postgres", pretty=True), flush=True)
                print(f"    bound params: {e4['params'][name]}", flush=True)
            if e4.get("final"):
                print("--- wrapper (final) SQL ---\n" + e4["final"].replace(e4["branches"]["A"], "<A>")
                      .replace(e4["branches"]["B"], "<B>"), flush=True)
    res["c4"] = c4_ok
    return res


# ---------------------------------------------------------------- one fixture
def run_fixture(fx, log) -> dict:
    global _READER
    res: dict = {"part1": None, "native": None, "wrapper": None, "native_ok": False}
    fx.build()
    fx.extend_db()
    a, b = fx.sides
    model_yaml, skipped = cube_model.to_cube_yaml(fx.doc(gate_only=True))
    log.write({"type": "model", "fixture": fx.name, "skipped_members": skipped,
               "gate_only": [s.note for s in fx.sides if s.gate_only] + [fx.name + ": extra rows through admin login"]})
    _READER = gc.Reader(fx.reader_dsn)
    srv = gc.CubeServer(f"o4b_{fx.name}", model_yaml, fx.reader_dsn)
    legacy = None
    try:
        print(f"\n##### {fx.name}: Cube settings: {json.dumps(srv.settings)}", flush=True)
        print(f"gate-only parts: {[s.note for s in fx.sides if s.gate_only]}; model members skipped (not "
              f"SUM/COUNT/AVG/MIN/MAX): {skipped}", flush=True)
        tok = srv.token()
        # ---------------- Part 1
        p1_ok = True
        for side in (a, b):
            r = run_cube_side(srv, tok, side, side.p1_key_member, side.p1_key_expr)
            naive = gc.table(_READER.rows(side.naive), [("k", False), ("m0", True)])
            full = gc.table(srv_ref(side, side.p1_key_expr), [("k", False), ("m0", True), ("m1", True)])
            refm0 = sorted(((t[0], t[1]) for t in full), key=lambda t: tuple((x is None, str(x)) for x in t))
            fan = naive != refm0
            ok = r["ok"] and r["equal"]
            if side is a:
                p1_ok &= ok
            rec = {"type": "part1", "fixture": fx.name, "side": side.label, "view": side.view,
                   "gate_only": side.gate_only, "pass": ok, "rows": len(r.get("got", [])),
                   "error": r.get("error"), "fan_out_visible_in_naive_join": fan,
                   "diff": None if ok else gc.diff(r.get("got", []), r.get("ref", []))}
            log.write(rec)
            print(f"Part 1 side {side.label} ({side.view}{' GATE-ONLY child table' if side.gate_only else ''}): "
                  f"{'PASS' if ok else 'FAIL'}; rows={rec['rows']}; naive one-to-many join differs from reference "
                  f"(fan-out would show): {fan}" + ("" if ok else f"; {rec['diff']} {r.get('error', '')}"), flush=True)
        res["part1"] = p1_ok
        # ---------------- Part 2: what does Cube do natively?
        legacy = gc.CubeServer(f"o4b_{fx.name}_legacy", model_yaml, fx.reader_dsn,
                               extra_env={"CUBEJS_TESSERACT_SQL_PLANNER": "false"})
        nat = native_attempts(fx, {"tesseract (default)": srv, "legacy planner": legacy}, log)
        print("Part 2 native attempts (ONE Cube query with measures of both sides, no wrapper):", flush=True)
        for r in nat:
            print(f"  [{r['planner']}] {r['attempt']}: {r['outcome']} - {str(r['detail'])[:260]}", flush=True)
        res["native_ok"] = any(r["outcome"] == "ok" for r in nat)
        # ---------------- Part 2: the four checks on the wrapper path, and on the native path if Cube accepted it
        print("\n== Part 2 checks, WRAPPER path (spec 7A.5 step 3: two /sql statements as CTEs + FULL OUTER JOIN) ==",
              flush=True)
        res["wrapper"] = run_checks(fx, srv, "wrapper", eval_wrapper, log, show_sql=True)
        if res["native_ok"]:
            print("\n== Part 2 checks, NATIVE path (one Cube query on the cubes, Tesseract planner) ==", flush=True)
            res["native"] = run_checks(fx, srv, "native", eval_native, log, show_sql=True)
    finally:
        for s in (srv, legacy):
            if s is not None:
                s.stop()
        if _READER is not None:
            _READER.close()
    return res


def main() -> int:
    gc.stdout_utf8()
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", nargs="*", default=["alpha", "beta"])
    args = ap.parse_args()
    lock_conn = gc.acquire_lock_or_exit()
    log = gc.GateLog("o4b")
    log.write(MEASURE_DEF)
    fixtures, results = [], {}
    try:
        for name in args.fixtures:
            fx = FIXTURES[name]()
            fixtures.append(fx)
            try:
                results[name] = run_fixture(fx, log)
            except Exception as e:
                print(f"ERROR {name}: {type(e).__name__}: {str(e)[:400]}", flush=True)
                log.write({"type": "error", "fixture": name, "error": f"{type(e).__name__}: {str(e)[:500]}"})
                results[name] = {}
    finally:
        for fx in fixtures:
            try:
                fx.drop()
            except Exception as e:
                print(f"DROP FAILED for {fx.name}: {type(e).__name__}", flush=True)
        print(f"\nthrow-away databases left by this run: {gc.leftover_databases() or 'none'}", flush=True)
        lock_conn.close()

    def pf(v):
        return "n/a" if v is None else ("PASS" if v else "FAIL")
    rows = []
    for name, r in results.items():
        for path in ("wrapper", "native"):
            c = r.get(path)
            if c is None and path == "native":
                rows.append([name, pf(r.get("part1")), "native", "n/a (Cube refused the query)", "", "", ""])
                continue
            c = c or {}
            rows.append([name, pf(r.get("part1")), path, pf(c.get("c1")), pf(c.get("c2")), pf(c.get("c3")),
                         pf(c.get("c4"))])
    print("\n=== O4(b) PASS/FAIL: fixture x (Part 1, Part 2 checks 1..4) per path ===")
    print(gc.pretty_table(["fixture", "Part 1", "Part 2 path", "c1 no fan-out", "c2 one-side keys",
                           "c3 independence", "c4 RLS in branch"], rows))
    print(f"\nlog: {log.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
