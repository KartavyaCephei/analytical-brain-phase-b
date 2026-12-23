# Dev 1 (Codex), round 1: new search method (task 4)

Read `docs/briefs/items/README.md` first. Your folder: `C:\Kartavya_Cephei\phase_b_codex`.

**Goal.** The names that a question needs reach the AI more often. The method is in section 4b of the plan. It was tested with scripts only; build it in the product.

**Test material (read only):** `C:\Kartavya_Cephei\Cephei-Phase-B-v1.1\reports\retrieval_test`: `RESULTS.md`, `lab.py` (functions `better`, `areas`, `whole`), `breadth.py`, sets 1 to 6. All of it is made-up data. Bring the sets that your test needs into `tests/fixtures/`.

**Build**
1. The prefix of the meaning model for the question, not for the names.
2. A second meaning list over each short name alone (name, label, synonym). The best name counts for the member. It needs its own stored vectors.
3. Fuzzy word search. The database has `pg_trgm`.
4. Join all lists; the best 15 names, plus all names of the best 3 business areas.
5. A question with at most 4 content words: also 3 numbers from each of 10 more areas.
6. Second try: the AI may name one or two areas from the area list, one time in a question. Code gives it the names of these areas.

**Must stay**
- Only names and areas that the user may see, in every list, also in the area list and in the second try. The filter is in the SQL, before the limit.
- Exact names always come in. A follow-up keeps the names of the earlier plan. The size limit of the context holds.
- A member can be in several areas.
- A model version that was published before has no vectors of short names. It must still answer.
- The re-ranker: measure the product with and without it. Report both; the owner decides.

**Finished when:** the product code finds at least 739 of the 790 questions of sets 1 to 4, and no set is worse than the search of today; a user with few rights never gets a hidden name; tokens for each question are logged. If the product gives another result than the scripts, report it. Do not change the questions.

**Your files:** `phase_b/index/cards.py`, `index/embed.py`, `flow/b3_*.py`, `flow/b4_plan.py`, `flow/b4_tools.py`, `config.py`, new tests. Glossary terms are not in this task; they come in task 5.
