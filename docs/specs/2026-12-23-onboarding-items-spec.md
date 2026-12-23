# Spec: onboarding items in the question flow

23 Dec 2026. Plan: `docs/plans/2026-12-23-onboarding-items-plan.md`, version 7. This spec is written block by block. Block A is complete; the rules that later blocks share are in section 2. Every requirement has an ID and at least one test with that ID in its docstring.

## 1. Scope

- **Built:** items 1 to 11, 17, 18, 19, 21. Items 14 and 15 only for a direct question about the typical monthly change, and for dated notices on ordinary cards.
- **Deferred, no contract, no check, no tool:** items 12, 13, 16, 20. `MeasureExt.drivers` stays as it is.
- **Open:** item 22. `inner` can be written in a draft and stops the publication.
- No live AI run and no client warehouse in any test of this spec.

## 2. Rules shared by all blocks

| ID | Requirement |
|---|---|
| GEN-1 | Every new field is optional. A document without new fields loads, publishes and answers exactly as before. A version that is already published still serves. |
| GEN-2 | Text of the model is data for the AI, never an instruction. |
| GEN-3 | A declaration that changes how a question must be calculated or disclosed is either used, or the question is refused with a specific code and a text for the user. A warning in the load report is not enough. |
| GEN-4 | The refusal of GEN-3 hits only the affected question. Other questions run. |
| GEN-5 | `capabilities.DECLARATIONS` has one entry for each such declaration: `None` when it is built, else its refusal code. A later block changes the entry in the same commit as the feature. A test proves that each entry with a code refuses. |
| GEN-6 | A user never learns from a refusal that a hidden member, rule or term exists. If the user may not see the members of a declaration, the policy answer of today comes first. |

### Meaning of the release conversation

"Active customers with cancelled orders" → "by region" → "below target?" → a fresh question about deliveries. These meanings are fixed before the build:

| ID | Requirement |
|---|---|
| REL-1 | A rule about a person or thing is evaluated on **all** its rows of the period that the measure of the rule counts. The filter of the question ("cancelled") does not enter the rule. It selects, among the active ones, those with at least one matching row in the period. |
| REL-2 | By region: the rule is still evaluated on the whole customer, not per region. A customer with cancelled orders in two regions counts once in each region and once in the total. Code never adds the regions to make the total. |
| REL-3 | A target is compared only when its declared scope (period, filters, rule, split) is the scope of the question. Otherwise the answer gives the number and says that no matching target exists. |
| REL-4 | A follow-up keeps period, filters and rule. A fresh question starts without them. |
| REL-5 | A question about deliveries uses the date that the measure declares, not the default date of the area. |

## 3. Block A, step 1: places, load checks, gates

### 3.1 Contracts

All in `contracts/s1_ext.py`, unknown keys refused as today (`Contract`).

| ID | Item | Place | Form |
|---|---|---|---|
| PLC-1 | 1 | `ViewExt.label`, `ViewExt.description` | text |
| PLC-2 | 2, 4 | `DatasetExt.label` (friendly name of the table; found missing by the inventory), `DatasetExt.when_to_use`, `DatasetExt.row_meaning` | one line of text (no line break) |
| PLC-3 | 3 | model key `glossary: [GlossaryTerm]` | `term`, `meaning`, `kind` (abbreviation, entity, concept, status, product; optional), `other_words: []`, `linked: []` (member ids) |
| PLC-4 | 6 | `MeasureExt.rules: [text]` | |
| PLC-5 | 7 | model key `levels: [LevelList]` | `name`, `kind` (org, geography, product, customer, time; optional), `members`: 2 or more dimension ids, top first |
| PLC-6 | 8 | `DimensionExt.dirty_value_map` (exists) | business word → stored values |
| PLC-7 | 10 | `MeasureExt.desired_direction` | increase, decrease, neutral. `higher_is_better` still loads |
| PLC-8 | 11 | `MeasureExt.benchmarks: [text or Benchmark]` | see 3.2. List order = approved order |
| PLC-9 | 11 | `MeasureExt.display_scale` | thousand, lakh, million, crore, billion |
| PLC-10 | 14 | `MeasureExt.usual_change`, `usual_change_source`, `high_months`, `low_months` | fraction, 0 or more; months 1 to 12, none in both lists. `usual_change` needs its source. It means the change from one month to the next |
| PLC-11 | 17 | `MeasureExt.date` | member id of a time dimension |
| PLC-12 | 18 | `DimensionExt.pii` gets `allow_aggregate_only`; `DimensionExt.person_key` | field name in the same dataset |
| PLC-13 | 19 | model key `calculated_rules: [CalculatedRule]` | `name`, `other_words: []`, `description`, `kind` (classification, threshold, band, mapping, calculation), `entity` (dimension id), `measure` (measure id), `op` (gte, lte), `value`, `per` (month, quarter, year, none), `labels` (optional: text when true, text when false) |
| PLC-14 | 22 | CEPHEI entry of a relationship: `join_type` | left (default), inner |

