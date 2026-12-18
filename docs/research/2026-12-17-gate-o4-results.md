# Gate G results: O4(a) Cube cache and O4(b) joins and drill-across

- **Date:** 17 Dec 2026. **Status:** reviewed by the owner on 18 Dec 2026. The decisions are in section 6.
- **Scope:** F-α and F-β only (synthetic, throw-away databases). The client Fabric leg of O4(b) is **PENDING Step 1b**.
- **Engine:** Cube Core 1.7.42 (`@cubejs-backend/server-core`), Postgres driver, Tesseract SQL planner (the 1.7.42 default). The legacy planner was also tried for drill-across.
- **Scripts:** `tests/gate_engine/gate_o4a_cache.py`, `tests/gate_engine/gate_o4b_drill_across.py` (shared code: `gate_common.py`, `gate_fixtures.py`, `cube_model.py`, `cube/server.js`).
- **Evidence runs (haiku):** `logs/gate_o4/o4a_c7729f4e.jsonl` (7 min 29 s) and `logs/gate_o4/o4b_3b93be28.jsonl` (36 s). Both exit 0. The logs are git-ignored. The first line of each log defines the measures.
- **Review (opus):** read-only review of the code, the Cube source and the logs. Its findings are in section 4.

## 1. Summary

| Gate item | F-α | F-β | Verdict |
|---|---|---|---|
| O4(a) run 1: repeat after a data load | PASS with C1 only | PASS with C1 only | **PASS with conditions** (section 2.3) |
| O4(a) run 2: user 1 then user 2 | PASS (all configs) | PASS (all configs) | PASS |
| O4(a) run 3: other filter values | PASS (all configs) | PASS (all configs) | PASS |
| O4(b) Part 1: one-to-many inside one view | PASS | PASS | PASS |
| O4(b) Part 2, native Cube drill-across | FAIL | FAIL | **NOT PROVEN** (section 3.2) |
| O4(b) Part 2, SQL wrapper (spec 7A.5 step 3): check 1 no fan-out | PASS | PASS | PASS |
| check 2 one-side keys kept | PASS | PASS | PASS |
| check 3 sides independent | PASS | PASS | PASS for filters and time range; NULL rule not tested |
| check 4 RLS in each branch (SEC-3) | PASS | PASS | PASS; the checker is weaker than SEC-3 |
| Client Fabric leg | — | — | **PENDING Step 1b** |

## 2. O4(a): Cube cache

### 2.1 Measures (defined before the run)
For each fixture × config × run: user, query, warehouse statements (data `d` and refresh-key `rk`, counted by a hook on every Postgres client `query()` in `cube/server.js`), rows, reference rows (hand-written SQL), stale (true/false), pass.

### 2.2 Cache settings used
All configs share this base (printed by `server.js` at start-up):
```
{"engine":"postgres","cacheAndQueueDriver":"memory",
 "orchestratorOptions":{"queryCacheOptions":{"queueOptions":{"concurrency":1}}},
 "scheduledRefreshTimer":false,
 "contextToAppId":"gate_<tenant_id>_<model_version>",
 "contextToOrchestratorId":"gate_<tenant_id>_<model_version>"}
```
| Config | Change from the base |
|---|---|
| C0 | none (the POC settings) |
| C1 | request body `cache: "no-cache"` (top level) |
| C1q | `cache: "no-cache"` inside the query JSON |
| C2 | request body `cache: "must-revalidate"` |
| C2q | `must-revalidate` inside the query JSON |
| C3 | every cube `refresh_key: {every: "1 second"}` |
| C4 | `refresh_key: {sql: SELECT COUNT(*) FROM <table>, every: "1 second"}` |
| C5 | `queryCacheOptions.refreshKeyRenewalThreshold: 1` |
| C6 | C4 + `must-revalidate` |

### 2.3 Results
| Config | Run 1 (data load) | Run 2 (users) | Run 3 (filters) | Statements, run 1 second query |
|---|---|---|---|---|
| C0 | FAIL: stale at about 0.3 s, still stale after 12 s, correct on the next read | PASS | PASS | d0 |
| **C1** | **PASS** | PASS | PASS | **d1** |
| C1q, C2, C2q, C3, C4, C5, C6 | FAIL (same pattern as C0) | PASS | PASS | d0 |

The same result on F-α and F-β. Run 2: user 2 always caused 1 new data statement and got their own rows. Run 3: each filter value caused 1 new data statement.

**Why the other configs serve old data (from the Cube source):**
- The default cache mode is stale-if-slow. Cube returns the cached value and renews in the background.
- `must-revalidate` still reads a cached refresh key (`query-orchestrator/.../QueryCache.js:148-159`, `skipRefreshKeyWaitForRenew: true`).
- The `cache` value inside the query JSON is reset by a second `normalizeQuery` call (`api-gateway/.../gateway.js:1083`, `query.js:342-352`). So C1q and C2q act like C0.
- `no-cache` sets `forceNoCache` (`QueryCache.js:109`), so every request runs a warehouse statement.

