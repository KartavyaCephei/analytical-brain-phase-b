# Phase B spec: the question flow (v1)

- **Date:** 17 Dec 2026
- **Status: FROZEN — Revision 3 (v1 baseline).** Revision 1: first draft. Revision 2: aggregate-first cross-view compare and accuracy rules. Revision 3: final patches, open items confirmed, frozen. The plan is `docs/plans/2026-12-17-phase-b-plan.md`. Any change after the freeze needs the owner's approval and a new revision number.
- **Sources:**
  - `docs/architecture/2026-12-16-phase-b-proposal.html` (flow B0–B15, S1–S5, F1–F5);
  - `docs/architecture/2026-12-16-phase-b-stack-choice.md`;
  - `docs/research/2026-12-16-engine-gate-results.md`;
  - the owner's decisions of 17 Dec;
  - the external reviews accepted by the owner.
- **Rule for this file:**
  - A "MUST" is locked. Only the owner can change it. Section 0 lists the items that are still open.
  - Section 0.1 (domain neutrality) applies to every other section.

---

## 0. Confirmed items and gates (revision 3)

| # | Item | Final state |
|---|---|---|
| O1 | Cross-view questions | **Resolved** by section 7A (aggregate-first compare in v1). Never revert to `cross_fact_math_v1_1`. |
| O2 | Clarify in parallel branches | **Confirmed:** method (a). `status = "clarify"` + a saved `clarify_state`; no `interrupt()` in parallel branches (section 7.3). |
| O3 | B4 lookup-tool limit | **Confirmed:** 3, +1 for each sub-question after the first, maximum 5 per turn. |
| O4(a) | Gate: Cube cache | Cube's own cache is off, or isolated across users, parameters and new data loads. **If O4(a) fails → fallback to Engine A** (L2). |
| O4(b) | Gate: joins and drill-across | **Part 1:** a one-to-many join inside one view matches the reference SQL (no fan-out). **Part 2:** Cube aggregate-first drill-across over two unjoined fact views with a shared dimension, against a hand-written `FULL OUTER JOIN` reference. Part 2 MUST verify all 4 checks: (1) no fan-out multiplication when one-to-many tables exist on both sides; (2) keys that match on one side only are kept (`FULL OUTER JOIN`, not `INNER JOIN`); (3) the filters, time ranges and NULL rules of each side are independent (nothing from View A leaks into View B); (4) the RLS predicate of each side is inside both pre-aggregated branches (SEC-3). If Part 2 fails, 7A.5 steps 3–4 (SQL wrapper / guarded Python merge) are used. |
| R1 | Non-additive ops | **Confirmed:** `sum` across non-additive measures → `non_additive_op`; `diff` / `pct_diff` of ratios are shown in pp. |
| R2 | Display-only follow-ups | **Confirmed:** re-rendered from S5; when the entry has expired, the query runs again (visible in the trace). |
| R3 | Nested `FilterGroup` | **Confirmed:** not in v1 → `complex_boolean_filter_v1_1`. |
| R4 | Number style | **Confirmed:** `babel_locale` (CLDR). |

**The O4(a) fallback has a cost.** Engine A cannot do share, rank or one-to-many joins (16 Dec gate). With the fallback, those features must be built in Engine A before they work, or they return `deferred_feature`. The owner decides this if O4(a) fails.

### 0.1 Domain neutrality (MUST, applies everywhere)
- No industry-specific or client-specific nouns, roles, currencies, place names, postal formats or domain wording in spec rules, LLM prompts, config defaults, error messages or tests.
- Examples and tests use only abstract placeholders:
  - views: `View A`, `View B`, `View C`;
  - members: `measure_a`, `measure_b`, `dim_x`, `dim_y`, `dim_shared`, `role_dim_1`, `role_dim_2`;
  - values and units: `segment_1`, `segment_2`, `unit_a`, `unit_b`, `code_2char`, `raw_code`;
  - locales: `locale_a`, `locale_b`.
- Dispatch logic works only on the **structure** of the request: views, dimensions, grains, units and operators. It never works on member names or wording.
- Tests run on **two structurally unrelated synthetic fixtures** (different view names, dimensions, calendars, units and locales; no real client terms).

---

## 1. Purpose and scope

### 1.1 Purpose
Phase B takes a user's question and returns a correct answer. Each answer has evidence, charts and the trace of how it was made. The answer comes from the client's warehouse, through the approved semantic model.

### 1.2 Test setup
- Phase A (onboarding) is built separately. Until it is ready, the owner gives the context by hand. We write it in the **same format that Phase A will publish** (Ossie YAML + the CEPHEI extension, section 4).
- **Development:**
  - This repo, local only; nothing is pushed.
  - The product code goes in its own package folder, `phase_b/`. `cephei/` (the POC) is a read-only reference.
  - Later, the Phase B code joins the onboarding repo.

### 1.3 In v1
| Kind | Example (placeholders) |
|---|---|
| One number, breakdown, trend | "`measure_a` by `dim_x` by month" |
| Compare: previous period, same period last year, two arbitrary periods | "`measure_a` in `period_a` vs `period_b`" |
| Segment vs segment in one view | "`measure_a` for `segment_1` vs `segment_2`, gap and ratio" |
| Cross-view compare, aggregate-first (section 7A) | "`measure_a` (View A) vs `measure_b` (View B) by month" |
| Top N / rank (aggregated), also inside a partition | "Top 5 `dim_x` by `measure_a` within each `dim_y`" |
| Share of total | "Each `dim_x`'s share of `measure_a`" |
| Filter on an aggregate (HAVING) | "`dim_x` with `measure_a` above 100000" |
| Why (root cause) | "Why did `measure_a` drop in `period_a`?" |
| Explain (definitions) | "What does `measure_a` mean?" |
| Catalog overview (from S1, 0 queries) | "What can I ask about?" |
| Distinct values (non-PII dimension, policy-filtered, hard `LIMIT`) | "Which `dim_x` values exist?" |
| Acknowledgment (0 queries; code-built reply) | "Thanks" |
| Broad overview (`default_kpis` of the view) | "How are we doing this quarter?" |
| Up to `max_sub_questions` independent questions in one message | "`measure_a` last quarter and top 5 `dim_x` by `measure_b`" |
| Follow-ups: change or remove filters, change grain, display scale, "table only" | "Now by month", "remove the `dim_x` filter" |

**Rule:** an IR with at least one measure, or a `distinct_values` request on one non-PII dimension, is in v1. A request for raw fact rows is `detail_list_v1_1`.

### 1.4 Not in v1: loud `not_covered`, with a reason code
| Reason code | When |
|---|---|
| `detail_list_v1_1` | Raw fact rows are asked for |
| `dependent_question_v1_1` | One result filters or feeds another ("share of the top 5 in the total") |
| `no_shared_dimension` | Row-level math across views is **explicitly** asked for, on dimensions that do not align. Case 3 is offered (section 7A) |
| `incompatible_grain` | The calendar types or time zones of the views cannot be aligned |
| `cannot_prorate_grain` | A finer grain is explicitly asked for on a view with a coarser grain |
| `unit_mismatch` | `diff`, `abs_diff`, `pct_diff` or `sum` across different units or currencies |
| `non_additive_op` (R1) | `sum` across sides when a measure is non-additive |
| `custom_cross_fact_formula_v1_1` | A formula outside the closed operator set |
| `cross_fact_truncated_v1_1` | A non-SQL merge would be needed while a side is truncated |
| `complex_boolean_filter_v1_1` | OR across columns: `(pred on dim_x) OR (pred on dim_y)` (R3) |
| `anti_join_v1_1` | Entities with no activity that are not in the fact view |
| `two_stage_agg_v1_1` | An aggregate over grouped totals, or a count of entities that pass a HAVING threshold |
| `bucket_or_cohort_v1_1` | Dynamic numeric bands (`CASE WHEN`), retention cohorts |
| `row_level_fact_filter_v1_1` | A filter on a line-level numeric fact column that is not marked `row_filterable` in S1 |
| `date_diff_not_modeled` | Duration between two date columns that is not a measure in S1 |
| `forecast_not_supported` | Forecasts |
| `action_not_supported` | Actions (send, export, schedule) |
| `language_not_supported` | The question is not in English |
| `deferred_feature` | A contract feature that is in the schema but not built (section 4.4); the detail names the field |
| `no_matching_member` | Nothing in the allowed model matches, and the view has no `default_kpis` |

These cases are never guessed or approximated.

---

## 2. Locked owner decisions (17 Dec 2026)

| # | Decision |
|---|---|
| L1 | **English only in v1.** Locale, calendar, units, users and dialect stay generic. |
| L2 | **Engine B:** Cube Core + the custom Fabric driver, behind a `SemanticEngine` interface. **Fallback:** if gate O4(a) fails, Engine A (our Ibis compiler) behind the same interface; the cost is in section 0. |
| L3 | All review fixes are approved. |
| L4 | The `explain` route is in v1. |
| L5 | **Cross-view questions are in v1, aggregate-first** (section 7A). Each view is aggregated on its own (its own RLS, time filter, default filters and NULL policy) and then compared with a closed set of operators. Raw fact tables are never joined row to row. |
| L6 | **LLM adapter.** The `LLM` interface is provider-agnostic: structured output + bounded tool calls. **v1 build-and-test adapter:** the Claude Agent SDK (`llm_adapter = "claude_agent_sdk_test"`). **Production adapters (documented):** Adapter 1, the direct Anthropic SDK; Adapter 2, OpenAI-compatible / self-hosted. **Required guardrails for `claude_agent_sdk_test`:** (1) **all** built-in Claude Code tools are off: no shell, no file read/write/edit, no grep/glob, no web. So untrusted warehouse strings (SEC-13) can never cause side effects or read `tenants/` or secrets. (2) Only the spec's read-only tools are exposed: B4 `get_metric`, `get_dimension_values`, `search_catalog` (within O3); B11 `compare_periods`, `slice_by_dimension`, `decompose_metric` (within section 6). Every output is validated with Pydantic, and every call has a hard wall-clock timeout. (3) `llm_adapter` is recorded on every trace and every section 13 measure row, so the SDK's extra tokens and time are kept apart from the direct-API numbers. |
| L7 | **NULL rule:** the product default is `null_policy = include`. "Not equal" and "not in" keep the rows with no value. An optional override exists for each measure (S1) and each filter (IR). B14 always shows the NULL handling that was applied. |
| L8 | **Contract fields:** every field is in the S1 schema now (optional, with defaults). v1 builds the light items. The other items are refused loudly (section 4.4). |
| L9 | **Several roles:** the row grants of all roles are joined with OR, inside parentheses: `AND (g1 OR g2)`. Deny rules and column blocks are added with AND. Zero grant roles → refused. |
| L10 | **Ties in Top N:** the default is `RANK` (`rank_mode`). B14 says so when ties give more than N rows. |
| L11 | **Share denominator:** the default is `filtered` (`share_scope`). B14 always says which one was used. See SEC-9. |
| L12 | **Period-to-date compare:** the default is `same_elapsed_days` (`compare_mode`). Month ends are clamped. B14 shows the exact compared ranges. |
| L13 | **Why-loop limits:** section 6. When a limit is reached, the result is `partial: true`. |
| L14 | **B4 lookup tools:** `get_metric`, `get_dimension_values`, `search_catalog`. Read-only and bounded (O3). |
| L15 | **Embedding model:** one model for the whole platform: `bge-small`, 384 dimensions. |
| L16 | **Several questions in one message (confirmed, `max_sub_questions = 3`):** up to `max_sub_questions` independent questions run in parallel. Dependent questions get `not_covered`. Extra questions go to `overflow_clauses`. |
| L17 | **Detail lists:** v1.1. Distinct values of one dimension are in v1 (section 1.3). |