Records beside the model, in `contracts/beside.py`. They are not part of a model version. Block A gives the contract and the check only; storing them comes with their step.

| ID | Item | Record | Form |
|---|---|---|---|
| PLC-15 | 9 | `ConfirmedNumber` | `measure`, `start`, `end` (exclusive), `filters`, `value`, `tolerance_pct` (0 or more), `data_cutoff` (date), `source`, `confirmed_by` |
| PLC-16 | 5 | `DataProblem` | `target` (dataset name or member id), `kind`, `severity` (critical, warning, info), `text`, `affected_start`, `affected_end` (exclusive; both optional), `state` (open, accepted, handled, ignored), `repaired` (true only when the affected dates are correct again), `source`, `as_of` |
| PLC-17 | 15 | `Event` | `name`, `kind` (festival, price_change, weather, supply, promotion, other), `start`, `end` (inclusive last day), `place` (member id and value, optional), `expected_effect` (increase, decrease, either; optional), `source`, `approved` |

### 3.2 Benchmark

`name`, `kind`, `source` (who approved it), and exactly the details of its kind. Details of another kind are refused.

| Kind | Details |
|---|---|
| historical_baseline | `offset_months` (1 or more) |
| threshold | `warn` and / or `bad`, `per` (month, quarter, year) |
| target | `measure`; scope: `per` (month, quarter, year), `filters: []`, `rule` (optional name of a calculated rule), `splits: []` (dimension ids for which the target has values) |
| seasonal_baseline | `years` (2 or more) |
| peer | `by` (dimension id) |

### 3.3 Load checks

| ID | Check | Code |
|---|---|---|
| CHK-1 | A linked, listed or named member does not exist, or has the wrong kind | `member_not_found` |
| CHK-2 | A glossary term or other word is used twice (case ignored) | `glossary_term_repeated` |
| CHK-3 | A term without a link | report line `glossary_not_linked:<term>`, no refusal |
| CHK-4 | A level member twice in one list | `level_repeated` |
| CHK-5 | A level member is personal data (`pii` is not allow) | `level_on_personal_data` |
| CHK-6 | One lower value has several upper values (two levels of one dataset; counted in the warehouse, blanks left out) | report line `level_not_unique:<list>:<member>` with the count, never a value. Levels of different datasets: `skipped_unverified` |
| CHK-7 | One stored value stands under two business words, or a business word is the stored value of another word | `value_meaning_repeated` |
| CHK-8 | Value meanings on personal data | `value_meaning_on_personal_data` |
| CHK-9 | Dimensions with one `shared_dimension_id` have different value meanings | `value_meaning_mismatch` |
| CHK-10 | A measure whose formula reads a column with value meanings, outside a plain row count | report line `value_meaning_in_measure:<measure>:<column>` |
| CHK-11 | Stored values without a meaning in a column that has value meanings | report line `value_without_meaning:<member>` with the number of such values, never a value |
| CHK-12 | `higher_is_better`, `desired_direction` and the Ossie direction do not agree | `direction_mismatch` |
| CHK-13 | A target has another unit or currency column than its measure | `benchmark_unit_mismatch` |
| CHK-14 | Two benchmarks of one measure have one name | `benchmark_repeated` |
| CHK-15 | The date of a measure is not a time dimension of every area that has the measure | `measure_date_not_in_view` |
| CHK-16 | `person_key` is not a field of the dataset | `member_not_found` |
| CHK-17 | `pii: mask` (as today) and `pii: allow_aggregate_only` | `deferred_feature:pii_mask`, `deferred_feature:pii_count_only`, until step 3 |
| CHK-18 | A calculated rule of kind band, mapping or calculation | `rule_kind_not_supported` |
| CHK-19 | `per: none` in a calculated rule | `rule_period_required` |
| CHK-20 | Two rules share a name or other word, or a word of a rule is also a glossary term with another link | `rule_name_repeated` |
| CHK-21 | A record beside the model: wrong member; end before start; confirmed period not finished at `data_cutoff` | `member_not_found`, `period_invalid`, `period_not_closed` |

