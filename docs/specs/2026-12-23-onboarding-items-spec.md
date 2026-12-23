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

## 5. Blocks B to F

Written before each block starts. The requirements in section 2 already bind them.
