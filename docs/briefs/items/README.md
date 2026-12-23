# Rules for every task of the onboarding items

Read first: `CLAUDE.md`, `docs/plans/2026-12-23-onboarding-items-plan.md`, `docs/specs/2026-12-23-onboarding-items-spec.md` (section 2 binds every task), `docs/plans/2026-12-23-team-split.md` (which files are yours).

**Steps of a task**
1. Make the branch `items-<task>` from the newest `onboarding-items`.
2. Write the requirements of your task as a short spec section, with IDs. If something is unclear or contradicts the code, ask the lead. Do not guess.
3. Write the failing tests. Stop, and send the lead: the spec section, the list of tests, and the raw test output.
4. After the review: write the code until the tests pass. Nothing more than the task asks for.
5. Send the lead: what changed, the raw test output, what is not done, and every doubt. The lead reviews and merges.

**Tests**
- Command: `PHASE_B_LIVE_LLM=0 uv run --no-sync pytest <files> -q --tb=line -p no:cacheprovider`. Never print a connection string.
- A folder without `.env` runs no database tests: a test run without `PHASE_B_APP_PASSWORD` changes the password of the shared role.
- A new database file (migration) gets its number from the lead.
- Expected numbers come from hand-written SQL, never from our engine.

**Never:** a live AI run, a client warehouse, facts or names of a real client, secrets in output or in git, a change in the onboarding repository, new "why" (RCA) parts (items 12, 13, 16, 20), the `inner` link (item 22).