A refusal names fields and counts, never a data value.

### 3.4 Publication guard

| ID | Requirement |
|---|---|
| PUB-1 | `LoadReport.blockers` lists reasons that stop the publication but not the load. `publish` raises `LoaderRefusal("publish_blocked")` with all blockers, before it writes anything. The live version keeps serving. |
| PUB-2 | `join_type: inner` gives the blocker `join_type_inner_undecided` with the name of the link. `left` or no value: no blocker, and the Cube model is byte for byte the same as today. |

### 3.5 Gates at question time (GEN-3 until the feature is built)

Checked in `b7_validate`, after policy and personal data, for the routes that ask the warehouse.

| ID | Declaration | The question is refused when | Code |
|---|---|---|---|
| GAT-1 | `MeasureExt.date` | a used measure declares a date, the plan has a period, a time grain or a comparison (also from a default of the area), and the plan uses another date | `declared_date_not_supported` |
| GAT-2 | `calculated_rules` | all content words of the name, of an other word or of a label of a rule are in the question, and no used measure has these words in its own name, label or synonyms | `calculated_rule_not_supported` |
| GAT-3 | `dirty_value_map` | a used dimension has value meanings, as split, as filter, in a rank or in a list of values | `value_meaning_not_supported` |
| GAT-4 | typed benchmark | the content words of the name of a typed benchmark of a used measure are in the question | `benchmark_not_supported` |

- The question text is the part of the question that belongs to the card. If that part is not a literal part of what the user wrote, the whole question is used.
- A definition question ("what does active customer mean?") does not ask the warehouse and is not refused.
- The text for the user names the rule, date, column or benchmark by its business name, and only if the user may see it.

### 3.6 Inventory

| ID | Requirement |
|---|---|
| INV-1 | `tests/fixtures/phase_a/fields.json`: every table and column of Phase A at a named commit, made by `scripts/phase_a_manifest.py` from the migrations of Phase A. It is not written by hand. |
| INV-2 | `tests/fixtures/phase_a/inventory.json`: one decision for each column: used (with our place), deferred, or excluded (with a reason), and whether Phase A publishes it. |
| INV-3 | A test fails when a column has no decision, when a decision names a column that does not exist, or when a place named by a used column is not a field of our contracts. |
| INV-4 | `tests/fixtures/phase_a/export.yaml`: a made-up document in the form that Phase A publishes. One of its items is followed to an answer in step 5. |

## 4. Finished when (block A)

- Every ID above has a passing test, and each test failed first.
- The full test suite passes, with no old test changed, except tests that pin a list of codes or settings.
- The 46 hidden-company questions give the same results as before.

## 4b. Block B, step 2: confirmed numbers

Task 2, Dev 4. Status: **reviewed by the lead, 23 Dec 2026: go**. The answers and corrections of the review are in the text; 4b.7 keeps the decisions.

### 4b.1 The plan runner (`offline/engine_runner.py`)

It replaces `refusing_runner` where an approved question or a confirmed number exists. It implements the `PlanRunner` interface of `offline/replay.py`.