**Verdict: O4(a) PASS with conditions.** C1 meets SEC-5: "Cube's own result cache is off". The conditions are below, and Step 3b must build them:
1. **`no-cache` is per request.** Any call that leaves it out reads the cache and can be stale. Step 3b must force it in one place (the engine adapter or server middleware), and a test must prove that a call without the flag still gets fresh data.
2. **`no-cache` skips the read, not the write.** Cube still writes results to the cache (`QueryCache.js:681-689`). Requests that run at the same time with the same key share one in-flight query (`QueryQueue.js:154,165`). The gate ran requests one at a time, so this is not tested.
3. **Cross-tenant isolation is not tested.** The default `contextToOrchestratorId` is the constant `'STANDALONE'` (`server-core/.../server.js:131`), so by default the cache is shared across tenants. The gate sets it to tenant + model version. A cross-tenant test is needed in Step 3b.
4. **The gate's `tenantOf` falls back to a default tenant when the claim is missing.** It must refuse instead (fail closed) in Step 3b.

## 3. O4(b): joins and drill-across

### 3.1 Part 1: one-to-many inside one view
- F-α `view_a` (events_a + event_items_a): 8 rows. F-β `view_b` (flows_b + flow_lines_b): 22 rows. Both equal the reference exactly (Decimal).
- A naive one-to-many join gives different numbers, so a fan-out would show. **PASS.**

### 3.2 Part 2: native Cube drill-across
| Attempt | Tesseract | Legacy planner |
|---|---|---|
| N1/N2: two views in one query | error "Can't find join path" | error |
| N3: two fact cubes + the shared dimension cube, root measures only | **OK, equals the FULL JOIN reference** (F-α 9 rows, F-β 23 rows) | error |
| Child (one-to-many) measures on both sides | error "Can't find join path" | — |

**Verdict: NOT PROVEN.** Cube cannot query two views in one query. With cubes it works for root measures. The child-measure failure can come from our gate translator: `cube_model.py` gives a child cube no join back to its parent. So native drill-across with one-to-many on both sides is open. Spec 7A.5 step 3 (SQL wrapper) is used in Step 3c either way. The plan's stop rule applies: "If O4(b) Part 2 fails → the SQL wrapper path".

### 3.3 Part 2: SQL wrapper (spec 7A.5 step 3)
Each side is compiled by Cube on its own (`/cubejs-api/v1/sql`, its own RLS, filters and time range). The two statements become CTEs `a` and `b`. They are joined by a deterministic `FULL OUTER JOIN` on the key, and the result is compared with a hand-written aggregate-first reference.

| Check | F-α | F-β | Evidence |
|---|---|---|---|
| 1. No fan-out, one-to-many on both sides | PASS (9 rows) | PASS (23 rows) | equal to the reference |
| 2. One-side keys kept | PASS | PASS | F-β key 901: `b0 = NULL`; key 902: `a0 = NULL` (NULL, not 0) |
| 3. Sides independent | PASS | PASS | Side A has a filter and a time range, B has none (and the reverse). The other side's SQL has none of them, and the numbers equal the reference. A negative control flags a leak. `view_b`'s `channel_b is not null` stays on `view_b`. |
| 4. RLS inside each branch | PASS | PASS | sqlglot walk: every select that reads a governed table has the predicate in its top-level WHERE with the bound value. A negative control (WHERE removed) fails. |

**F-β branch SQL, user_1 (values inlined, shortened):**
```sql
-- Branch A (view_b)
WITH cte_0 AS (SELECT "flows_b".entity_key AS "view_b__entity_key", SUM("flows_b".amount_b) AS "flows_b__measure_d"
  FROM wh_b.flows_b AS "flows_b" LEFT JOIN wh_b.entities_b AS "entities_b" ON "flows_b".entity_key = "entities_b".entity_key
  WHERE ("entities_b".entity_label = 'entity_1') GROUP BY 1),
cte_1 AS (SELECT "flows_b".entity_key AS "view_b__entity_key", SUM("flow_lines_b".line_units) AS "flow_lines_b__measure_f"
  FROM wh_b.flows_b AS "flows_b" LEFT JOIN wh_b.entities_b AS "entities_b" ON ...
  LEFT JOIN wh_b.flow_lines_b AS "flow_lines_b" ON "flows_b".flow_id = "flow_lines_b".flow_id
  WHERE ("entities_b".entity_label = 'entity_1') GROUP BY 1)
SELECT ... FROM (keys of cte_0 UNION keys of cte_1) fk LEFT JOIN cte_0 ... LEFT JOIN cte_1 ...

-- Branch B (view_c + gate-only ledger_lines_b): the same shape; both CTEs have
WHERE ("entities_b".entity_label = 'entity_1') AND ("ledger_b".zone_b <> 'zone_3' OR "ledger_b".zone_b IS NULL)

-- Wrapper
WITH a AS (<A>), b AS (<B>)
SELECT COALESCE(a."view_b__entity_key", b."view_c__entity_key") AS k, a..., b...
FROM a FULL OUTER JOIN b
  ON (a."view_b__entity_key" IS NULL) = (b."view_c__entity_key" IS NULL)
 AND COALESCE(a."view_b__entity_key"::text, '') = COALESCE(b."view_c__entity_key"::text, '')
```
- Branch A carries only the grant. Branch B carries the grant and the ledger deny rule.
- Nothing from A is in B, and nothing from B is in A.
- Cube itself aggregates each measure in its own CTE before joining, so the fact tables are never joined row to row (L5).

