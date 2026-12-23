# Dev 2 (OpenCode), round 1: test companies with the new items (task T1)

Read `docs/briefs/items/README.md` first. Your folder: `C:\Kartavya_Cephei\phase_b_opencode`.
Do not open `C:\Kartavya_Cephei\v11_hidden_company`. It is kept secret from all builders, so that the last test is fair.

**Goal.** The later tasks need made-up companies that use the new items, with results that are certainly right.

**Build.** Extend the companies in `tests/fixtures/companies/`. The fields are in the spec, section 3.1 and 3.2.

| Company | Gets |
|---|---|
| shop | Value meanings (two stored codes for "Cancelled", one code without a meaning); an order date and a delivery date with one number for each; a rule "active customer" (at least N orders in a month); a target per region and month; one customer with cancelled orders in two regions |
| hospital | Personal data: a masked name, two different people with the same masked name, a column that may only be counted; a small group of fewer than 5 people |
| bank | Levels: region, state, city, with one city name in two states; a good direction "decrease" |
| subscription | Data problems: open, repaired, and one that touches only a part of a month; a dated notice for one place; typical monthly change |
| multi_country | Glossary: an abbreviation, a term with two linked numbers; labels, "use for / not for", meaning of one row; targets in another currency |

**Rules**
- Keep the old model files of the companies as they are. Put the new version beside them (`model_items.yaml`), so that no old test changes. Add rows only in a way that does not change an old expected result; if that is not possible, use new tables.
- For each new item: 2 to 4 questions with the expected result, written as SQL by hand and run in the test database. Save the SQL beside the result.
- The model files load only after task 1 is merged. Until then, write the data, the SQL and the results, and test these.

**Finished when:** the data builds; each expected result has its hand-written SQL and the test runs that SQL again; all old company tests pass without a change.

**Your files:** `tests/fixtures/companies/`, one new test file.
