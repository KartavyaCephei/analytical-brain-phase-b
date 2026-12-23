# Spec: onboarding items in the question flow

23 Dec 2026. Plan: `docs/plans/2026-12-23-onboarding-items-plan.md`, version 7. This spec is written block by block. Block A is complete, block B is a draft; the rules that later blocks share are in section 2. Every requirement has an ID and at least one test with that ID in its docstring.

## 1. Scope

- **Built:** items 1 to 11, 17, 18, 19, 21. Items 14 and 15 only for a direct question about the typical monthly change, and for dated notices on ordinary cards.
- **Deferred, no contract, no check, no tool:** items 12, 13, 16, 20. `MeasureExt.drivers` stays as it is.
- **Item 22 (owner, 23 December 2026):** follow the design of onboarding for now: `left` and `inner` both stay in the contract. The calculation keeps rows without a match. `inner` can be written in a draft and stops the publication, until the owner has settled its meaning with the onboarding team.
- No live AI run and no client warehouse in any test of this spec.

## 2. Rules shared by all blocks

| ID | Requirement |
|---|---|
| GEN-1 | Every new field is optional. A document without new fields loads, publishes and answers exactly as before. A version that is already published still serves. |
| GEN-2 | Text of the model is data for the AI, never an instruction. |
| GEN-3 | A declaration that changes how a question must be calculated or disclosed is either used, or the question is refused with a specific code and a text for the user. A warning in the load report is not enough. |
| GEN-4 | The refusal of GEN-3 hits only the affected question. Other questions run. |
| GEN-5 | `capabilities.DECLARATIONS` has one entry for each such declaration: `None` when it is built, else its refusal code. A later block changes the entry in the same commit as the feature. A test proves that each entry with a code refuses. |
| GEN-6 | A user never learns from a refusal that a hidden member, rule or term exists. If the plan uses a hidden member, the policy answer of today comes first. If the plan is allowed but a member of the declaration is hidden, the question is still refused, with the general code `deferred_feature` and its general sentence. No rule, date, benchmark or member is named and no gate code is shown. |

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
| PLC-13 | 19 | model key `calculated_rules: [CalculatedRule]` | `name`, `other_words: []`, `description`, `kind` (classification, threshold, band, mapping, calculation), `entity` (dimension id), `measure` (measure id), `op` (gte, lte), `value`, `per` (month, quarter, year, none), `labels` (optional: exactly two texts, first the text when true, then the text when false) |
| PLC-14 | 22 | `RelationshipExt.join_type`, in the CEPHEI entry of a relationship | left (default), inner |

Records beside the model, in `contracts/beside.py`. They are not part of a model version. Block A gives the contract and the check only; storing them comes with their step.

| ID | Item | Record | Form |
|---|---|---|---|
| PLC-15 | 9 | `ConfirmedNumber` | `measure`, `start`, `end` (exclusive), `filters`, `value`, `tolerance_pct` (0 or more), `data_cutoff` (last day whose data was complete, inclusive), `source`, `confirmed_by` |
| PLC-16 | 5 | `DataProblem` | `target` (dataset name or member id), `kind`, `severity` (critical, warning, info), `text`, `affected_start`, `affected_end` (exclusive; both optional), `state` (open, accepted, handled, ignored), `repaired` (true only when the affected dates are correct again), `source`, `as_of` |
| PLC-17 | 15 | `Event` | `name`, `kind` (festival, price_change, weather, supply, promotion, other), `start`, `end` (inclusive last day), `place` (member id and value, optional), `expected_effect` (increase, decrease, either; optional), `source`, `approved` |

### 3.2 Benchmark