| ID | Requirement |
|---|---|
| PRN-1 | `EngineRunner(engine, store_connect, role=None).run(tenant_id, model_version, payload, as_of_date)` runs `payload["plan"]`, a stored `PlannedSubQuestion` of route `data`, on **exactly** the stored model version that is asked for, also when that version is not live. It returns `{"columns": [...], "rows": [[...]]}`. No AI is called. |
| PRN-2 | It uses the same steps as a question: dates and defaults (B6), checks (B7), then the engine and the gateway. A plan with one query, with a comparison (`compare`) and with several sides (`combine`) gives the same values as the question flow. |
| PRN-3 | `as_of_date` is "today" in the time zone of the area, for every time zone. The clock of the computer is never read. |
| PRN-4 | Every warehouse statement goes through the gateway: read-only, with an audit row. Each run has its own turn id. The result cache is not used. |
| PRN-5 | The check user has one role of that model version that sees all rows: `access_scope: all_rows`, all areas, no deny rule, no blocked and no masked column. `role` names it; without it the first such role by name is used. No such role, or a named role that is not one: refused with `no_full_access_role`. |
| PRN-6 | It fails closed. `PlanRunRefused(code)` for: no stored plan (`no_stored_plan`), a version that is not stored (`version_not_loaded`), a B6 or B7 refusal (its full code, for example `deferred_feature:having_derived`), an engine status that is not ok or empty (its code), a cut result (`result_truncated`). The error has a code and never a value. This includes a B7 refusal for a declared date, rule, value meaning or benchmark that is not built yet. B7 gets no question text; the question text of a made plan is neutral. |
| PRN-7 | The values can be compared: a decimal number is a number, a date is ISO text, and the rows have a fixed order that does not depend on the warehouse. Empty is a result with no rows; a total without data can also be one row with an empty value. |
| PRN-7b | Form of the rows. One query: the split values (sorted), then the measures. A comparison: the split values, then current, before and each asked difference, as in `to_compare_rows`. Several sides without a split: one row with the total of each side. |
| PRN-8 | The stored plan is in its own column, `approved_questions.plan`. It is not in `payload`, because the search gives `payload` to the AI. `create_candidate(..., plan=None)` stores it; `replay` adds it to the payload for the runner only. An approved question without a plan blocks the replay. |
| PRN-9 | Command line: `--runner phase_b.offline.engine_runner:RUNNER`. It is built on first use from the settings of the warehouse. A missing setting: `PlanRunRefused` with the name of the setting only, exit code 2. |

### 4b.2 Storing confirmed numbers (`offline/confirmed.py`)

| ID | Requirement |
|---|---|
| CNF-1 | `store(conn, tenant_id, number)` keeps one `ConfirmedNumber` (PLC-15) and returns its id. `retire(conn, tenant_id, number_id)` stops its use; nothing is deleted. The period is checked by `check_period(record)` of `phase_b.s1.beside`, not here: a period that is not finished at the data cutoff is refused with `period_not_closed` (CHK-21). `data_cutoff` is the last complete day, inclusive; `end` is exclusive, so it may be at most one day after the cutoff. The value is a `Decimal` and is never made a float: it is stored and compared exactly. |
| CNF-2 | Tables: `confirmed_numbers` and `confirmed_runs`, with forced row security. Only the admin connection writes them. The runtime role can read only `tenant_id` and `created_at` of `confirmed_numbers`: it needs them for PUG-1, and never sees a value. "Delete a client" removes both. |
| CNF-3 | A confirmed value is never in `confirmed_runs`, `publish_log`, a log line, an error text, the normal output of the command, or the model. |

### 4b.3 The check

| ID | Requirement |
|---|---|
| CNF-4 | `check(conn, tenant_id, version, runner)` calculates every active number of the client on that version, for its exact period, at the date `data_cutoff`. It returns a `CheckRun`: `run_id`, `status`, `results`. |
| CNF-5 | A result has: number id, measure, area, period, data cutoff, expected, found, status. `ok`: \|found − expected\| ≤ \|expected\| × `tolerance_pct` / 100. The limit itself is inside. With tolerance 0 only the noise of decimal numbers is allowed (the same limit as in `replay`). |
| CNF-6 | `wrong`: outside the limit, or no data was found. `not_run`: the runner refused; the result has the code. One failed number does not stop the others. |
| CNF-7 | `status` of the run: `passed` when every result is ok; `blocked` when one is not; `nothing_checked` when the client has no active number. The run is stored with ids, areas, states and codes only, and with the ids of the numbers that it calculated. |
| CNF-8 | The number is calculated in the areas that have the measure and all members of the filters, on the date of the measure (PLC-11), else on the main date of the area. No such area: `not_run` with `member_not_found`. Several areas: the number must be right in each one, with the default filters of that area; there is one result for each area. |
| CNF-9 | Command line: `confirm-add --tenant --file`, `confirm-retire --tenant --number`, `confirm-check --tenant --version --runner --out`. The screen shows ids, states and counts. The full report (measure, area, period, cutoff, expected, found, inside or not) goes only to `--out`. Inside the repository, `--out` and `--file` may only be in `tenants/`, `logs/` or `exports/`; outside it, any path is allowed. Git is not called. When the live version was never checked, `confirm-add` prints its number and the command that checks it, without a value. Without numbers the screen says "no confirmed numbers: nothing was checked". Exit code 3 when blocked. |

