"""Gate G, O4(a): does the Cube result cache stay correct across data loads, users and filter values?
(S5 is bypassed: this script calls the Cube REST API directly with a hand-made JWT.)

Run (project root):   uv run python -m tests.gate_engine.gate_o4a_cache [--fixtures alpha beta] [--configs C0 C1 ...]

MEASURES (defined before any run; also written as the first line of the log):
  per repeat run: {fixture, cache_config, run_id, user, query, statements_delta (data vs refresh_key, in the request
  window and up to the next request), rows, reference_rows, stale (bool), pass}.
  run1 (data load between two identical queries): PASS = 2nd result equals the NEW reference (never the pre-load value).
        The 2nd query is sent immediately after the INSERT (no sleep). If it is stale, a 3rd query after WAIT_S seconds
        is also recorded (pass_after_wait) to show how long the staleness lasts.
  run2 (user_1 then user_2, same query, different policies): PASS = user_2 rows equal user_2's reference, differ from
        user_1's rows, and either a data statement ran for user_2 or the cache key (sql+params from /sql) differs.
  run3 (same user and shape, two filter values): PASS = each result equals its own reference.
Reference = hand-written SQL on the reader login of the same throw-away database (never cached).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time

from tests.gate_engine import cube_model
from tests.gate_engine import gate_common as gc
from tests.gate_engine.gate_fixtures import FIXTURES

WAIT_S = 12          # longer than Cube's default 10 s refresh-key period
SETTLE_S = 1.5       # lets background renewals show up in the statement log before the window is closed

# Cache configurations. Source lines are for Cube 1.7.42 in tests/gate_engine/cube/node_modules/@cubejs-backend/.
CONFIGS = {
    "C0": dict(desc="POC settings unchanged: cacheAndQueueDriver memory, no refreshKey (Cube default: "
                    "'every 10 seconds'), default query cache",
               server={}, refresh_key=None, query_cache=None,
               source="schema-compiler/dist/src/adapter/BaseQuery.js:3489-3497 (default refresh key), :4135-4141 "
                      "(threshold 10), :4031-4040 (FLOOR(epoch/10) SQL)"),
    "C1": dict(desc="C0 + request parameter cache='no-cache' (top-level body.cache of POST /load)", server={},
               refresh_key=None, query_cache="no-cache",
               source="api-gateway/dist/src/gateway.js:261 (body.cache -> cacheMode, kept by both normalizeQuery "
                      "calls :1060 and :1083); query-orchestrator/dist/src/orchestrator/QueryCache.js:109 (forceNoCache)"),
    "C2": dict(desc="C0 + request parameter cache='must-revalidate' (top-level body.cache)", server={},
               refresh_key=None, query_cache="must-revalidate",
               source="api-gateway/dist/src/gateway.js:261; query-orchestrator/dist/src/orchestrator/QueryCache.js:"
                      "148-159 (renewQuery with skipRefreshKeyWaitForRenew)"),
    "C1q": dict(desc="C0 + cache='no-cache' INSIDE the query JSON (query.cache)", server={}, refresh_key=None,
                query_cache="no-cache", cache_where="query",
                source="api-gateway/dist/src/query.js:342-352 + gateway.js:1060/:1083: with a queryRewrite the query is "
                       "normalised twice; the 2nd call resets cacheMode to 'stale-if-slow', so query.cache is ignored"),
    "C2q": dict(desc="C0 + cache='must-revalidate' INSIDE the query JSON (query.cache)", server={}, refresh_key=None,
                query_cache="must-revalidate", cache_where="query",
                source="same as C1q"),
    "C3": dict(desc="cube refresh_key every '1 second' on every cube (extra config)", server={},
               refresh_key={"every": "1 second"}, query_cache=None,
               source="schema-compiler/dist/src/adapter/BaseQuery.js:3475-3484 (cube refreshKey.every) and "
                      ":4242-4255 (threshold = max(round(1/10),1) = 1 s)"),
    "C4": dict(desc="cube refresh_key {sql: SELECT COUNT(*) FROM <cube table>, every: '1 second'} (data-based key)",
               server={}, refresh_key={"every": "1 second", "sql_count": True}, query_cache=None,
               source="schema-compiler/dist/src/adapter/BaseQuery.js:3459-3472 (refreshKey.sql; threshold from "
                      "every, :4242-4255)"),
    "C5": dict(desc="queryCacheOptions.refreshKeyRenewalThreshold=1 only (default 10 s refresh key kept)",
               server={"refreshKeyRenewalThreshold": 1}, refresh_key=None, query_cache=None,
               source="server-core/dist/src/core/optionsValidate.js:108-112 (allowed keys); "
                      "query-orchestrator/dist/src/orchestrator/QueryCache.js:257-258 (renewalThreshold override)"),
    "C6": dict(desc="C4 (data-based refresh_key, every 1 second) + request parameter cache='must-revalidate'",
               server={}, refresh_key={"every": "1 second", "sql_count": True}, query_cache="must-revalidate",
               source="BaseQuery.js:3459-3472 + gateway.js:261 + QueryCache.js:148-159"),
}

MEASURE_DEF = {
    "type": "measures",
    "per_run_fields": ["fixture", "cache_config", "run_id", "user", "query", "statements_delta", "rows",
                       "reference_rows", "stale", "pass"],
    "run1": "same user, same query twice, INSERT through the admin login in between, 2nd query immediately; "
            "PASS = 2nd result equals the new reference",
    "run2": "user_1 then user_2, same query; PASS = user_2 equals user_2 reference, differs from user_1, and a "
            "data statement ran or the cache key differs",
    "run3": "same user and shape, two filter values; PASS = each equals its own reference",
    "wait_s": WAIT_S,
    "reference": "hand-written SQL on the throw-away database, reader login, never cached",
}


class Runner:
    def __init__(self, fx, cfg_id, cfg, log):
        self.fx, self.cid, self.cfg, self.log = fx, cfg_id, cfg, log
        self.recs: list[dict] = []
        self.load_n = 0

    # ---- one Cube request, timed
    def _query(self, user, extra=None) -> dict:
        c = self.fx.cache
        q = {"measures": [c["measure"]], "dimensions": [c["key_member"]], "limit": 5000}
        if extra:
            q["filters"] = [{"member": c["filt_member"], "operator": "equals", "values": [extra]}]
        top = None
        if self.cfg["query_cache"]:
            if self.cfg.get("cache_where") == "query":
                q["cache"] = self.cfg["query_cache"]        # inside the query JSON
            else:
                top = self.cfg["query_cache"]               # top-level request parameter (body.cache)
        tok = self.srv.token([c["grants"][user][0]], policy=True)
        key = None
        s = self.srv.sql(tok, q)
        if s["ok"]:
            key = hashlib.sha1(json.dumps([s["sql"], s["params"]]).encode()).hexdigest()[:12]
        t0 = gc.now_ms()
        r = self.srv.load(tok, q, cache=top)
        t1 = gc.now_ms()
        rec = {"t0": t0, "t1": t1, "user": user, "query": q, "cache_key": key, "ok": r["ok"],
               "error": None if r["ok"] else r["error"]}
        rec["table"] = gc.table(r["data"], [(c["key_member"], False), (c["measure"], True)]) if r["ok"] else None
        self.recs.append(rec)
        return rec

    def _ref(self, user, extra=None) -> list[tuple]:
        c = self.fx.cache
        where = c["grants"][user][1] + (f" AND {c['filt_expr']} = '{extra}'" if extra else "")
        rows = self.reader.rows(f"SELECT {c['key_expr']} AS k, {c['agg']} AS m FROM {c['frm']} WHERE {where} "
                                f"GROUP BY 1")
        return gc.table(rows, [("k", False), ("m", True)])

    def _result(self, run_id, rec, ref, **extra) -> dict:
        out = {"type": "run", "fixture": self.fx.name, "cache_config": self.cid, "run_id": run_id,
               "user": rec["user"], "query": rec["query"], "cache_key": rec["cache_key"],
               "rows": None if rec["table"] is None else len(rec["table"]),
               "reference_rows": len(ref), "error": rec["error"], "_rec": rec, **extra}
        self.out.append(out)
        return out

    def run(self):
        fx = self.fx
        model_yaml, _skipped = cube_model.to_cube_yaml(fx.doc(), self.cfg["refresh_key"])
        self.srv = gc.CubeServer(f"o4a_{fx.name}_{self.cid}", model_yaml, fx.reader_dsn, self.cfg["server"])
        self.reader = gc.Reader(fx.reader_dsn)
        self.adm = fx.admin()
        self.out: list[dict] = []
        try:
            self.log.write({"type": "config", "fixture": fx.name, "cache_config": self.cid,
                            "description": self.cfg["desc"], "source": self.cfg["source"],
                            "query_cache_param": self.cfg["query_cache"], "cache_param_where": self.cfg.get("cache_where", "body"), "model_refresh_key": self.cfg["refresh_key"],
                            "cube_settings_json": self.srv.settings, "node_pid": self.srv.pid})
            # ---- run 1: data load between two identical queries (same user)
            a = self._query("user_1")
            ref_a = self._ref("user_1")
            self.fx.load_n = getattr(self.fx, "load_n", 0) + 1      # unique across configs: loads accumulate
            self.fx.cache_load(self.adm, self.fx.load_n)
            t_load = gc.now_ms()
            b = self._query("user_1")                       # immediately after the INSERT
            gap = b["t0"] - t_load
            ref_b = self._ref("user_1")
            stale = b["table"] is not None and b["table"] == a["table"] and a["table"] != ref_b
            ok = b["table"] == ref_b
            ex = {"stale": stale, "pass": ok, "ms_after_load": gap, "first_equals_reference": a["table"] == ref_a}
            self._result("run1_pre", a, ref_a, stale=False, **{"pass": a["table"] == ref_a})
            r1 = self._result("run1", b, ref_b, **ex)
            if not ok:
                time.sleep(WAIT_S)
                c = self._query("user_1")
                r1["pass_after_wait"] = c["table"] == ref_b
                self._result("run1_after_wait", c, ref_b, stale=c["table"] == a["table"] and a["table"] != ref_b,
                             **{"pass": c["table"] == ref_b})
                if c["table"] != ref_b:        # stale-if-slow serves the old value while it renews in the background
                    time.sleep(3)
                    d = self._query("user_1")
                    r1["pass_after_wait_and_second_read"] = d["table"] == ref_b
                    self._result("run1_after_wait_2nd_read", d, ref_b, stale=d["table"] == a["table"] and a["table"] != ref_b,
                                 **{"pass": d["table"] == ref_b})
            # ---- run 2: user_1 then user_2
            u1 = self._query("user_1")
            ref1 = self._ref("user_1")
            u2 = self._query("user_2")
            ref2 = self._ref("user_2")
            self._result("run2_user_1", u1, ref1, stale=False, **{"pass": u1["table"] == ref1})
            self._result("run2", u2, ref2, stale=False,
                         **{"pass": None, "equals_user_1_rows": u2["table"] == u1["table"],
                            "equals_own_reference": u2["table"] == ref2,
                            "cache_key_differs": u1["cache_key"] != u2["cache_key"]})
            # ---- run 3: same user, same shape, two filter values
            v1, v2 = self.fx.cache["filt_vals"]
            f1 = self._query("user_1", v1)
            f2 = self._query("user_1", v2)
            ref_f1, ref_f2 = self._ref("user_1", v1), self._ref("user_1", v2)
            self._result("run3_a", f1, ref_f1, stale=False, filter_value=v1, **{"pass": f1["table"] == ref_f1})
            self._result("run3_b", f2, ref_f2, stale=False, filter_value=v2, **{"pass": f2["table"] == ref_f2})
            time.sleep(SETTLE_S)
        finally:
            self.srv.stop()
            self.reader.close()
            self.adm.close()
        self._finish()

    def _finish(self):
        """Close the statement windows and write the log. fg = inside the request; to_next = until the next request
        (so a background renewal after the response is counted too)."""
        stmts = self.srv.statements()
        recs = self.recs
        for i, rec in enumerate(recs):
            end = recs[i + 1]["t0"] if i + 1 < len(recs) else rec["t1"] + int(SETTLE_S * 1000)
            rec["fg"] = gc.count_by_tag([s for s in stmts if rec["t0"] <= s["ts"] <= rec["t1"]])
            rec["to_next"] = gc.count_by_tag([s for s in stmts if rec["t0"] <= s["ts"] < end])
        for o in self.out:
            rec = o.pop("_rec")
            o["statements_delta"] = {"in_request": rec["fg"], "until_next_request": rec["to_next"]}
            if o["run_id"] == "run2":
                o["pass"] = bool(o["equals_own_reference"] and not o["equals_user_1_rows"]
                                 and (rec["fg"].get("data", 0) >= 1 or o["cache_key_differs"]))
            self.log.write(o)
        self.log.write({"type": "statements_summary", "fixture": self.fx.name, "cache_config": self.cid,
                        "all_statements_by_tag": gc.count_by_tag(stmts),
                        "refresh_key_sql_examples": sorted({s["sql"] for s in stmts if s["tag"] == "refresh_key"})[:3]})


def main() -> int:
    gc.stdout_utf8()
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", nargs="*", default=["alpha", "beta"])
    ap.add_argument("--configs", nargs="*", default=list(CONFIGS))
    a = ap.parse_args()
    lock_conn = gc.acquire_lock_or_exit()
    log = gc.GateLog("o4a")
    log.write(MEASURE_DEF)
    fixtures = []
    results: list[dict] = []
    try:
        for name in a.fixtures:
            fx = FIXTURES[name]()
            fixtures.append(fx)
            fx.build()
            for cid in a.configs:
                print(f"[{fx.name}] {cid}: {CONFIGS[cid]['desc']}", flush=True)
                runner = Runner(fx, cid, CONFIGS[cid], log)
                try:
                    runner.run()
                except Exception as e:  # report and go on with the next config; nothing is swallowed silently
                    print(f"  ERROR {type(e).__name__}: {str(e)[:300]}", flush=True)
                    log.write({"type": "error", "fixture": fx.name, "cache_config": cid,
                               "error": f"{type(e).__name__}: {str(e)[:500]}"})
                    continue
                print(f"  cube settings: {json.dumps(runner.srv.settings)}", flush=True)
                results += runner.out
    finally:
        for fx in fixtures:
            try:
                fx.drop()
            except Exception as e:
                print(f"DROP FAILED for {fx.name}: {type(e).__name__}", flush=True)
        left = gc.leftover_databases()
        print(f"throw-away databases left by this run: {left or 'none'}", flush=True)
        lock_conn.close()
    report(results, log)
    return 0


def report(results: list[dict], log) -> None:
    by = {}
    for r in results:
        by.setdefault((r["fixture"], r["cache_config"]), {})[r["run_id"]] = r

    def pf(r):
        return "-" if r is None else ("PASS" if r["pass"] else "FAIL")

    def st(r):
        if r is None:
            return "-"
        d, u = r["statements_delta"]["in_request"], r["statements_delta"]["until_next_request"]
        return f"d{d.get('data', 0)}/rk{d.get('refresh_key', 0)} (to next d{u.get('data', 0)}/rk{u.get('refresh_key', 0)})"

    rows = []
    for (fx, cid), runs in sorted(by.items()):
        r1 = runs.get("run1")
        r1txt = pf(r1) + (" (stale)" if r1 and r1.get("stale") else "")
        if r1 and not r1["pass"]:
            r1txt += f"; after {WAIT_S}s: " + ("PASS" if r1.get("pass_after_wait") else "FAIL")
            if "pass_after_wait_and_second_read" in r1:
                r1txt += "; +3s 2nd read: " + ("PASS" if r1["pass_after_wait_and_second_read"] else "FAIL")
        r3 = [runs.get("run3_a"), runs.get("run3_b")]
        r3txt = "PASS" if all(x and x["pass"] for x in r3) else "FAIL"
        rows.append([fx, cid, r1txt, pf(runs.get("run2")), r3txt,
                     st(r1), st(runs.get("run2")), f"{st(r3[0])} {st(r3[1])}"])
    print("\n=== O4(a) cache isolation: PASS/FAIL per fixture x config x run ===")
    print(gc.pretty_table(["fixture", "config", "run1 data load", "run2 users", "run3 filters",
                           "stmts run1 (2nd query)", "stmts run2 (user_2)", "stmts run3 (a, b)"], rows))
    print("\nstatement notation: d = warehouse data statements, rk = refresh-key statements; inside the request "
          "window (and until the next request)")
    print("\n=== per-run detail ===")
    det = []
    for r in results:
        det.append([r["fixture"], r["cache_config"], r["run_id"], r["user"], r["rows"], r["reference_rows"],
                    r.get("stale"), "PASS" if r["pass"] else "FAIL",
                    r.get("ms_after_load", ""), st(r)])
    print(gc.pretty_table(["fixture", "cfg", "run", "user", "rows", "ref_rows", "stale", "pass", "ms_after_load",
                           "statements"], det))
    print(f"\nlog: {log.path}")


if __name__ == "__main__":
    raise SystemExit(main())