**Replaced instructions (do not reuse):**
- "1 question = 1 IR = 1 chart = 2–4 sentences".
- `max_answer_blocks_per_turn = 4`.
- `unanswered_clauses` deferral.
- 600 / 250 narrative tokens.
- A language detector; per-tenant embeddings.
- `cross_fact_math_v1_1`; "side by side only" for cross-view questions.
- `number_style` (R4).

---

## 3. The flow

### 3.1 Steps
| Step | Who | What it does |
|---|---|---|
| B0 Ask | Code | Verifies the signed token → `UserContext`. No bypass (SEC-6). Refusals are logged in `security_audit`. |
| B1 Load | Code | Tenant settings, published `model_version`, user policies, `policy_hash`, the S4 session. |
| B2 Normalize | Code | Unicode NFKC and whitespace. Keeps the full question. Takes out whole code tokens (a digit or a separator inside the token, for example `raw_code`). No n-gram chopping, no `[a-z0-9]` stripping, no date parsing. Non-English → `language_not_supported` (a deterministic script check). |
| B3 Retrieve | Code | Section 5. |
| B4 Plan | LLM (1 call + bounded tool turns) | `PlanOutput` (section 8.2). Maps half-year aliases (`H1`, `H2`) to explicit 2-quarter ranges. Resolves `FY<YY>` by `fiscal_year_label`. |
| B5 Clarify | Code + UI | Per card, through `clarify_state` (section 7.3). Also used when a value matches 2 or more role-playing dimensions (`role_dim_1`, `role_dim_2`) and none is marked primary, or when an open current period may mean the earlier year. |
| B6 Resolve | Code | Exact dates (tenant calendar, time zone precedence, compare mode, `fiscal_year_label`); values from S2 or a live lookup. On resume, checks `model_version` and `policy_hash` again. |
| B7 Validate | Code | Members; additivity; deferred features; unit and currency guards; PII; RLS predicates (L9) for **each side** of a compare (SEC-14); cross-view dispatch (section 7A); cost. |
| B8 Compile | Cube | IR → SQL. Cross-view stitching (section 7A.5). The model is read in memory from S1. |
| B9 Guard + run | Code (gateway) | sqlglot AST check (read-only); allowlist; parameters; S5 cache; timeouts; statement limits; audit. |
| B10 Shape | Code | Shape; derived metrics with sign rules (section 12.3); share before Top N; time-bucket gap fill; partial-period flags; SQL grand total when truncated; visual specs. |
| B11 Why loop | LLM + fixed tools | Section 6. |
| B12 Narrate | LLM (1 call per card) | Section 9. |
| B13 Check | Code | Section 9.3. |
| B14 Answer | Code | `TurnResponse` (section 8.6). Writes the turn to S4, including empty turns. |
| B15 Trace | Code | Spans turn → sub_question → run. Masked export (SEC-7). |

### 3.2 Stores
| Store | Content |
|---|---|
| S1 | Published model versions: Ossie YAML + CEPHEI extension. Immutable; one manifest per tenant per version. |
| S2 | Value index: non-PII dimensions with `lookup_mode: indexed`, policy-tagged. |
| S3 | Approved questions: plans before RLS + `as_of_date` + replay profile + status (`active \| retired`). |
| S4 | Session turns: the plans and IRs of each card (never rows), including empty turns. |
| S5 | Result cache, exact key (SEC-4). Also the source for display-only follow-ups (R2). |

**Other tables in the same schema:**
| Table | Content |
|---|---|
| `clarify_state` | Paused cards (section 7.3) |
| `security_audit` | Auth refusals, policy denials, gateway refusals, clarify-resume mismatches (SEC-8) |
| `trace_turn`, `trace_span` | B15 traces (turn → sub_question → run) |
| `gateway_audit` | Every warehouse statement + its parameters (SEC-4) |
| `deletion_log` | One row for each tenant deletion: tenant id hash, time, tables cleared, row counts. **No client data.** It is kept after deletion and is the only table that `delete_tenant` does not clear. |

All tables live in the Postgres schema `phase_b`, with `FORCE ROW LEVEL SECURITY` on `tenant_id`. The exception is `deletion_log`, which holds no client data; it is readable only by the owner role. The runtime role is `phase_b_app` (SEC-2).

### 3.3 Offline loop
| Step | What it does |
|---|---|
| F1 Verdict | One verdict for each card (section 13), plus an optional rating for the whole turn. |
| F2 Candidate | A `correct` card becomes an S3 candidate: its plans before RLS + `as_of_date`. |
| F3 Review | The owner or a tenant admin approves it. |
| F4 Replay | Versions N and N+1 run side by side at the same `as_of_date` and moment. The test policy profile and the baseline snapshot are recorded. |
| F5 Publish | Blocked on a regression, unless the owner overrides it (the override is logged). |

---

## 4. S1 contract: Ossie + CEPHEI extension

### 4.1 Ossie pin
- Repo `apache/ossie`, commit `58d5494974bebbba685448cdb0fdad13911ec03c` (16 Dec 2026).
- `core-spec/spec.yaml`, `version: 0.3.0.dev0` (draft, no release).
- Schema file: `core-spec/ossie-schema.json`. The loader refuses any other version.
- Our extension goes in `nonportable_extensions` with `vendor_name: CEPHEI`, at model, dataset, field and metric level.

### 4.2 Identifiers
```python
class Ident(BaseModel):
    parts: list[str] = Field(min_length=1, max_length=3)   # [table] | [schema, table] | [catalog, schema, table]
    # Exact case as in the warehouse; quoted by the dialect; never assume a default schema or case-insensitivity.
```
`grain_keys: list[str]` is a list, so composite keys work.

### 4.3 CEPHEI extension (Pydantic)
```python
class LocaleConfig(BaseModel):
    babel_locale: str = "en_US"             # CLDR locale; Babel gives separators and grouping (R4)
    decimal_places: int = 2
    null_display_label: str = "(no value)"
    remainder_label: str = "Others"         # Top-N share remainder row
    currency_symbol: str | None = None
    currency_placement: Literal["prefix", "suffix"] = "prefix"
    negative_format: Literal["minus", "parentheses"] = "minus"
    compact_scales: list[tuple[float, str]] = [(1e3, "K"), (1e6, "M"), (1e9, "B")]
    # Other locales set their own list in tenant config (locale_a, locale_b); code holds no other list.

class CalendarConfig(BaseModel):
    type: Literal["gregorian", "fiscal_month", "4-4-5", "4-5-4", "5-4-4"] = "gregorian"
    fiscal_year_start_month: int = 1        # 1..12, for fiscal_month
    fiscal_year_label: Literal["end_year", "start_year"] = "end_year"
    week_start: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] = "mon"
    timezone: str = "UTC"                   # IANA

class WarehousePolicy(BaseModel):
    load_windows: list[str] = []
    max_bytes_scanned: int | None = None
    loader_query_budget: int = 200
    loader_sampling: bool = False           # sampled checks -> item flagged skipped_unverified
    statement_timeout_seconds: int = 10

class RowGrant(BaseModel):
    role: str
    dataset: Ident
    column: str
    op: Literal["eq", "in", "neq", "not_in", "gte", "lte", "between"]
    value_source: Literal["literal", "user_attribute", "entitlement_table"]
    values: list[str] = []
    attribute: str | None = None
    entitlement: Ident | None = None        # v1: refused (section 4.4)

class Role(BaseModel):
    name: str
    access_scope: Literal["grants", "all_rows"] = "grants"   # all_rows only when explicit
    allowed_views: list[str] | None = None # None = all views; else only these (filtered in B3 and B7)
    can_view_sql: bool = False             # gates HowMade.sql
    deny_rules: list[RowGrant] = []        # ANDed
    column_blocks: list[str] = []          # member ids refused for this role
    column_masks: list[str] = []           # v1: refused (section 4.4)

class TenantExt(BaseModel):
    locale: LocaleConfig
    calendar: CalendarConfig
    warehouse_policy: WarehousePolicy
    min_group_size: int = 1                 # v1 refuses > 1
    default_view: str | None = None         # for broad questions with no named view
    stale_after_hours: int = 48             # drives HowMade.stale
    roles: list[Role]
    row_grants: list[RowGrant]

class DatasetExt(BaseModel):
    ident: Ident
    grain_keys: list[str]                   # required when the dataset carries a measure
    freshness_source: Literal["metadata", "column_max", "none"] = "none"
    freshness_column: str | None = None
    stale_after_hours: int | None = None    # overrides the tenant value
    row_policy_governed: bool = False       # set by the loader

class FieldExt(BaseModel):                  # any physical column
    row_filterable: bool = False            # line-level numeric fact column usable in WHERE

class MeasureExt(BaseModel):
    additivity: Literal["additive", "semi_additive", "non_additive"]
    semi_additive_rule: Literal["last", "first", "avg", "latest_snapshot"] | None = None
    null_policy: Literal["include", "exclude"] | None = None
    unit: str | None = None
    unit_column: str | None = None
    currency_column: str | None = None
    ratio: tuple[str, str] | None = None    # weighted ratio SUM(num)/SUM(den)
    change_unit: Literal["pct", "pp", "bps"] = "pct"
    negative_baseline_mode: Literal["suppress", "abs_denominator"] = "suppress"   # section 12.3
    higher_is_better: bool | None = None
    format: str | None = None
    drivers: list[str] = []                 # member ids for B11, incl. paired components
    benchmarks: list[str] = []

class DimensionExt(BaseModel):
    pii: Literal["allow", "mask", "hide"] = "allow"
    lookup_mode: Literal["indexed", "live"] = "indexed"
    cardinality_cap: int = 50000            # above it, the loader forces live
    dirty_value_map: dict[str, list[str]] = {}   # canonical -> raw values
    shared_dimension_id: str | None = None  # same id in two views = same meaning
    allow_short_codes: bool = False         # curated 2-char exact matches in S2
    display_format: Literal["auto", "raw_id"] = "auto"   # raw_id: no separators, keep leading zeros
    is_primary_role: bool = False           # role-playing tie-break for B5

class TimeDimExt(BaseModel):
    grain: Literal["day", "week", "month", "quarter", "year"] = "day"   # finest grain stored
    # The default time dimension is set only in ViewExt.default_time_dim (single source of truth).

class DefaultFilter(BaseModel):
    filter: "Filter"                        # section 8.3
    overridable: bool

class ViewExt(BaseModel):                   # one view = one business line
    default_time_dim: str
    alternate_time_dims: list[str] = []     # role-playing dates
    default_filters: list[DefaultFilter] = []
    default_time_range: "TimeRange | None" = None   # None -> all_time (stated in HowMade)
    default_kpis: list[str] = []            # curated KPI pack for broad questions
    timezone: str | None = None             # precedence: query > view > user > tenant
```