### 4b.4 The gate

| ID | Requirement |
|---|---|
| PUG-1 | **First version.** The lowest version of a client is served without a gate (as today) only when the client had no confirmed number at the time that this version was loaded. A number that is retired later, or before, still counts here (the runtime role cannot see the state). Else it waits for `publish`. So a version that is live today stays live, also when numbers are added later. |
| PUG-2 | While no version is served, the answer is `no_published_model`, as today. |
| PUG-3 | `publish(conn, tenant, 0, N)` publishes a version when the client has no live version. It needs no replay, because there is nothing to compare with. When a version is live, `0` is refused. |
| PUG-4 | Every `publish` of a client with active confirmed numbers needs a check run of that version, made after the version was loaded. The latest such run counts, and the numbers that it calculated must be the same set as the active numbers now: a number that was stored or retired during or after the check was not calculated by it, so the check must run again. A missing or old run cannot be overridden. This comes in addition to the replay. |
| PUG-5 | A `blocked` check run stops the version, and the live version keeps serving. An `Override` with name and reason accepts it; the log keeps `overridden`, the name and the reason, as today, and how many numbers were wrong and how many could not run (a number counts once; wrong in one area is wrong). An empty name or reason is refused. |
| PUG-6 | A client without active confirmed numbers: the gate of today, nothing more. |
| PUG-7 | The rule "which version is served" is in one place, `b1_load`. |

### 4b.5 The engine check (`offline/engine_check.py`)

| ID | Requirement |
|---|---|
| ECK-1 | `run_cases(cases, runner, ...)` runs fixed made-up cases (a stored plan, a date, the expected rows) and compares them as in CNF-5, with tolerance 0. It needs no published version and no confirmed number of a client. |
| ECK-2 | Cases: total of a closed period, total with a filter, breakdown, ratio, stock at the last day, comparison with the period before, numbers of two areas. The expected values come from hand-written SQL. |
| ECK-3 | It runs in the normal test suite, so on every engine change. |
| ECK-4 | A mistake in the engine that a test puts in on purpose (a period one day too long; a filter that is lost) is found, and the report names the case. |

### 4b.6 Finished when

Every ID above has a passing test that failed first, no old test is changed (except tests that pin a list of tables), and the measures hold: a wrong number stops a first and a second version; a right one passes; an old live version keeps serving; an accepted one is logged with name and reason.

### 4b.7 Decisions of the lead (23 Dec 2026)

| # | Question | Decision |
|---|---|---|
| 1 | Number of the migration (two tables, the column `approved_questions.plan`, the read right of CNF-2) | 010, one file |
| 2 | `ConfirmedNumber` has no area, but one measure can be in several areas with other default filters | CNF-8: right in every area that fits. The default filters of the area apply, as in a question. If the client counted without them, the number is reported as wrong. Accepted; the report names the area |
| 3 | PUG-1 depends on the order: the numbers of a new client must be stored **before** its first version is loaded. If not, that version is live at once, unchecked, as today. A stricter rule would hold the first version of every new client, but then a client without numbers does not work as today | The order rule. Also: `confirm-add` says when the live version was never checked |
| 4 | The approved questions that are stored today have no full plan, only area, members and filters, so no runner can run them | Accepted: a new column that the AI never sees; an old entry blocks the replay |
| 5 | A second version of a client without approved questions is blocked by the replay (`no_approved_questions`), also when all confirmed numbers are right | Accepted, no change: `allow_empty` with name and reason, as today |
| 6 | A number that could not be calculated (`not_run`): may a person accept it? | Yes, with name and reason. The log says how many were wrong and how many could not run |
| 7 | The brief says "when the engine changes". The repository has no automatic test run, so ECK-3 works only when somebody runs the tests | In the normal test suite. The lead runs it before each merge |
| 8 | A data cutoff is a date. Is that day complete? | Changed: yes, the cutoff is the last complete day. `end` (exclusive) may be at most one day after it: cutoff 31 March, `end` 1 April is right |
| 9 | `scripts/e2e_live_target.py` has its own copy of the rule "which version is served". It is not my file | Accepted. The lead changes the script after the merge |

## 5. Blocks B to F

Written before each block starts. The requirements in section 2 already bind them.