`name`, `kind`, `source` (who approved it), and exactly the details of its kind. Details of another kind are refused. It is one class with a check, not one class for each kind.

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
| CHK-10 | A measure whose formula reads a column with value meanings, outside a count of rows or of filled cells (`COUNT(*)`, `COUNT(1)`, `COUNT(column)` without DISTINCT) | report line `value_meaning_in_measure:<measure>:<column>` |
| CHK-11 | Stored values without a meaning in a column that has value meanings | report line `value_without_meaning:<member>` with the number of such values, never a value |
| CHK-12 | `higher_is_better`, `desired_direction` and the Ossie direction do not agree | `direction_mismatch` |
| CHK-13 | A target has another unit than its measure, or another currency column. When the two are in different datasets: one has a currency column and the other has none | `benchmark_unit_mismatch` |
| CHK-14 | Two benchmarks of one measure have one name | `benchmark_repeated` |
| CHK-15 | The date of a measure is not a time dimension of every area that has the measure | `measure_date_not_in_view` |
| CHK-16 | `person_key` is not a field of the dataset | `member_not_found` |
| CHK-17 | `pii: mask` (as today) and `pii: allow_aggregate_only` | `deferred_feature:pii_mask`, `deferred_feature:pii_count_only`, until step 3 |
| CHK-18 | A calculated rule of kind band, mapping or calculation | `rule_kind_not_supported` |
| CHK-19 | `per: none` in a calculated rule | `rule_period_required` |
| CHK-20 | Two rules share a name or other word, or a word of a rule is also a glossary term whose links do not include the entity or the measure of the rule. A term without links is not a conflict | `rule_name_repeated` |
| CHK-21 | A record beside the model: wrong member; empty or reversed period (`end` exclusive: end not after start; `end` inclusive: end before start); the last day of a confirmed period is after `data_cutoff` | `member_not_found`, `period_invalid`, `period_not_closed` |

A refusal names fields and counts, never a data value. Whether the members of a rule can be asked together is checked in the step that builds the rules.

### 3.4 Publication guard

| ID | Requirement |
|---|---|
| PUB-1 | `LoadReport.blockers` (records with `code` and `name`) lists reasons that stop the publication but not the load. `publish` raises `LoaderRefusal("publish_blocked")` with all blockers, before it writes anything. The live version keeps serving. |
| PUB-2 | `join_type: inner` gives the blocker `join_type_inner_undecided` with the name of the link. `left` or no value: no blocker, and the Cube model is byte for byte the same as today. |

### 3.5 Gates at question time (GEN-3 until the feature is built)

Checked in `b7_validate`, after policy and personal data, for the routes that ask the warehouse.

| ID | Declaration | The question is refused when | Code |
|---|---|---|---|
| GAT-1 | `MeasureExt.date` | a used measure declares a date, the plan has a period, a time grain or a comparison (also from a default of the area), and the plan uses another date. A filter on another date column is also a period. `all_time` without grain and comparison is no period | `declared_date_not_supported` |
| GAT-2 | `calculated_rules` | all content words of the name, of an other word or of a label of a rule are in the question, and no used measure has these words in its own name, label or synonyms | `calculated_rule_not_supported` |
| GAT-3 | `dirty_value_map` | a used dimension has value meanings, as split, as filter, in a rank or in a list of values. A default filter of the area is not a use: the model wrote it, in stored values | `value_meaning_not_supported` |
| GAT-4 | typed benchmark | the content words of the name of a typed benchmark of a used measure are in the question | `benchmark_not_supported` |

- **Which text (GAT-2, GAT-4).** B7 gets the whole question and the parts (`question_span`) of all cards of the turn. A card is refused when its own part has the words. It is also refused when the whole question has the words and either its part is not a literal part of the question, or no other card's part has the words. So a planner that leaves the word out of the part cannot pass the gate.
- Without a question text only the part of the card is used.
- Content words are compared without case, order, stop words and a simple English plural ending. "Active customer" is the rule "active customers"; "inactive customers" is not.
- A definition question ("what does active customer mean?") does not ask the warehouse and is not refused.
- The text for the user names the rule, date, column or benchmark by its business name, and only if the user may see it.
- **How the card shows it.** The gate codes are not added to `NotCoveredReason`, because that list is part of what the planner reads. The card has the reason `deferred_feature`, the detail `deferred_feature:<gate code>`, and the text for the user in `narrative_notice`. Each code has a sentence in `capabilities.REFUSALS`.
- **Known limit until the rules are built:** a follow-up that only refers back ("and by region?") after a refused question has no rule word in its text. The gate cannot see it. REL-4 closes this.

### 3.6 Inventory