### 4.4 v1 build split
| Field | v1 |
|---|---|
| `grain_keys[]`, `null_display_label`, `remainder_label`, `compact_scales[]`, `default_time_dim`, `alternate_time_dims`, `dirty_value_map`, `lookup_mode` + `cardinality_cap`, `allow_short_codes`, `display_format`, `is_primary_role`, `default_kpis`, `default_view`, `fiscal_year_label`, `row_filterable` | **Built** |
| `null_policy` override, `rank_mode`, `share_scope`, `compare_mode`, `week_start`, `fiscal_month` calendar, time zone precedence, `default_filters` + `overridable`, `shared_dimension_id`, `ratio`, `change_unit`, `semi_additive_rule: last \| latest_snapshot` | **Built** |
| `currency_column` / `unit_column` | **Guard only:** a sum across currencies or units is refused (`unit_mismatch`). No conversion. |
| Calendars `4-4-5`, `4-5-4`, `5-4-4` | Refused (`deferred_feature:retail_calendar`) |
| `min_group_size > 1` | Refused (`deferred_feature:k_anonymity`) |
| `value_source: entitlement_table`, `column_masks` | Refused (`deferred_feature:entitlement_rls`, `deferred_feature:column_mask`) |
| `semi_additive_rule: first \| avg` | Refused when used (`deferred_feature:semi_additive_<rule>`) |
| `DimensionExt.pii = "mask"` | Refused by the loader (`deferred_feature`, detail `pii_mask`). Never treated as `hide` or `allow`. `hide` and `allow` are built. |
| `WarehousePolicy.load_windows` | **Built:** the gateway refuses statements inside a window (reuses the POC gateway rule). |
| `WarehousePolicy.max_bytes_scanned` | Schema only. A non-empty value is refused by the loader (`deferred_feature`, detail `max_bytes_scanned`). |
| `Role.allowed_views`, `Role.can_view_sql`, `stale_after_hours`, `negative_baseline_mode`, `default_time_range` | **Built** |

"Refused" means a clear error with the field name. Never a silent default.

### 4.5 Loader checks (S1 publish)
All checks run through the gateway, within `loader_query_budget`. With sampling, the item is marked `skipped_unverified` and shown to the owner.
1. Every member resolves to a real column.
2. Every `grain_keys` set is unique.
3. Every join is checked: value overlap and fan-out.
4. Every measure runs.
5. Every `shared_dimension_id` has the same type in every view that uses it.
6. Every deferred field is refused.
7. `row_policy_governed` is set for every dataset that a `row_grants` entry **or** a `Role.deny_rules` entry touches.
8. Every `default_kpis` entry is a measure of its view.

### 4.6 Hand-filled context path
1. The owner gives the context in any form.
2. I write `tenants/<tenant>/model.yaml`. The folder `tenants/` is git-ignored **before** the first file is written.
3. The loader validates the file.
4. It is published as version N.

No client fact goes into code, prompts, config defaults, tests or git (section 0.1).

### 4.7 What Phase A must provide
- Calendar: fiscal start, `fiscal_year_label`, week start, time zone.
- Locale.
- Roles, grants and deny rules.
- Freshness source for each table.
- Views, `shared_dimension_id`, `default_kpis`.
- `grain_keys`.
- `row_filterable` fields.
- Primary role-playing dimensions.
- The pinned Ossie version.

Phase A publishes **only** the Ossie file. Phase B builds its own indexes from each published version.

---

## 5. Retrieval (B3) and S2

### 5.1 Embeddings
- `embedding_model = "bge-small"` and `embedding_dim = 384` are platform settings.
- The index metadata records both. Startup fails when they do not match.
- Future path: one physical table for each `(model, dim)` pair.