## 4. Review findings (opus) still open

| # | Finding | Effect |
|---|---|---|
| R1 | Native drill-across result is translator-dependent (no reverse join on child cubes) | Native verdict NOT PROVEN; wrapper is used |
| R2 | `no-cache` per request; cache still written; concurrent requests not tested | O4(a) conditions 1–2 |
| R3 | Cross-tenant cache not tested; `tenantOf` falls back to a default tenant | O4(a) conditions 3–4 |
| R4 | Gate `queryRewrite` filters only when `policy_required` is set, and a filter for one view leaves another view in the same query unfiltered | Gate code only. Step 3b `rls.py` must fail closed per view. |
| R5 | Check-4 checker: grant matched by column name only (SEC-3 also needs the table alias); deny matched by substring; the negative control only removes the whole WHERE | The logged SQL is correct, but the checker would miss some regressions. Step 3b `sql_checks.py` must be strict. |
| R6 | Check 3 does not test NULL-rule independence | Open; covered by spec 14.3 tests in Step 3 |
| R7 | The NULL-key merge (NULL key of A matched with NULL key of B) uses the same rule in the wrapper and the reference | **Owner decision needed**: is the NULL-key group of A the same group as that of B? |
| R8 | The node process gets the full parent environment (including the admin DSN variable); it connects only with the read-only reader login | Gate code; Step 3b must pass an allowlisted environment |
| R9 | A node process can be left running if start-up fails | Gate code; no process was left in the evidence run |
| R10 | Each Cube side keeps `LIMIT 50000` inside its CTE; a side can be cut before stitching | Step 3c must detect truncation (7A.5 step 4) |
| R11 | Policies are on the grouping key, so O4(a) runs return 1 row | Low test power; a policy on a non-key column would be stronger |

## 5. Gate-only additions (throw-away databases only)
- **F-α:**
  - a made-up second fact `visits_a` with a one-to-many child `visit_notes_a`, and the gate view `view_g`;
  - two made-up segments (`only_a_seg`, `only_b_seg`);
  - extra event rows for the data load.
- **F-β:**
  - a made-up child `ledger_lines_b` on `view_c`, so that both sides are one-to-many;
  - entities 901 and 902 with one row on one side only.
- **Gate users:**
  - F-α: `user_1` sees `seg_name = segment_1`, `user_2` sees `segment_2`.
  - F-β: the grants are on `entities_b.entity_label`, and `role_b`'s deny rule is on `ledger_b.zone_b`.
- **Skipped:** non-SUM ratio metrics (`ratio_a`, `ratio_b`) are not translated by the gate model.

## 6. Owner decisions (18 Dec 2026; spec §16 amendment 7)
1. **O4(a): ACCEPTED as PASS** with `cache: "no-cache"` in the REST request body on every request. No Engine A fallback. These 5 conditions are mandatory Step 3b requirements with tests:
   - one choke point for the flag;
   - a concurrency test;
   - a cross-tenant isolation test;
   - a fail-closed `rls.py`;
   - a full SEC-3 AST checker.
2. **O4(b) Part 2:** Step 3c uses the SQL CTE wrapper path (spec 7A.5 step 3). Native Cube drill-across is not used in v1.
3. **R7, NULL keys:** they are MATCHED across views. Missing-side measures stay NULL (`keep_null`), and `HowMade.null_handling` discloses it.
4. **Stitch SQL form = Form C:** CTE `u` (`UNION ALL` of the sides) → CTE `stitched` (`GROUP BY` the shared keys).
   - Postgres 16 refuses a `FULL JOIN` on `IS NOT DISTINCT FROM`, and also on `= ... OR (both NULL)`.
   - Form C was tested with literal values on Postgres 16. It gives the same rows as the NULL-flag join for a single key, a composite key with partial NULLs, and missing sides.
   - Write `CAST(NULL AS <type>)` always. A column that is NULL in every branch becomes `text`, and `SUM` then fails.
5. **Client Fabric leg of O4(b): PENDING Step 1b.** It also verifies Form C on T-SQL.

**Note on the evidence script.** `gate_o4b_drill_across.py` is kept unchanged as the record of the evidence run. Its wrapper matches NULL keys with `COALESCE(k::text, '')` plus a NULL flag. That gives correct results, but it is not the product form. Step 3c builds Form C.