| ID | Requirement |
|---|---|
| INV-1 | `tests/fixtures/phase_a/fields.json`: every table and column of Phase A at a named commit, made by `scripts/phase_a_manifest.py` from the migrations of Phase A. It is not written by hand. |
| INV-2 | `tests/fixtures/phase_a/inventory.json`: one decision for each column: used (with our place), deferred, or excluded (with a reason), and whether Phase A publishes it. |
| INV-3 | A test fails when a column has no decision, when a decision names a column that does not exist, or when a place named by a used column is not a field of our contracts. |
| INV-4 | `tests/fixtures/phase_a/export.yaml`: a made-up document in the form that Phase A publishes at the same commit (`generate_ossie_yaml`: list `semantic_model`, numbers at model level, `dialects` in expressions, extra data as JSON text in `custom_extensions`). `published` in the inventory means that the value of the column reaches this document; a test follows every published column to its place. One of its items is followed to an answer in step 5. |

## 4. Finished when (block A)

- Every ID of sections 2 and 3 has a passing test, and each test of new behaviour failed first. REL-1 to REL-4 are tested in the steps that build them; until then their questions are refused.
- The full test suite passes, with no old test changed, except tests that pin a list of codes or settings.
- The 46 hidden-company questions give the same results as before.

## 4b. Block B, step 2: confirmed numbers

Task 2, Dev 4. Status: **reviewed by the lead, 23 Dec 2026: go**. The answers and corrections of the review are in the text; 4b.7 keeps the decisions.

### 4b.1 The plan runner (`offline/engine_runner.py`)

It replaces `refusing_runner` where an approved question or a confirmed number exists. It implements the `PlanRunner` interface of `offline/replay.py`.

| ID | Requirement |
|---|---|
| PRN-1 | `EngineRunner(engine, store_connect, role=None).run(tenant_id, model_version, payload, as_of_date)` runs `payload["plan"]`, a stored `PlannedSubQuestion` of route `data`, on **exactly** the stored model version that is asked for, also when that version is not live. It returns `{"columns": [...], "rows": [[...]]}`. No AI is called. |
| PRN-2 | It uses the same steps as a question: dates and defaults (B6), checks (B7), then the engine and the gateway. A plan with one query, with a comparison (`compare`) and with several sides (`combine`) gives the same values as the question flow. The dates of the measures are split before B6 (`flow/dates.split`), as in a question; a split into several plans is refused with `date_split_not_supported` until its form is decided. |
| PRN-3 | `as_of_date` is "today" in the time zone of the area, for every time zone. The clock of the computer is never read. |
| PRN-4 | Every warehouse statement goes through the gateway: read-only, with an audit row. Each run has its own turn id. The result cache is not used. |
| PRN-5 | The check user has one role of that model version that sees all rows: `access_scope: all_rows`, all areas, no deny rule, no blocked and no masked column. `role` names it; without it the first such role by name is used. No such role, or a named role that is not one: refused with `no_full_access_role`. |
| PRN-6 | It fails closed. `PlanRunRefused(code)` for: no stored plan (`no_stored_plan`), a version that is not stored (`version_not_loaded`), a B6 or B7 refusal (its full code, for example `deferred_feature:having_derived`), an engine status that is not ok or empty (its code), a cut result (`result_truncated`). The error has a code and never a value. This includes a B7 refusal for a declared date, rule, value meaning or benchmark that is not built yet. B7 gets no question text; the question text of a made plan is neutral. A lookup of a filter value that fails or is refused is refused with its code; it is never "no value matches" (the same holds in a question: the card is the error card of a failed query). A limit of the question itself (not a ranking) is removed, because with equal values at the cut its rows are not fixed: all rows are compared, and only the row limit of the engine gives `result_truncated`. |
| PRN-7 | The values can be compared: a decimal number is a number, a date is ISO text, and the rows have a fixed order that does not depend on the warehouse. Empty is a result with no rows; a total without data can also be one row with an empty value. |
| PRN-7b | Form of the rows. One query: the split values (sorted), then the measures. A comparison: the split values, then current, before and each asked difference, as in `to_compare_rows`. Several sides without a split: one row with the total of each side. |
| PRN-8 | The stored plan is in its own column, `approved_questions.plan`. It is not in `payload`, because the search gives `payload` to the AI. `create_candidate(..., plan=None)` stores it; `replay` adds it to the payload for the runner only. An approved question without a plan blocks the replay. `propose_from_verdict` takes the plan from the saved turn, which holds it only for a card with one query and no comparison. The runtime role can add a plan with a new question, but cannot change one. |
| PRN-8b | A question that the runner refuses is stored with its id, code and version; the others still run, and the replay is blocked. A question with no data on both versions is not compared: it is counted apart ("empty on both sides"). A replay that compared nothing is blocked, also without approved questions; `allow_empty` with a name and a reason lets it pass, and both are stored. |
| PRN-9 | Command line: `--runner phase_b.offline.engine_runner:RUNNER`. It is built on first use from the settings of the warehouse. A missing setting: `PlanRunRefused` with the name of the setting only, exit code 2. |