### 5.2 Order of work (MUST)
1. **Policy first, in the SQL `WHERE` clause:** `tenant_id`, `model_version`, and the views and members the user may see. This happens before any scoring, reranking or hop.
2. **Three searches on the full normalized question:**
   - (a) vector search (cosine) on member cards;
   - (b) Postgres full-text with the terms joined by OR (`to_tsquery` with `|`), over the `english` config + `unaccent`, plus a `simple` config column for non-ASCII names and codes. The card text is name + label + synonyms + description + view.
     - **Sanitizing (MUST):** each term is first reduced to lexemes by `to_tsvector` / `plainto_tsquery` per term. Every `tsquery` operator character (`& | ! ( ) : * < > '` and `\`) is removed from user input before the OR query is built. Codes with separators (for example `raw_code`) are matched by step 4, not by full-text.
     - A question with no usable lexeme skips (b). It never raises an error.
   - (c) exact, case-insensitive match on names and synonyms.
3. RRF fusion (k = 60). **RRF only orders the results. It is never a threshold.**
4. **S2 value scan:** exact, longest match first, on word boundaries. A value must have length ≥ 3, except values of a dimension with `allow_short_codes = true`: they may have length 2, with an exact case-sensitive match, on word boundaries, never a stop word. The scan covers the policy-allowed `indexed` values and the B2 code tokens. It runs in an in-memory matcher for each tenant and version. **No fuzzy pass in B3.** `pg_trgm` is used only in the B4 tool `get_dimension_values(dimension, search_term)`.
5. Approved questions: vector search on S3, filtered by policy. Up to 3 examples. An example whose literal values the user may not see is dropped (SEC-10).
6. One hop, only along join keys and the default dimensions and time dimensions of the chosen views.
7. **Small catalog:** at or below `small_catalog_max_members` (config, measured after the policy filter), send the whole allowed catalog.
8. **Not covered:** a threshold on the raw cosine score (`not_covered_min_cosine`, config, measured on both fixtures). It is skipped while a session IR is active. **It is also skipped when the small-catalog rule (step 7) applies.** Then B4 sees the whole allowed catalog and decides `not_covered` itself. If no member matches but `default_view.default_kpis` exists and the question is a broad overview, B4 uses the KPI pack.

### 5.3 S2 isolation (MUST)
- Any dimension on a dataset with `row_policy_governed = true` is **policy-scoped**.
- A policy-scoped dimension uses policy-tagged S2 entries, or a live lookup through the engine with the user's RLS, `live_lookup_limit = 50` and `live_lookup_timeout_seconds = 5`.
- Above `cardinality_cap`, the dimension is `live`.
- **Non-equality grants:** on a dataset governed by a grant or deny rule with `neq`, `not_in`, `gte`, `lte` or `between`, every policy-scoped dimension uses the `live` lookup in v1. Only `eq` / `in` grants use policy-tagged S2 entries.
- PII dimensions are never in S2 and never in `distinct_values`.

---

## 6. Why loop (B11)
- **Fixed tools:**
  - `compare_periods`;
  - `slice_by_dimension`: ranks the slices by `ABS(delta)`, so movements that cancel each other are not hidden behind a flat total;
  - `decompose_metric`: uses `drivers` and checks paired components (for example a quantity measure and a rate measure) when both are listed. With no driver tree, it returns `"no driver tree defined"`, and B11 falls back to `slice_by_dimension`.
- Each step is a normal IR through B6 → B10. Every number comes from the engine.
- **Limits (config):**
  - `max_tool_steps = 6`;
  - `max_llm_calls = 8`;
  - `max_tokens = 30000` (input + output);
  - `max_wall_clock_seconds = 45`;
  - `per_query_timeout_seconds = 10`. The timeout used is `min(per_query_timeout_seconds, tenant.warehouse_policy.statement_timeout_seconds)`.
- When a limit is reached, the findings so far are returned with `partial: true`. This includes `max_total_warehouse_statements_per_turn` reached inside B11: the card gets `partial: true`, not an error.
- An empty or error observation goes back to B11. It never aborts to B14 and never calls B5.
- `query_plans[0]` is required for `route = "why"`: the baseline. With no baseline, the card returns `clarify` with the options previous period / same period last year / target.
- `max_why_sub_questions = 1` per message. An extra why clause goes to `overflow_clauses` with the note "ask this why question separately".

---

## 7. Multi-question fan-out (Turn → AnswerCard[] → QueryRun[])

### 7.1 Model
- A **turn** is one message with 1..`max_sub_questions` sub-questions. Each sub-question is one **AnswerCard**, with 0..`max_planned_queries_per_card` **QueryRuns**.
- Independent sub-questions run in parallel. Dependent sub-questions get `not_covered`.
- B14 always returns `answers: list[AnswerCard]`, even when the list has only one card.

### 7.2 Limits (config; no numbers in code)
| Key | Default |
|---|---|
| `max_sub_questions` | 3 |
| `max_why_sub_questions` | 1 |
| `max_planned_queries_per_card` | 4 (also the maximum number of sides in a compare) |
| `max_total_warehouse_statements_per_turn` | 12 (real statements; a compare = 2; includes RCA, grand totals, scalar totals, diagnostics) |
| `max_parallel_warehouse_statements` | 3 |
| `max_lookup_tool_calls` | 3 + 1 for each sub-question after the first, maximum 5 |
| `max_kpi_cards_per_card` | 4 |
| `max_charts_per_card` | 3 |
| `max_charts_per_turn` | 6 |
| `max_narrative_tokens_per_card` | 180 |
| `max_why_narrative_tokens` | 250 |
| `max_synthesis_tokens` | 80 |
| `distinct_values_limit` | 100 |

Extra independent clauses go to `overflow_clauses`. **No clause is ever dropped silently.**

### 7.3 LangGraph invariants (MUST)
1. **Non-blocking clarify (O2):**
   - No `interrupt()` inside a `Send` branch.
   - A card returns `status = "clarify"` and writes `clarify_state` (`turn_id`, `sub_question_id`, paused IR, options as IR patches, `model_version`, `policy_hash`, expiry). B14 returns the finished cards at once.
   - **On resume, the `clarify_state` must match** the current `tenant_id` **and** `user_id`, plus `model_version` and `policy_hash`.
     - A `tenant_id` or `user_id` mismatch is refused and logged to `security_audit`.
     - A `model_version` or `policy_hash` mismatch restarts the card from B2.
   - A picked option runs only that card through B6 → B13.
   - A free-text answer runs B2 → B3 → B4 with the paused context.
2. **Warehouse limits:** the gateway counts every statement for each `turn_id` and refuses any statement above the limit. The Cube driver pool size = `max_parallel_warehouse_statements`. A shared `asyncio.Semaphore` in B9 also limits the Python side.
3. **Idempotent fan-in:** the results are merged into dicts keyed by `sub_question_id` / `run_id`, sorted by planned index. Never use `operator.add`.

### 7.4 Isolation (MUST)
`clarify`, `empty`, `error`, `policy_denied`, `schema_drift` or `not_covered` on one card or run never blocks, stalls or aborts a sibling.

### 7.5 Follow-ups (S4)
- S4 stores all plans and IRs of each turn, including empty turns, so a follow-up that widens a filter works.
- A follow-up can add, remove or replace filters, change the grain, set `display_scale_override` (only to an entry of the tenant's `compact_scales`), or ask for "table only".
- A display-only change re-renders from S5 (R2).
- **Active data cards:**
  - They come from the most recent turn **with data cards** in the active session.
  - Turns in between with only `explain`, `catalog_overview`, `distinct_values` or `acknowledge` are skipped.
  - When the session has expired (`session_ttl_minutes`, config) or there is no such turn, the follow-up is treated as a new question. If it cannot stand alone, B5 asks for the full question.
- With exactly 1 active data card, a follow-up changes that card. With 2 or more, B5 asks which card to continue.

### 7.6 LLM calls per turn
1 (B4) + lookup turns (maximum 5) + 1 per card (B12; none for `empty`, `catalog_overview`, `distinct_values`, acknowledgment) + 0 or 1 (summary) + B11 (maximum 8). All calls are logged.

---

## 7A. Cross-view and segment compare, aggregate-first (L5)

### 7A.1 Principle (MUST)
- Each side is aggregated on its own, with its own RLS, time filter, default filters and NULL policy.
- Raw fact tables are never joined row to row.
- Authorization is checked for **each side**. If any side is denied, that side is refused loudly, and no diff, ratio or sum is computed (SEC-14).

### 7A.2 Closed operator set
| Op | Formula | Unit rule |
|---|---|---|
| `diff` | `a - b` | Same unit or currency, else `unit_mismatch` |
| `abs_diff` | `\|a - b\|` | Same unit, else `unit_mismatch` |
| `pct_diff` | `(a - b) / NULLIF(b, 0)` | Same unit, else `unit_mismatch`; sign rules in 12.3 |
| `ratio` | `a / NULLIF(b, 0)` | Any units: a compound unit `unit_a / unit_b`; with the same unit, a percentage |
| `sum` | `a + b` | Same unit, else `unit_mismatch`; both measures additive, else `non_additive_op` (R1) |

`b` is the side at `baseline_side_index`. Any other formula → `custom_cross_fact_formula_v1_1`.

### 7A.3 Dispatch on structure (2..`max_planned_queries_per_card` sides)
1. **Case 1: no grouping on any side.** One ungrouped scalar run for each view. The scalar results are compared in B10, or with a 1×1 SQL `CROSS JOIN`. `shared_dimension_id` is not required.
2. **Case 2: aligned grouping.** Every grouping dimension has the same `shared_dimension_id` on every side, and the calendars and time zones are compatible.
   - Same time grain: aggregate each side to the shared keys and stitch with a `FULL OUTER JOIN` on `COALESCE(...)` keys. Keys that match on one side only are kept.
   - Different grains (for example day vs month) with the same calendar and time zone, and the user did not ask for the finer grain: roll the finer side **up** to the common grain and disclose it in `HowMade`. If the finer grain is explicitly asked for → `cannot_prorate_grain`. Values are never prorated down.
   - Incompatible calendar types or time zones → `incompatible_grain`.
   - `missing_key_policy: keep_null | zero_fill`. The default is `keep_null`, disclosed in `HowMade`. A missing side never silently becomes 0, and there is never a fake division by zero.
3. **Case 3: unaligned grouping, and no row-level math asked for.** The card is not refused.
   - A separate breakdown run and visual for each view.
   - The requested ops are computed **only on each view's engine-computed ungrouped total**: the SQL `grand_total` when it exists, otherwise one ungrouped scalar query, which counts toward the statement limit.
   - Rows are never summed in Python. That is unsafe on truncated results and wrong for non-additive measures and `COUNT(DISTINCT)`.
4. **Case 4: row-level math explicitly asked for on unaligned dimensions.** Only that combination is refused with `no_shared_dimension`. The card explains why the rows cannot align and offers Case 3.

### 7A.4 Same-view compares
- **Segment vs segment:** `Compare(filter_left, filter_right)` on one view, for example `segment_1` vs `segment_2`, with the ops of 7A.2.
- **Arbitrary periods:** `Compare(kind="arbitrary_periods", period_a, period_b)` on one view.
- Both use the same aggregate-first pattern.

### 7A.5 Execution order (B8; gate O4b)
1. Gate O4(b) checks: (1) a one-to-many join inside one view, and (2) Cube aggregate-first drill-across over two unjoined fact views with a shared dimension, both against hand-written `FULL OUTER JOIN` reference SQL.
2. If Cube does drill-across natively without fan-out, B8 uses it.
3. If Cube cannot do a pair, B8 wraps the engine-compiled CTEs in a deterministic SQL `FULL OUTER JOIN`. SEC-1 (read-only AST) and SEC-3 (policy predicate in every CTE) still apply.
4. If SQL stitching is not available, a B10 Python merge is allowed **only when `truncated == False` on every side**. Otherwise → `cross_fact_truncated_v1_1`.
5. `order_by` and `rank` on derived ops (`diff`, `pct_diff`, `ratio`) are allowed only when the sides are stitched in SQL.

---

## 8. Pydantic I/O contracts

### 8.1 UserContext
```python
class UserContext(BaseModel):
    tenant_id: str
    user_id: str
    roles: list[str]                       # zero grant roles -> refused (fail closed)
    attributes: dict[str, list[str]] = {}
    timezone: str | None = None            # IANA
    policy_hash: str | None = None         # None when B0 emits it; B1 attaches it; required before B3
```

### 8.2 B4 output
```python
NotCoveredReason = Literal[
    "detail_list_v1_1", "dependent_question_v1_1", "no_shared_dimension", "incompatible_grain",
    "cannot_prorate_grain", "unit_mismatch", "non_additive_op", "custom_cross_fact_formula_v1_1",
    "cross_fact_truncated_v1_1", "complex_boolean_filter_v1_1", "anti_join_v1_1", "two_stage_agg_v1_1",
    "bucket_or_cohort_v1_1", "row_level_fact_filter_v1_1", "date_diff_not_modeled",
    "forecast_not_supported", "action_not_supported", "language_not_supported", "deferred_feature",
    "no_matching_member"]

Route = Literal["data", "why", "explain", "catalog_overview", "distinct_values", "acknowledge",
                "clarify", "not_covered"]

class ClarifyOption(BaseModel):
    label: str
    ir_patch: dict                         # JSON-merge patch applied by code

class CrossFactCombine(BaseModel):         # when len(query_plans) >= 2 and the sides are compared
    side_indices: list[int]                # 2..max_planned_queries_per_card
    shared_dimensions: list[str] = []      # shared_dimension_id list; [] for Case 1 and Case 3
    ops: list[Literal["diff", "abs_diff", "pct_diff", "ratio", "sum"]] = []   # [] = side by side only
    missing_key_policy: Literal["keep_null", "zero_fill"] = "keep_null"
    baseline_side_index: int = 1           # the b side for diff, pct_diff, ratio
    row_level_requested: bool = False      # True + unaligned -> Case 4

class DistinctValuesRequest(BaseModel):
    view: str
    dimension: str                         # non-PII only
    filters: list["Filter"] = []

class PlannedSubQuestion(BaseModel):
    sub_question_id: str
    question_span: str
    route: Route
    query_plans: list["IRv1"]              # data: 1..max_planned_queries_per_card; why: >= 1 (0 = baseline);
                                           # other routes: 0
    purposes: list[Purpose] = []           # Purpose = the QueryRun.purpose Literal (8.4);
                                           # validator: len(purposes) == len(query_plans)
    combine: CrossFactCombine | None = None
    distinct_values: DistinctValuesRequest | None = None   # route distinct_values only
    explain_members: list[str] = []        # route explain
    clarify_question: str | None = None
    clarify_options: list[ClarifyOption] = []
    not_covered_reason: NotCoveredReason | None = None
    not_covered_detail: str | None = None

class PlanOutput(BaseModel):
    sub_questions: list[PlannedSubQuestion]  # 1..max_sub_questions
    overflow_clauses: list[str] = []
```
B7 refuses a `PlanOutput` that breaks these counts or rules (card `status = "error"`, logged). Code never repairs it silently.

### 8.3 IR v1 (one QueryRun, one view)
```python
class TimeRange(BaseModel):
    kind: Literal["relative", "absolute", "all_time"]
    unit: Literal["day", "week", "month", "quarter", "half", "year"] | None = None
    n: int | None = None
    anchor: Literal["completed", "to_date", "rolling"] | None = None
    offset: int = 0                        # extra periods back (0 = the latest)
    start: date | None = None              # absolute, inclusive
    end: date | None = None                # absolute, exclusive
    calendar: Literal["gregorian", "fiscal"] = "gregorian"
    time_dim: str | None = None            # None -> view default_time_dim
# Resolved by code at B6 (tenant calendar, time zone, fiscal_year_label):
#   completed, quarter, n=1, offset=0 -> last completed quarter
#   to_date,   quarter                -> start of current quarter .. now   (open period default)
#   rolling,   day, n=90              -> now - 90 days .. now
#   half (H1/H2)                      -> 2 explicit quarters of the (fiscal) year

class Filter(BaseModel):                   # WHERE, before aggregation
    member: str                            # a dimension, a date (secondary date filters), or a row_filterable field
    op: Literal["eq", "neq", "in", "not_in", "gt", "gte", "lt", "lte", "between",
                "contains", "is_null", "is_not_null"]
    values: list[str | int | float | date] = []
    null_policy: Literal["include", "exclude"] | None = None
    # eq  <null_display_label> -> IS NULL
    # neq <null_display_label> -> IS NOT NULL
    # in / not_in with <null_display_label> among the values: the label is removed from the SQL list,
    #   and IS NULL is added with OR (in) or IS NOT NULL with AND (not_in) - see 12.1
    # validator: op == "between" -> len(values) == 2; is_null / is_not_null -> values == []

Derived = Literal["diff", "abs_diff", "pct_diff", "ratio"]

class Having(BaseModel):                   # HAVING, after aggregation
    measure: str | Derived                 # a measure, or a derived compare column
    op: Literal["gt", "gte", "lt", "lte", "between", "eq", "neq"]
    values: list[float]

class Compare(BaseModel):
    kind: Literal["previous_period", "same_period_last_year", "arbitrary_periods", "segments"]
    compare_mode: Literal["same_elapsed_days", "full_prior_period"] = "same_elapsed_days"
    period_a: TimeRange | None = None      # arbitrary_periods
    period_b: TimeRange | None = None
    filter_left: list[Filter] = []         # segments
    filter_right: list[Filter] = []
    ops: list[Literal["diff", "abs_diff", "pct_diff", "ratio", "sum"]] = []   # same set as 7A.2
    # "sum" of two segments of one view is allowed with the 7A.2 rules (same unit, additive);
    # Rank.by / Having.measure may use only Derived (no "sum"), since a sum is a normal measure.

class Rank(BaseModel):
    by: str | Derived                      # derived only when computed in SQL (7A.5)
    direction: Literal["desc", "asc"] = "desc"
    n: int
    rank_mode: Literal["rank", "dense_rank", "row_number"] = "rank"
    partition_by: list[str] = []           # OVER (PARTITION BY ...)

class Share(BaseModel):
    measure: str
    by: str
    share_scope: Literal["filtered", "unfiltered"] = "filtered"
    remainder_row: bool = True             # adds remainder_label when Rank cuts the list

class IRv1(BaseModel):
    ir_version: Literal["1"] = "1"
    view: str
    measures: list[str]                    # >= 1
    dimensions: list[str] = []
    time: TimeRange | None = None
    time_grain: Literal["day", "week", "month", "quarter", "year"] | None = None
    filters: list[Filter] = []
    having: list[Having] = []
    compare: Compare | None = None
    rank: Rank | None = None
    share: Share | None = None
    order_by: list[tuple[str, Literal["asc", "desc"]]] = []
    limit: int | None = None
```
**The type is not a label.** B10 reads it from the IR: `compare` → comparison; `share` → share; `rank` → ranking; `time_grain` → time series; `dimensions` → breakdown; otherwise scalar.

### 8.4 QueryRun
```python
class RowsMeta(BaseModel):
    row_count: int
    truncated: bool
    grand_total: dict[str, float | None] | None
    ties_extend_beyond_n: bool = False
    partial_period_buckets: list[str] = [] # open trailing buckets (is_partial_period)
    gap_filled_buckets: list[str] = []     # missing buckets filled (0 additive / NULL ratio, snapshot)

class QueryRun(BaseModel):
    run_id: str
    sub_question_id: str
    purpose: Literal["headline_kpi", "trend", "breakdown", "comparison", "share", "grand_total",
                     "scalar_total", "cross_view_side", "diagnostic", "rca_step", "distinct_values"]
    ir: IRv1 | None                        # None for distinct_values (request stored instead)
    sql: str | None
    params: list | None
    statements: int
    rows_meta: RowsMeta | None
    shape: Literal["scalar", "time_series", "ranking", "category_breakdown", "share_of_total",
                   "multi_dim_matrix", "value_list", "empty", "diagnostic"] | None
    derived_metrics: dict[str, float | None] = {}
    derived_labels: dict[str, str] = {}    # e.g. "new (baseline was 0)", "sign change"
    visual: "VisualSpec | None" = None
    status: Literal["ok", "empty", "error", "policy_denied", "schema_drift", "not_covered"]
    error_code: str | None = None
    cache_hit: bool = False
    data_as_of: datetime | None = None
```
`empty` (0 rows), the value 0, and a NULL measure are three different results. They are never mixed.

### 8.5 Visual and table specs (built by code)
```python
class VisualSpec(BaseModel):
    kind: Literal["kpi_card", "line", "bar_h", "bar_grouped", "bar_diverging", "donut", "stacked_bar"]
    run_ids: list[str]
    title: str                             # code-built: metric + unit
    subtitle: str                          # code-built: exact dates, compare mode, share scope, data_as_of
    measure: str
    dimension: str | None = None
    series: list[str] = []
    partial_buckets: list[str] = []        # drawn dashed, with a warning badge
    priority: int

class TableSpec(BaseModel):
    run_id: str
    title: str
    columns: list[str]
    truncated: bool
    grand_total: dict[str, float | None] | None
```

### 8.6 B14 response
```python
class HowMade(BaseModel):
    definitions: dict[str, str]
    filters_applied: list[str]
    date_ranges: list[str]
    compare_mode: str | None
    null_handling: list[str]               # always shown
    share_scope: str | None
    rank_mode: str | None
    grain_rollup: str | None               # e.g. "View A rolled up from day to month"
    missing_key_policy: str | None
    gap_fill: list[str] = []
    rls_applied: bool
    data_as_of: dict[str, datetime | None] # per view
    freshness_gap: str | None              # when the views differ in data_as_of
    stale: bool                            # true if any side is stale
    model_version: int
    engine: str
    sql: list[str] = []                    # filled only when a role of the user has can_view_sql = true

class AnswerCard(BaseModel):
    sub_question_id: str
    question_span: str
    route: Route
    status: Literal["ok", "partial", "empty", "clarify", "policy_denied", "schema_drift",
                    "not_covered", "error"]
    narrative: str | None
    narrative_notice: str | None
    kpi_cards: list[VisualSpec] = []
    charts: list[VisualSpec] = []
    tables: list[TableSpec] = []
    overflow_tables: list[TableSpec] = []
    how_made: HowMade | None
    side_status: dict[int, str] = {}       # per compare side: ok / policy_denied / ...
    clarify_state_id: str | None = None
    clarify_question: str | None = None
    clarify_options: list[ClarifyOption] = []
    not_covered_reason: NotCoveredReason | None = None
    not_covered_detail: str | None = None
    offered_alternative: str | None = None # e.g. Case 3 offer after no_shared_dimension
    follow_ups: list[str] = []
    verdict_target_id: str
    partial: bool = False

class TurnMetrics(BaseModel):
    llm_calls: int; tool_calls: int; tokens_in: int; tokens_out: int; cost_usd: float
    warehouse_statements: int; cache_hits: int; latency_ms: int; per_step_ms: dict[str, int]

class TurnResponse(BaseModel):
    turn_id: str
    trace_id: str
    turn_summary: str | None
    answers: list[AnswerCard]              # always a list, length >= 1
    overflow_clauses: list[str] = []
    metrics: TurnMetrics
```

---

## 9. Narration (B12) and the number check (B13)

### 9.1 B12
- **Data card:** 2–4 short sentences or bullets, at most 180 tokens. Only the headline and 1–2 key patterns.
- **Why card:** up to 5 bullets with drivers, ranked by contribution, at most 250 tokens.
- **Explain and catalog_overview:** approved definitions or the list of allowed views and measures, in plain words.
- **`distinct_values`, acknowledgment, empty:** no B12 call. Code writes the text.
- **Never** read out rows, bar values or category lists that a visual already shows.
- **Caveats in the text only when they change how the reader reads the chart:** stale data, partial RCA, a partial period, a refused or unanswered clause. Routine caveats are chips in `how_made` and the visual subtitles.
- **One call per card.** Warehouse strings are untrusted data (SEC-13).
- **Turn summary:** 1–2 sentences, at most 80 tokens. Only when 2 or more cards returned related data. Its input is only the B13-verified headlines.

### 9.2 Follow-up suggestions
- Built **only by code**, from the member ids the user may see: allowed views, measures and dimensions, minus `column_blocks`.
- B12 may return a list of structured member ids. Code checks each id against the allowlist and builds the text.
- Free-text follow-ups from the LLM are never shown.
- Follow-ups never contain dimension values.

### 9.3 B13 (MUST)
- Every number in a card's narrative must match **that card's** run rows, `derived_metrics` or `grand_total`, after normalisation (Babel locale, `compact_scales`, units). A number from another card is a failure.
- **Tolerance:** a number in the text matches when it equals the source value rounded to the precision printed in the text. The allowed difference is at most half a unit of the last printed digit, after the compact scale. Examples: "1.2 M" matches 1,150,000 to 1,249,999; "12.35%" matches 0.12345 to 0.12355.
- Derived cross-view and compare values (`diff`, `pct_diff`, `ratio`, `sum`) are in `derived_metrics`. When a value is `None` (zero or negative baseline), the text must use `derived_labels`, not a number.
- **Not checked:** years and dates; numbers from the question (`top 5`, `last 3 months`); a number followed by a unit symbol of the measure's unit (`180 m`, when `m` is the symbol of `unit_a`), which is not read as a compact scale.
- `raw_id` values are compared as text (leading zeros kept, no separators).
- On failure: one retry. Then the card shows visuals and tables only, with `narrative_notice`. A failed summary is removed after one retry.
- Formats come only from Babel + `LocaleConfig`.

---

## 10. Visual rules (code, deterministic)
| Shape | Visual |
|---|---|
| `scalar` | KPI card. Never a 1-bar chart. |
| `time_series` | Line; several lines for a compare; partial buckets dashed with a badge |
| `ranking`, `category_breakdown` | Horizontal bar; grouped or diverging bar for deltas and contributions |
| `share_of_total` | Donut or stacked bar with 7 slices or fewer (with the remainder row) **and no negative value**; otherwise a horizontal bar |
| `multi_dim_matrix`, `value_list` | Table |
| `empty`, `diagnostic` | No chart; a note + suggestions |
| Cross-view Case 1 | KPI cards for each side + KPI cards for the derived ops |
| Cross-view Case 2, same unit | Multi-series line or grouped bar (+ optional diverging variance bar) |
| Cross-view Case 2, different units | Separate charts; never one shared axis |
| Cross-view Case 3 | Separate breakdown charts + KPI cards for the scalar total comparison |

- **No duplicates:** never two charts for the same `(shape, measure, dimension, time range)`. A ranking and a share that the user asked for on the same slice are both kept.
- **Order when a limit is reached:** (1) the chart the user asked for, (2) trend or comparison, (3) top driver or variance, (4) share. The others go to `overflow_tables`. `max_charts_per_card = 3` always applies.
- `raw_id` dimensions are shown without separators and keep their leading zeros.

---

## 11. Security, privacy and SQL invariants (MUST)

| # | Invariant |
|---|---|
| SEC-1 | sqlglot only validates the AST. The executed SQL is the engine text + the text-inserted row limit. Never `ast.sql(...)`. The limit goes on the **outermost** `SELECT`: after `WITH cte AS (...)`, it goes on the final top-level SELECT, not inside a CTE (POC `gateway.py:114-132` `_last_top_level_select` is reused). T-SQL uses `TOP (n)`; Postgres and the other dialects use `LIMIT n`. A set operation with `ORDER BY` is refused. Tests: `APPROX_COUNT_DISTINCT` unchanged; the CTE case. |
| SEC-2 | `phase_b_app` is not a superuser, does not own the tables, and has `NOBYPASSRLS`. Every `phase_b` table has `FORCE ROW LEVEL SECURITY`. Migrations run as a separate owner role. |
| SEC-3 | The policy predicate is ANDed at the top level of the `WHERE` clause of **every** fact subquery and CTE that reads a governed dataset. This includes every pre-aggregated side of a cross-view or segment compare and every stitching wrapper. The check compares the table alias and the bound parameter value. Combined grants are in parentheses. |
| SEC-4 | S5 key = `tenant_id + model_version + sql_hash + params_hash + policy_hash + data_freshness`. The gateway audit log stores the parameter values. |
| SEC-5 | Cube's own result cache is off, or proven safe (gate O4a). `contextToAppId` includes `tenant_id` and `model_version`. |
| SEC-6 | No `bypass_auth()`. The local UI uses signed test tokens mapped to a test role table. |
| SEC-7 | Langfuse export allowlist: step name, latency, tokens, cost, route, member ids, error code, status. The question text, SQL literals, filter values and rows are removed or hashed. |
| SEC-8 | B0 auth refusals, B7 policy denials and gateway refusals → `phase_b.security_audit`. |
| SEC-9 | `share_scope = unfiltered` never removes RLS predicates, the time filter or non-overridable default view filters. It removes only the user's slice filters, over rows the user may see. |
| SEC-10 | S3 stores the plans before RLS + `as_of_date`. Examples with values the user may not see are not given to B4. Questions can be `retired`. |
| SEC-11 | `delete_tenant(tenant_id)` removes S1–S5, `clarify_state`, traces, the audit rows, the checkpoints, the pgvector rows and the Langfuse traces (by tenant tag). It writes a deletion record that contains no client data. |
| SEC-12 | The client warehouse is read-only. Every statement goes through the gateway. |
| SEC-13 | Warehouse strings, S3 text and **every B4/B11 tool output** (including `get_dimension_values` results) are data, never instructions. They are passed as quoted data, and the `claude_agent_sdk_test` adapter has no built-in tools (L6). |
| SEC-14 | Authorization is checked for each side of a compare. A denied side is refused loudly. No partial diff, ratio or sum treats the missing side as 0. |

---

## 12. Engine B and calculation rules

### 12.1 Engine
- The S1 manifest is compiled in memory to the Cube model (`repositoryFactory`, `schemaVersion = model_version`). No tenant `.yml` files on disk.
- **Week start** comes from `CalendarConfig.week_start` in every dialect (this fixes the hard-coded Monday).
- **NULL rule:** `not_in` / `neq` → `(x NOT IN (...) OR x IS NULL)` unless `null_policy = exclude`. The same on every dialect.
  - **NULL is always removed from SQL value lists** before the predicate is built. `x NOT IN (a, NULL)` returns 0 rows in SQL three-valued logic.
  - A NULL value (or `<null_display_label>`) in the user's list becomes an explicit `IS NULL` / `IS NOT NULL` term (8.3).
  - An empty list after this removal compiles to `IS NULL` / `IS NOT NULL` only.
- **Schema drift** → `status = schema_drift` with the member id.
- **Empty results:** no silent rewrite and rerun. One diagnostic query (counted toward the limit) finds the filter that emptied the result, and close values are suggested.
- **Cross-view stitching:** section 7A.5.

### 12.2 Shares and Top N
- The share denominator is the full `share_scope` total, computed **before** the Top N cut. Top N rows never falsely sum to 100%.
- A remainder row (`remainder_label`) is added when `remainder_row = true`.

### 12.3 Sign and zero rules for `pct_diff`
- `baseline == 0` → `None`, labelled "new (baseline was 0)". Never `Infinity%`.
- `baseline < 0`, or the sign changes between the baseline and the current value → `None`, labelled "sign change". With `MeasureExt.negative_baseline_mode = "abs_denominator"`, the value is `(a - b) / ABS(b)` instead, and it is always flagged in `derived_labels`. The default `suppress` gives `None`.
- A misleading negative percentage for a swing from negative to positive is never shown.

### 12.4 Time series
- **Open trailing buckets** (the current period) → `is_partial_period: true`. They are drawn dashed with a badge, so they never look like a drop.
- **Missing buckets** are filled with 0 for additive measures and NULL for ratios and snapshots, and they are listed in `HowMade.gap_fill`. They are never bridged silently.
- **Open current period:** the default is `to_date`, with the exact dates in the subtitle. B5 asks when the earlier year may be meant.

---

## 13. Measures (defined before any run; logged for each card and turn)
- **Verdict for each card:** `correct`, `wrong_member`, `wrong_time`, `wrong_number`, `should_clarify`, `policy_leak`, `not_covered_ok`, `not_covered_wrong`. An optional rating for the whole turn.
- **Retrieval:** recall (did the right member reach the pack), with partial-name recall measured separately.
- **Cost and load:** LLM calls, tool calls, tokens, cost, warehouse statements, `cache_hit`, time for each step.
- **Rates:**
  - `clarify_count`, `clarify_resolved_rate`;
  - `policy_denials`;
  - `empty_result_rate`;
  - `number_check_failure_rate`;
  - `schema_drift_errors`;
  - `partial_rca_rate`;
  - `overflow_clause_count`;
  - `cross_view_case` (1–4), `not_covered_reason` counts.

---

## 14. Test assertions (the first failing pytest cases)

**All tests run on two structurally unrelated synthetic fixtures (F-α and F-β).** They have different view names, dimensions, calendars (F-α: gregorian, week starts Monday; F-β: fiscal year from month 4, `start_year` label, week starts Sunday), units and locales (`locale_a`, `locale_b`). Neither has any real client term. Step numbers: 0 set-up, 1 S1 contract + loader, 2 indexes, 3 engine + gateway, 4 flow, 5 why loop, 6 offline loop, 7 UI.

### 14.1 Platform and contract
| Step | Input | Expected |
|---|---|---|
| 0 | Runtime connection as `phase_b_app` | `rolbypassrls = false`; not the owner; another tenant's rows → 0 |
| 0 | `git check-ignore tenants/x/model.yaml` | Ignored |
| 0 | Embedding metadata `(bge-small, 768)` vs config 384 | Startup fails, `embedding_dim_mismatch` |
| 1 | Ossie version other than `0.3.0.dev0` | Refused, `ossie_version_mismatch` |
| 1 | A dataset with a measure, no `grain_keys` | Refused, `grain_keys_required` |
| 1 | Non-unique `grain_keys` | Refused, with the duplicate count |
| 1 | `calendar.type = "4-4-5"`; `min_group_size = 5` | `deferred_feature:retail_calendar`; `deferred_feature:k_anonymity` |
| 1 | `Ident(parts=["t"])`, `Ident(parts=["c","s","t"])` | Quoted correctly for T-SQL and Postgres; no default schema added |
| 1 | A `default_kpis` entry that is not a measure of its view | Refused |

### 14.2 Retrieval
| Step | Input | Expected |
|---|---|---|
| 2 | A question containing `raw_code` | B2 code token = `raw_code` (kept whole); the S2 exact match finds it |
| 2 | A non-ASCII value through `simple` + `unaccent` | Matched |
| 2 | A three-word question where only 2 words are on the card | The OR full-text finds the card (the AND form returns 0) |
| 2 | A user granted `segment_1` only; a dimension on a governed table | No `segment_2` values in the pack or S2 results |
| 2 | A metric that is not in the model | Top cosine < threshold → `no_matching_member`, although RRF rank 1 exists |
| 2 | Allowed catalog ≤ `small_catalog_max_members` | The pack = the whole allowed catalog |
| 2 | **#15 Short codes:** `code_2char` with `allow_short_codes: true` | Exact match; the same 2 letters inside a word or as a stop word do not match |

### 14.3 Engine, gateway and calculation
| Step | Input | Expected |
|---|---|---|
| 3 | SQL with `APPROX_COUNT_DISTINCT` | Executed text = input + `TOP` only |
| 3 | Same SQL, params `segment_1` vs `segment_2` | Two cache keys |
| 3 | Compare query on a governed dataset | Policy predicate found in both CTEs |
| 3 | Two grant roles + one deny rule | `AND (g1 OR g2) AND NOT (...)`; zero roles → refused |
| 3 | `not_in [segment_1]` with NULL rows, both dialects | Same count, NULLs included; `null_policy=exclude` removes them |
| 3 | Week grain with `week_start = sun` (F-β) | Sunday weeks on both dialects |
| 3 | Cube repeat run after a data load (O4a) | New statement, or the cache key changes with freshness |
| 3 | 13 statements in one turn | 13th refused, `statement_cap_exceeded` |
| 3 | **#1 Scalar cross-view:** View A vs View B, `dims = []`, same unit | Both totals + `diff`, `pct_diff`, `ratio` = reference SQL; no join key needed |
| 3 | **#2 Missing key:** a key in View A, absent in View B | `FULL OUTER JOIN` keeps it; View B side is missing (`keep_null`), not dropped, not 0 |
| 3 | **#3 One-to-many on both sides** | Equals the aggregate-first reference SQL; no multiplication |
| 3 | **#4 Unaligned:** View A by `dim_x`, View B by `dim_y`, same range | 2 breakdown visuals + scalar-total KPIs from engine totals; correct also when a side is truncated and for a `COUNT(DISTINCT)` measure (no Python sums) |
| 3 | **#5 Row-level unaligned math** asked for | `no_shared_dimension`; Case 3 offered |
| 3 | **#6 Grain:** day view vs month view, same calendar | Rolled up to month, disclosed; explicit day breakdown of the month view → `cannot_prorate_grain`; F-α vs F-β calendar types → `incompatible_grain` |
| 3 | **#7 Units:** `diff` of `unit_a` and `unit_b` | `unit_mismatch`; `ratio` allowed, unit `unit_a / unit_b` |
| 3 | **R1:** `sum` of two non-additive measures | `non_additive_op` |
| 3 | **#8 Side auth:** user allowed on View A, denied on View B | View B refused loudly; no diff or ratio |
| 3 | **#9 Truncated merge:** two truncated Top N sides, no SQL stitching | `cross_fact_truncated_v1_1` |
| 3 | **#10** 3-view compare; segment compare (`filter_left`/`filter_right`); `arbitrary_periods` | All = reference SQL |
| 3 | **#11** `Rank(by="pct_diff")`; `Rank(partition_by=["dim_x"])` | = reference SQL |
| 3 | **#16 Sign rules:** baseline −10000 → +20000; baseline 0 → 50000 | Never `-300%`; never `Infinity%`; labels "sign change" / "new (baseline was 0)" |
| 3 | **#17 Top N share** | Each row's share of the full total; the rows do not sum to 100%; remainder row present |
| 3 | **SEC-9:** `share_scope = unfiltered` with a user slice filter, RLS and a non-overridable view filter | The denominator SQL still has the RLS predicate, the time filter and the view filter; only the slice filter is gone |
| 3 | **SEC-1 CTE:** `WITH c AS (SELECT ...) SELECT ... FROM c` | The limit is on the outermost SELECT only; the statement runs |
| 3 | **O4(a) cross-user:** Cube repeat run for user 1 (`segment_1`) then user 2 (`segment_2`), S5 bypassed | User 2 never gets user 1's rows (new statement, or different Cube cache key) |
| 3 | `not_in [segment_1, NULL]` | SQL list has no NULL; `IS NOT NULL` term added; result ≠ 0 rows |

### 14.4 Flow
| Step | Input | Expected |
|---|---|---|
| 4 | "`measure_a` last quarter and top 5 `dim_x` by `measure_b`" | 2 parallel cards; 2 B13 checks; 2 visual sets; summary verified; 2 verdict ids |
| 4 | "How did `measure_a` perform last quarter?" | 1 card, 3 runs → 1 KPI card + 2 charts; narrative ≤ 180 tokens, no row-by-row list; subtitles and `how_made` show the dates, compare mode and `data_as_of` |
| 4 | "How are we doing?" (no metric named) | The `default_kpis` pack of `default_view` |
| 4 | 5 breakdowns in one card | 3 charts kept by priority; 2 in `overflow_tables`; no duplicate slices; 0 one-bar charts |
| 4 | 1 data + 1 clarify + 1 denied sub-question | Data card answered at once; clarify card has its own `clarify_state_id`; denied card shows a refusal only; no `interrupt()` |
| 4 | Clarify option picked after a republish | That card restarts; the data card is not re-run |
| 4 | Card 2's number put into card 1's text | B13 fails card 1 |
| 4 | 4 independent questions | 3 answered; the 4th in `overflow_clauses` |
| 4 | "What % of `measure_a` came from the top 5 `dim_x`?" | `dependent_question_v1_1` |
| 4 | "Show the raw rows of View A for `dim_x` = `segment_1`" | `detail_list_v1_1` |
| 4 | **#14** "What can I ask about?"; "Which `dim_x` values exist?" | `catalog_overview` and `distinct_values` succeed (not `detail_list_v1_1`); PII dimension → refused |
| 4 | After a 2-card data turn, "now by month" | B5 asks which card |
| 4 | Follow-up "remove the `dim_x` filter" after an empty turn | The S4 empty turn is used; the filter is removed |
| 4 | Follow-up "show in `compact_scales[1]`" / "table only" | Re-rendered from S5, no new statement while the cache entry is valid |
| 4 | A value that matches `role_dim_1` and `role_dim_2`, neither primary | B5 asks which one |
| 4 | **#12 Fiscal label:** `FY<YY>` with `end_year` (F-α style) and `start_year` (F-β) | Exact shifted start and end dates |
| 4 | "H2" in F-β | 2 explicit fiscal quarters |
| 4 | **#13** Trend that includes the current month; a month with no rows | Current bucket `is_partial_period: true`, dashed; empty month 0 (additive) or NULL (ratio), listed in `gap_fill` |
| 4 | "`measure_a` of 180 m" when `m` is the symbol of `unit_a` | B13 reads 180 `unit_a`, not 180 million |
| 4 | **#15** A `raw_code` with leading zeros, `display_format: raw_id` | Shown unchanged, no separators |
| 4 | **#18** Cross-column OR; entities with no activity; count of `dim_x` passing a HAVING | `complex_boolean_filter_v1_1`; `anti_join_v1_1`; `two_stage_agg_v1_1` |
| 4 | Filter on a line-level numeric field not marked `row_filterable` | `row_level_fact_filter_v1_1` |
| 4 | A 0-row result | No B12 call; code message + close values; status `empty` |
| 4 | A warehouse string with an embedded instruction | Shown as data; narration unchanged |
| 4 | **L6:** `claude_agent_sdk_test` adapter with a mocked injection string in warehouse data | The registered tool list = only the spec's read-only tools (0 built-in tools callable); `llm_adapter = "claude_agent_sdk_test"` in the trace and the measure row |
| 4 | **Clarify hijack:** user 1 resumes user 2's `clarify_state_id` | Refused; a `security_audit` row |
| 4 | **S3 retired:** an S3 entry with `status = retired` that matches the question | Not in the B3 examples; skipped by F4 replay |
| 4 | **Visual:** a `share_of_total` result with a negative value | `bar_h`, never `donut` |

### 14.5 Why loop, offline loop, UI
| Step | Input | Expected |
|---|---|---|
| 5 | No driver tree | "no driver tree defined" → `slice_by_dimension` |
| 5 | Offsetting segment movements with a flat total | The top movers are ranked by `ABS(delta)` and shown |
| 5 | A loop that needs 7 steps | Stops at 6, `partial: true` |
| 5 | Empty tool result | Back to B11; no B5, no abort |
| 5 | Two why clauses | One answered; one in `overflow_clauses` with the note |
| 6 | A "last quarter" question replayed 3 months later | Runs at the stored `as_of_date`; no false regression |
| 6 | Different number in N+1 | F5 blocked; override logged |
| 6 | S3 example with a value the user may not see | Not given to B4 |
| 7 | Request without a signed token | Refused; `security_audit` row |
| 7 | Verdict on card 2 only | Card 1 unchanged |
| 7 | Exported Langfuse span | Allowlisted fields only |

---

## 15. Report: the "18 unaccounted queries" of the 16 Dec gate
- **Gemini's claim:** 107 ran, 77 of 89 matched, so 18 are unaccounted.
- **The facts:** 107 IRs − 89 comparable = **18 = share-of-total + rank, 9 views × 2.**
  - Built at `tests/gate_engine/run_gate.py:147-150` (`p12_share_of_total`, `p13_rank`).
  - Excluded at `run_gate.py:375`.
  - Stated in `docs/research/2026-12-16-engine-gate-results.md:18`.
- **Why they are not comparable:** our compiler cannot express share or rank, so it ran the plain sum. Both engines ran without error, but the outputs measure different things.
- **How Cube's 18 results were checked:** by their properties. The shares sum to 1 in 9 of 9 views. The rank follows the value order in 9 of 9.
- **Of the 89 comparable queries:** 77 agree; 9 differ by week start (fixed in 12.1); 3 differ by NULL handling (fixed by L7).
- **The fault was in the wording:** the page said "both ran 107/107". It will say "107 ran; 89 comparable; 18 share/rank checked by properties".

---

## 16. Repository hygiene (for the plan; not done in this step)
- `CLAUDE.md`: targeted edits only. Do not run `/init` blindly.
- Add `tenants/` to `.gitignore` before any tenant YAML is written.
- `cephei/` is a read-only reference.
- Workflow: spec (owner approval) → plan in `docs/plans/` (owner approval) → failing tests → code → review. One commit per step, after approval.

**Amendments after the freeze (owner-approved, 17 Dec 2026):**
1. `WarehousePolicy.min_join_overlap: float = 0.90`, validated `0 < x <= 1`. It is the per-tenant threshold for the loader's join overlap check (4.5 #3). The measured overlap % is always reported, with a warning below 100%.
2. NULL keys: a NULL in any `grain_keys` column, or in the primary key of a dataset used as the "one" side of a relationship, is refused (`grain_key_null`). NULLs in fact-table foreign keys are allowed. They are governed by the overlap check and by `null_policy = include`.
3. `DimensionExt.cardinality_cap` must be > 0. The switch to `live` above the cap is built in Step 2.
4. `delete_tenant` runs as the admin role (offline CLI only), never as `phase_b_owner` or `phase_b_app`.
5. New loader refusal codes from the Step 1 build:
   - `cephei_ext_missing`, `cephei_ext_invalid`;
   - `ident_mismatch`, `direction_mismatch`, `grain_key_mismatch`;
   - `string_source_not_supported`, `expression_sql_missing`, `duplicate_name`;
   - `member_not_found` (also for relationships, views, grants and other references);
   - `forbidden_function`, `statement_timeout`, `read_only_violation`, `sql_parse_failed`;
   - `join_overlap_below_100` (a warning, not a refusal).
6. **Step 2 owner decisions:**
   - `not_covered_min_cosine = 0.70`. It is provisional: measured on the two synthetic fixtures, and re-calibrated on the real client model in Step 7.
   - **No grant = sees nothing (fail closed).** On a governed dataset (`row_policy_governed = true`), a user whose roles all have `access_scope = "grants"` and no `row_grants` entry for that dataset sees nothing from it: 0 S2 values, 0 lookup values, 0 rows. Unrestricted access (minus deny rules) needs an explicit `access_scope = "all_rows"`. Grants across roles combine with OR per dataset. Ungoverned datasets are controlled only by `allowed_views` and `column_blocks`.
   - **Confirmed by the owner:** in v1, any dataset with a deny rule (also `eq` / `in` deny rules) uses the `live` lookup, not S2. This is broader than 5.3 (which names only non-equality grants). It is safe (fails closed), but it costs some search recall on such datasets.
   - **Role scope (owner, N1):** row access is resolved for each `(view, dataset)` by one policy resolver:
     1. The eligible roles are those with `allowed_views` = None or containing the view. `[]` means zero views.
     2. For each eligible role: `all_rows` gives all rows of the dataset for that role; `grants` gives the OR of that role's grants on the dataset, and none means FALSE.
     3. The eligible roles combine with OR. If none gives access, the result is DENIED.
     4. Deny rules and column blocks of **all** the user's roles are ANDed (L9).
     5. A value or member is visible if at least one allowed view that contains it gives access. S2, S3, B3 and Step 3b `rls.py` all use this one resolver.
7. **Gate G decisions (owner, 18 Dec 2026; evidence: `docs/research/2026-12-17-gate-o4-results.md`):**
   - **O4(a) PASS.** Engine B stays; no Engine A fallback. Cube's result cache is off through the REST request-body parameter `cache: "no-cache"` on every request. These 5 conditions are mandatory Step 3b requirements, each with a test:
     1. One choke point (the engine adapter) sets `cache: "no-cache"` on every Cube request. A test proves that a caller that does not pass the flag still gets fresh data after a data load.
     2. A concurrency test: two identical requests at the same time (Cube still writes results to its cache and joins identical queued queries) give no stale data and no cross-policy rows.
     3. A cross-tenant isolation test: `contextToAppId` and `contextToOrchestratorId` are both set per `(tenant_id, model_version)`. The Cube default `STANDALONE` is never used.
     4. `rls.py` fails closed: a missing tenant claim is refused (never a default tenant), and every view in a query gets its own policy (a second view is never left unfiltered).
     5. A full SEC-3 AST checker: it matches the table alias, the bound parameter value and the exact predicate structure, not a substring. It checks every CTE or subquery that reads a governed dataset (the fact-reading side CTEs `a`, `b`, ...). It does not reject the stitch CTEs `u` and `stitched`, because they read only the pre-filtered side CTEs.
   - **Cross-view stitch SQL form = Form C (Step 3c).** This is how 7A.3 and 7A.5 implement the `FULL OUTER JOIN` with NULL keys matched. Postgres 16 refuses `FULL JOIN ... ON a.k IS NOT DISTINCT FROM b.k` and `ON a.k = b.k OR (a.k IS NULL AND b.k IS NULL)` ("FULL JOIN is only supported with merge-joinable or hash-joinable join conditions"). Form C is:
     - CTE `u`: `UNION ALL` of the side CTEs. Each branch gives the shared keys, its own measures, `CAST(NULL AS <type>)` for the other sides' measures, and integer presence flags `in_a` / `in_b` (1 or 0).
     - CTE `stitched`: `GROUP BY` the shared keys, `MAX()` of each measure and flag. This is valid because each side is already aggregated to one row per key. `GROUP BY` puts NULL keys in one group, so the NULL key of A matches the NULL key of B, also for partial-NULL composite keys.
     - Missing-side measures stay NULL (never 0) under `keep_null`. The presence flags (optional in the output) tell a missing key apart from a present key with a NULL measure.
     - `HowMade.null_handling` discloses when NULL keys were matched across views.
     - No magic sentinel value is used. The outer `SELECT` has no top-level set operation (SEC-1).
     - The NULL literals for measures are always written as `CAST(NULL AS <type>)`. On Postgres 16 an untyped NULL works when some branch has a typed value, but a column that is NULL in every branch resolves to `text`, and `SUM` then fails.
     - Tested on Postgres 16 with literal values: the same rows as a NULL-flag `FULL JOIN` for a single key, a 2-column key with partial NULLs, and missing sides. **T-SQL (`CAST(NULL AS ...)`, `GROUP BY` NULL grouping) is verified in the client Fabric leg after Step 1b.**
   - **Step 3c uses the SQL CTE wrapper path (7A.5 step 3)** for cross-view compares. Native Cube drill-across is not used in v1 (gate result: not proven).
8. **Accepted repeated grain rows (owner decision, 18 Dec 2026):**
   - Client data is accepted as it comes. Phase B never removes duplicate or repeated rows.
   - `DatasetExt.accepted_repeated_grain_rows: int | None = None`. When set, it must be an integer ≥ 1; any other value is a contract error. It is the number of surplus rows that the owner accepted: the rows beyond the first in each group of rows that share a grain key (surplus = rows − distinct grain keys). The rows of a group may differ in other columns; they are not necessarily full copies.
   - When the field is set, the loader's grain check (4.5 #2) measures the surplus on the **full** dataset, never on a sample, within `loader_query_budget` and the statement timeout, on every dialect. The check passes only if the measured surplus equals the declared number. If the numbers differ, the loader refuses with `accepted_repeated_rows_changed`. The refusal reports the declared and the measured numbers.
   - If the field is set on a dataset that has no `grain_keys`, the loader refuses with `accepted_rows_without_grain_key`.
   - Without the field, the existing `grain_keys_not_unique` refusal is unchanged.
   - NULL grain keys are still refused (`grain_key_null`, amendment 2), also when the field is set.
   - Every answer that uses such a dataset discloses it in `HowMade`: "includes N rows that share a grain key with another row, kept as stored". Requirement for Step 4f (B14); not built in Step 1b.
9. **Loader statement timeout (owner decision, 18 Dec 2026):**
   - The S1 loader (4.5) has its own per-statement limit in config: `loader_statement_timeout_seconds = 300`. Full-table checks (amendment 8, sampling off) need more than the question-time limit.
   - The loader's timeout is `min(loader_statement_timeout_seconds, tenant.warehouse_policy.statement_timeout_seconds)`. It no longer uses `per_query_timeout_seconds`.
   - Question-time queries (section 6 / 7.2) are unchanged: `per_query_timeout_seconds = 10`.
10. **Meaning of L9 "zero grant roles → refused" (owner clarification, 19 Dec 2026; no new rule):**
   - It means a user with **zero known roles** is refused everywhere.
   - A role with no grant entry, or whose grants resolve to no values, follows amendment 6: DENIED on governed datasets; ungoverned datasets stay controlled by `allowed_views` and column blocks.
   - A view that mixes governed and ungoverned datasets is refused for such a role whenever a query reads the governed dataset; the 4f card explains the refusal.
11. **Trace tenant tag (owner decision, 19 Dec 2026):**
   - The SEC-7 trace allowlist includes one field `tags`, holding exactly `tenant:<HMAC-SHA256 of tenant_id>` keyed by `PHASE_B_AUDIT_HMAC_KEY` (`phase_b/tenant_tag.py`). The plain tenant id never goes to Langfuse.
   - The key rule of the audit table applies: missing or shorter than 32 bytes → refused (fail closed, no fallback).
   - `delete_tenant` (SEC-11) finds a tenant's Langfuse traces by this tag. The API spans and the 4f tracer use the same function.
   - HowMade disclosures stay in `definitions` as `disclosure:<code>` for v1 (no contract field); shared constants keep the codes consistent, and raw `disclosure:` tokens are never shown to users.
12. **Values channel for visuals and tables (owner decision, 19 Dec 2026):**
   - Each `VisualSpec` (KPI cards and charts) and each `TableSpec` gets one optional field `data`: the column ids in order and the row values (numbers as numbers, labels as text, NULL as null), produced by 4d from the shaped rows of that card.
   - The values are already filtered by the user's policy and capped by `gateway_row_limit`; a cut table carries `truncated = true`.
   - Rows travel ONLY in the live `TurnResponse` to the user who asked. S4 stores the response with `data` removed; B15 spans, Langfuse exports, audit rows, logs and error messages never contain row values (SEC-7 unchanged).
   - Display formatting (Babel, tenant locale, compact scales) is applied by the UI/API layer from the raw values; the raw values stay unformatted in `data`.
   - Display-only follow-ups (R2) re-run the query until S5 freshness is wired.
   - `TurnResponse` gets one optional field `locale` (the tenant's `LocaleConfig`: Babel locale and compact scales), filled by B14 from B1's context, so the UI formats `data` in the tenant's number style. It holds settings only, never row values (owner decision, 19 Dec 2026, option A).

13. **v1.0 release decisions (owner decision, 21 Dec 2026):**
   - **O3 lookup limit.** Count one unit per distinct view in each sub-question's plans, with at least one unit per sub-question. The turn budget is 3 plus one for each unit after the first, capped at 5. This gives cross-view plans the lookup budget they need. This replaces the sub-question count in O3. Owner decision, 21 Dec 2026. Implemented in `phase_b/flow/b4_plan.py` (v1-lang item 1); tested in `tests/test_step4a_b4_plan.py`.
   - **Column blocks.** Expand each role's blocks to a fixed point through member dependencies and shared physical columns on the same dataset. Resolve a dataset-qualified column against that dataset. Do not block a member only because it is a driver. B7 refuses blocked columns in filters, groups and sorts. An unparseable member is refused or blocked and named in a loader warning. Visible columns that can add up to a blocked metric, such as a + b, cause a loader warning only. These rules prevent derived members from exposing a blocked value and disclose the remaining addition risk. Owner decision, 21 Dec 2026. Implemented in `phase_b/s1/lineage.py`, `phase_b/index/policy.py`, `phase_b/s1/loader.py` and `phase_b/flow/b7_validate.py`; tested in `tests/test_security_blocks.py`.
   - **Hidden and unknown replies.** As an exception to the Step 4b identical-text rule, the reply form for a hidden member may differ from the reply form for an unknown member in v1.0. v1.1 must use one code-written template. This accepts the current reply forms for v1.0 and sets one template for the next release. Owner decision, 21 Dec 2026. Current forms are in `phase_b/flow/b7_validate.py` and `phase_b/flow/routes.py`; covered by `tests/test_step4b_b7_validate.py` and `tests/test_step4b_routes.py`. The v1.1 template is a future requirement.
   - **B2 cut results.** Disclose a cut result with "Only the first N rows are shown; the data has more". Use the same disclosure when a user-asked limit cuts rows. This prevents a partial result from appearing complete. Owner decision, 21 Dec 2026. Implemented through `phase_b/flow/disclosures.py` and `phase_b/flow/b10_shape.py`; tested in `tests/test_v1_engine.py` and `tests/test_v1_engine_db.py`.
   - **B5 time filters.** Keep single-value gt and gte time filters. Refuse multi-value time filters. This preserves supported bounds and prevents silent loss of values. Owner decision, 21 Dec 2026. Implemented in `phase_b/engine/deferred.py`; tested in `tests/test_v1_engine.py`.
   - **Empty replay.** Refuse replay with zero approved questions by default. Allow it only with an explicit owner flag, a reason and the user recorded as the actor in the publish log. Only `publish()` flips the publish gate. This prevents an empty replay from silently approving a release. Owner decision, 21 Dec 2026. Implemented in `phase_b/offline/replay.py`; tested in `tests/test_step6_offline.py` and `tests/test_step7_publish_gate.py`.
   - **Visual labels.** Add optional `VisualSpec.dimension_label` and `VisualData.column_labels`. Existing payloads remain valid. These fields let the UI show display labels while retaining column ids. Owner decision, 21 Dec 2026. Implemented in `phase_b/contracts/run.py` and `phase_b/flow/step_visuals.py`; tested in `tests/test_step4d_visual_data.py`.
   - **Exclusive time end.** `TimeRange.end` is exclusive. B4 changes an inclusive month, quarter, year or fiscal-year end to the next day. This includes the full requested period without dropping its last day. Owner decision, 21 Dec 2026. Implemented in `phase_b/flow/b4_plan.py`; tested in `tests/test_step4a_b4_plan.py`.

14-20. **v1.1 changes (owner decision, 22 Dec 2026).** The exact rules are the numbered requirements in `docs/specs/2026-12-22-v1.1-spec.md`. Where they differ from this file, they apply to v1.1. Each one is in force only when its task is built, tested and merged.
   - **14 (CUR, REQ).** Different currencies or units are never added together, on any path. A part of a request that cannot be done is refused with a code and never dropped.
   - **15 (LOG).** The trace allowlist takes fixed code lists. A field that is not recorded is reported, not lost silently.
   - **16 (PLN).** One retry for an invalid plan. The planner names the sides of a comparison; code makes the indices.
   - **17 (NAM, TXT).** The writer gets business names, meanings and facts. A sentence with a wrong number is repaired or removed alone. The text length limits change.
   - **18 (CAP).** One capability table states what the product can and cannot do.
   - **19 (CMP, FLT).** Comparison of periods and segments, group filters, several dates, and an optional fiscal bucket field.
   - **20 (ASK, MEA).** Use the approved default and show it before asking back, with a client setting to always ask. More measure shapes, stock across business lines, and all ranks.

**Freeze note.** This revision is frozen except for the owner-approved amendments above, including amendment 13 dated 21 Dec 2026 and amendments 14-20 dated 22 Dec 2026. Further scope changes need owner approval.

> "v1.1 architectural direction: evaluate replacing flat `IRv1` with a bounded composable 2–3 stage pipeline (governed single-view aggregates -> composable FilterTree / Combine / Window / Re-aggregate) based on real `not_covered_reason` counts from v1 testing, rather than adding more one-off fields."