### 4b.2 Storing confirmed numbers (`offline/confirmed.py`)

| ID | Requirement |
|---|---|
| CNF-1 | `store(conn, tenant_id, number)` keeps one `ConfirmedNumber` (PLC-15) and returns its id. `retire(conn, tenant_id, number_id)` stops its use; nothing is deleted. The period is checked by `check_period(record)` of `phase_b.s1.beside`, not here: a period that is not finished at the data cutoff is refused with `period_not_closed` (CHK-21). `data_cutoff` is the last complete day, inclusive; `end` is exclusive, so it may be at most one day after the cutoff. The value is a `Decimal` and is never made a float: it is stored and compared exactly. A value beyond 10^100 is refused with `value_out_of_range`. |
| CNF-2 | Tables: `confirmed_numbers` and `confirmed_runs`, with forced row security. Only the admin connection writes them. The runtime role can read only `tenant_id` and `created_at` of `confirmed_numbers`: it needs them for PUG-1, and never sees a value. "Delete a client" removes both. |
| CNF-3 | A confirmed value is never in `confirmed_runs`, `publish_log`, a log line, an error text, the normal output of the command, or the model. |

### 4b.3 The check

| ID | Requirement |
|---|---|
| CNF-4 | `check(conn, tenant_id, version, runner)` calculates every active number of the client on that version, for its exact period, at the date `data_cutoff`. It returns a `CheckRun`: `run_id`, `status`, `results`. |
| CNF-5 | A result has: number id, measure, area, period, data cutoff, expected, found, status. `ok`: \|found − expected\| ≤ \|expected\| × `tolerance_pct` / 100. The limit itself is inside. The noise of decimal numbers (the same limit as in `replay`) comes on top, so with tolerance 0 only the noise is allowed. |
| CNF-6 | `wrong`: outside the limit, or no data was found. `not_run`: the runner refused; the result has the code. One failed number does not stop the others. |
| CNF-7 | `status` of the run: `passed` when every result is ok; `blocked` when one is not; `nothing_checked` when the client has no active number. The run is stored with ids, areas, states and codes only, and with the ids of the numbers that it calculated. |
| CNF-8 | The number is calculated in the areas that have the measure and all members of the filters, on the date of the measure (PLC-11), else on the main date of the area. No such area: `not_run` with `member_not_found`. Several areas: the number must be right in each one, with the default filters of that area; there is one result for each area. |
| CNF-9 | Command line: `confirm-add --tenant --file`, `confirm-retire --tenant --number`, `confirm-check --tenant --version --runner --out`. The screen shows ids, states and counts. The full report (measure, area, period, cutoff, expected, found, inside or not) goes only to `--out`. Inside the repository, `--out` and `--file` may only be in `tenants/`, `logs/` or `exports/`; outside it, any path is allowed. Another clone or worktree of this project has the same rule, and a path inside any other repository is refused (found by `.git` in a parent folder). Git is not called. When the live version was never checked (a run without numbers is not a check), `confirm-add` prints its number and the command that checks it, without a value. Without numbers the screen says "no confirmed numbers: nothing was checked". Exit code 3 when blocked. `replay --allow-empty --reason R` is decision 5 of 4b.7; the name is the login user. |

### 4b.4 The gate

| ID | Requirement |
|---|---|
| PUG-1 | **First version.** The lowest version of a client is served without a gate (as today) only when the client had no confirmed number at the time that this version was loaded. A number that is retired later, or before, still counts here (the runtime role cannot see the state). Else it waits for `publish`. So a version that is live today stays live, also when numbers are added later. The runtime role cannot choose the time of a version, and no version is below 1. A number and a version of one client are stored under the same lock, with the time of the insert, so their order is always clear. |
| PUG-2 | While no version is served, the answer is `no_published_model`, as today. |
| PUG-3 | `publish(conn, tenant, 0, N)` publishes a version when the client has no live version. It needs no replay, because there is nothing to compare with. When a version is live, `0` is refused. In every other case `from` must be the live version, and the new version must be higher. |
| PUG-4 | Every `publish` of a client with active confirmed numbers needs a check run of that version, made after the version was loaded. The latest such run counts, and the numbers that it calculated must be the same set as the active numbers now: a number that was stored or retired during or after the check was not calculated by it, so the check must run again. A missing or old run cannot be overridden. This comes in addition to the replay. |
| PUG-5 | A `blocked` check run stops the version, and the live version keeps serving. An `Override` with name and reason accepts it; the log keeps `overridden`, the name and the reason, as today, and how many numbers were wrong and how many could not run (a number counts once; wrong in one area is wrong). An empty name or reason is refused. The refusal and the result of an override show every reason of the replay and of the check, with the counts (wrong; could not run, by code). |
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

## 5. Block B, step 3: personal data (item 18)

Draft of the lead, 23 Dec 2026. Work starts after the owner approves block A. Security hotspot: the strongest review.

**Protected column:** `pii` is `mask` or `allow_aggregate_only`. `hide` and `allow` stay as they are.

### 5.1 Model

| ID | Requirement |
|---|---|
| PRV-1 | `DimensionExt.mask_form`: `first_letter` or `full`. Default `full`, the safe one. `first_letter` shows the first character and "•••", `full` shows only "•••". This is the form of onboarding: first letter for names, nothing readable for the rest. We do not take over its hashed values, because a hash means nothing to a user. |
| PRV-2 | `pii: mask` and `pii: allow_aggregate_only` load and publish. This replaces CHK-17. |
| PRV-3 | Load check: a formula of a number may read a protected column only inside COUNT or COUNT(DISTINCT). Else `measure_shows_personal_data`. |
| PRV-4 | Load check: a protected column cannot be a time column, and cannot be used by a default filter of an area, or by a filter, split or peer group of a benchmark. Else `personal_data_not_allowed_here`. The same holds for the filters of a confirmed number and the place of an event. |
| PRV-5 | Load check: a `person_key` with several different names is a report line `person_key_not_unique:<member>` with the count, never a value. |

### 5.2 Questions

| ID | Requirement |
|---|---|
| PRV-6 | **Mask, as a split:** allowed when the column has a `person_key`. The database groups by the key and returns the masked text. Two people with the same masked name, or the same real name, stay two rows. Without a key: refused, `masked_list_needs_key`. |
| PRV-7 | The masked text is made in the SQL. The real value is never in a result of the warehouse. The key is dropped directly after the query and replaced by a row number, before rows go to an answer, the store, a log or an AI prompt. |
| PRV-8 | **Count only, as a split:** refused, `personal_data_count_only`. Its count is allowed. |
| PRV-9 | **Filter, search, sort, list of values** on a protected column: refused, `personal_data_no_filter`. This includes "is empty". Code never looks the value up, so the answer is the same whether the person exists or not. |
| PRV-10 | A masked split inside a comparison of two sides is refused, `masked_comparison_not_supported`. A ranking by a number ("top 10 customers") is allowed. |
| PRV-11 | Values of protected columns never enter the value index, the live value search, the search cards or the vocabulary of the writer. The code tests "is not allow", not a list of kinds, so that a new kind is protected by default. |
| PRV-12 | "Why" never uses a protected column as a split (as today). |

### 5.3 Small groups

| ID | Requirement |
|---|---|
| PRV-13 | **Protected count:** a COUNT(DISTINCT) of a protected column or of a `person_key`. |
| PRV-14 | **Smallest group N:** `min_group_size` when it is greater than 1. Else 5 when the model has a protected column (the lead continues with 5; the owner can change it). Else 1, as today. |
| PRV-15 | A protected count from 1 to N-1 is replaced by "fewer than N" directly after the query, before an answer, the store, a log or an AI prompt. 0 stays 0. |
| PRV-16 | Each value calculated from a replaced count (difference, change, ratio, share) is replaced too. A chart shows no point for it. |
| PRV-17 | A filter on a protected count with a limit that separates groups below N ("towns with exactly 1 customer") is refused, `small_group_filter`. |
| PRV-18 | The answer says that small groups are not shown. The writer gets the text "fewer than N", never the number. |
| PRV-19 | Result cache: the raw rows of a statement with a `person_key` or a protected count are never cached. |
| PRV-20 | COUNT(*), and a count of the row key, on a table whose row key is a `person_key`, is a protected count too. A column joined by a declared relationship to a `person_key` is a `person_key` too. |
| PRV-21 | A `person_key` that is also a split is protected like `allow_aggregate_only`. |
| PRV-22 | Load check: a second field that reads a protected column must be protected too. A row right, a deny rule, a currency column or a unit column cannot use a protected column. Else `personal_data_not_allowed_here`. A row right on the `person_key` stays allowed. |
| PRV-23 | PRV-3 in detail: the protected column is the direct argument of COUNT or COUNT(DISTINCT), or the THEN value of a CASE without ELSE inside it. It is never in the condition of a CASE. `COUNT(DISTINCT CASE WHEN status = 'open' THEN person_key END)` is allowed and is a protected count. |
| PRV-24 | PRV-17 in detail: a filter on a protected count is refused when its result is not the same for every count from 1 to N-1. Sorting and ranking by a protected count are allowed. |
| PRV-25 | A ratio or average that uses a protected count from 1 to N-1 is hidden (PRV-16). |
| PRV-26 | A blank name shows "(no value)". The order of masked rows never follows the real name or the key, also not for equal numbers. |
| PRV-27 | A refusal of this section is a card `not_covered`: the detail names the code, the text is in the notice. A replaced count is the text "fewer than N" in its cell; a value calculated from it is empty in the numbers and shown as "not shown". |

**Known limit:** a user can sometimes find a small group by subtracting two totals. Code makes this harder, not impossible.

**Known limits, accepted:** a sum of a group with one person shows the value of that person; a masked list with a filter on a town shows one row for each person of the town; a name that the user types is in the question, so it reaches the planner and the stored chat; the order of small groups is visible when a ranking uses a protected count.

### 5.4 Tests

- Both databases have invented people: two with the same name, two with the same masked name, one group of 1 person.
- One marker test: the invented real names and keys are searched in the answer, the stored rows, the query log, the trace and every AI prompt. None may be found.
- Each refusal gives the same text for a person who exists and one who does not.
- A model without protected columns gives the same Cube model, byte for byte.

## 7. Blocks C to F: see `2026-12-23-onboarding-items-block-C.md` and `-block-D.md`

Written before each block starts. The requirements in section 2 already bind them.

## 6. Task 4: new search method

23 Dec 2026. Scope is plan section 4b and the Dev 1 round 1 brief.
A name means a member. An area means a view. Section 2 applies.
No new glossary, calculation, date, personal-data or RCA feature is built here.

| ID | Requirement |
|---|---|
| SRCH-1 | Prefix each question with the configured BGE query instruction, exactly once, for both meaning searches. Do not prefix stored member text or short names. Lexical searches receive the original normalized question. |
| SRCH-2 | Store separate vectors for the name, label and each synonym of a member, scoped to tenant and model version. Deduplicate identical terms. Compare the question with each term. The highest term similarity counts once for that member. Rebuilding one version replaces only that version's term vectors. |
| SRCH-3 | Add fuzzy word search using pg_trgm. Join its results with full-text, exact, full-card meaning and short-name meaning results. Fuse ranked lists with RRF. Each member counts once per list. |
| SRCH-4 | Start with the best 15 members from the joined lists, plus all exact matches. Add all allowed members of the best 3 areas, chosen from ranked member hits. Do not use area descriptions to choose the areas. A member may belong to several areas. |
| SRCH-5 | With at most 4 content words, add up to 3 measures from each of up to 10 further areas. Use the lab's content-word and breadth definitions. Do not add this breadth to longer questions. Preserve alternatives for the planner; code must not choose their meaning. |
| SRCH-6 | Every list filters tenant, version and allowed member ids in SQL before ranking and LIMIT. Area lists and expansion show only areas the user may use and members visible through those areas. A blocked member never reaches the reranker, planner, tool output or trace. |
| SRCH-7 | Put an allowed-area directory in the planner context. It identifies areas and gives allowed example members. Model text remains quoted data. Area descriptions and when-to-use text may guide the second try, but never vote in first-pass area ranking. |
| SRCH-8 | Add a read-only get_area_members tool. It accepts one or two area names from that directory and returns their allowed member definitions. It can expand once per planned question. Reject empty, unknown, hidden or more-than-two requests with the same neutral refusal. No hidden name appears in it. The existing lookup, token and time limits still apply. |
| SRCH-9 | Exact matches stay first, including with the reranker on. A follow-up keeps the allowed members of its earlier plan. Recheck current policy. The existing bounded context packing still applies to initial and expanded context. |
| SRCH-10 | Previously published versions with no short-name vectors still answer using the other lists. A missing term index is not a reason to refuse a question. Do not require re-publication. |
| SRCH-11 | Measure the product with its reranker on and off. Preserve exact matches, retained session members and area expansion. Report coverage, estimated prompt tokens and rerank time for each question and each mode. The owner decides whether the reranker stays. |
| SRCH-12 | On unchanged sets 1 to 4, all required members, or all members of one approved alternative, must reach the bounded B4 prompt for at least 739 of 790 questions. No set may be below the published old-search counts 172/240, 170/200, 177/200 and 125/150. Also measure this branch's pre-change product baseline and report any difference from the lab. |
| SRCH-13 | Record per-question coverage, mode, prompt-token estimate and elapsed time in a synthetic test report. Estimate tokens with the same configured characters-per-token rule as product context packing. Report summaries for sets 1 to 6. A missing local model makes the real-model measurement explicitly unavailable, never a passing acceptance result. |
| SRCH-14 | Tests use synthetic catalogs, unchanged supplied questions and fake planners. No live LLM, client warehouse, network model download, secrets or query-log input. Frozen corpus hashes detect accidental changes. |

### Reviewable test interfaces

The proposed new index helpers are cards.short_name_search and cards.fuzzy_search.
They follow vector_search and fts_search argument and return conventions respectively.
get_area_members takes an areas list. Its bounded result has members with member_id and definition.
The area directory key in the quoted B4 context is areas.
These names are proposed by this draft; they add no contract field or production implementation.

### Measures and limits for the failing-test step

Before the run, measure requirement checks passed/failed, hidden members exposed (target zero),
and immutable corpus counts/hashes. Acceptance measurement uses product B3/B4/index functions,
not the lab's retrieval algorithm. It logs every question before asserting aggregate targets.
Local embedding/reranking models may be used only from an existing offline cache.
Database tests use the repository lock and disposable test database.
A migration number for persisted short-name vectors must come from the lead before implementation.
This draft does not allocate or create a migration.

### Review decisions, 23 Dec 2026

Use 60 results per ranked list. Choose areas before reranking with ask_lab.best_areas.
For multi-area members prefer the area holding most of the best 15 members, with the lab's lexical tie-break.
Short-question breadth ranks measures by short-name similarity plus 0.05 times fuzzy score.
Fuzzy score counts content words longer than 3 letters with a card word matching at 0.45.
Keep full text as a separate list and measure its effect.
Embed prefixed and plain questions in one call. S3 and the unchanged 0.70 refusal gate use the plain vector.
A weak fuzzy hit alone must not bypass refusal. Report refusals with and without answerable truth.
B3 and search_catalog share one search function. The one-shot area tool orders by joined rank,
stays inside the context token budget and returns truncated=true if any requested definition was cut.
Migration 009 creates member_name_vectors with forced RLS. Plain runtime SQL cannot read
without a tenant or across tenants.
Acceptance runs only with PHASE_B_ITEMS4_MEASURE=1 and writes durable reports in logs/.
Run frozen pre-change product source beside the new product. Compare against both baseline and lab floors.
Report coverage, tokens, refusals and ambiguity before/after, reranker on/off, plus
all-meanings and two-or-more-meanings totals for sets 5 and 6. Do not treat a skipped measurement as passed.
