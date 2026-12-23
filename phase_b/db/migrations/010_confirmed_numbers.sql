-- Task 2 (spec 4b): stored plans of approved questions, confirmed numbers and their check runs. Runs as owner.
SET LOCAL ROLE phase_b_owner;

-- PRN-8: the full plan for the runner. Not in `payload`: the search gives `payload` to the AI.
ALTER TABLE phase_b.approved_questions ADD COLUMN plan jsonb;
-- The runtime role approves (payload) and retires (status); it cannot change the plan, text or date of a stored question.
REVOKE UPDATE ON phase_b.approved_questions FROM phase_b_app;
GRANT UPDATE (payload, status) ON phase_b.approved_questions TO phase_b_app;

CREATE TABLE phase_b.confirmed_numbers (
  tenant_id text NOT NULL,
  number_id text NOT NULL,
  record jsonb NOT NULL,                     -- one ConfirmedNumber; holds the client's value
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
  retired_at timestamptz,
  PRIMARY KEY (tenant_id, number_id),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  CHECK ((status = 'retired') = (retired_at IS NOT NULL))
);
CREATE TABLE phase_b.confirmed_runs (
  tenant_id text NOT NULL,
  run_id text NOT NULL,
  model_version int NOT NULL,
  status text NOT NULL CHECK (status IN ('passed','blocked','nothing_checked')),
  number_ids text[] NOT NULL DEFAULT '{}',   -- the numbers that this run calculated (PUG-4)
  results jsonb NOT NULL DEFAULT '[]',       -- ids, areas, states and codes; never a value
  PRIMARY KEY (tenant_id, run_id),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- PUG-1 and PUG-4 compare these times, so they are the moment of the insert, not the start of the transaction. The loader
-- and `confirmed.store` insert under the same lock of the tenant: the order of the times is the order of the inserts.
ALTER TABLE phase_b.model_versions ALTER COLUMN created_at SET DEFAULT clock_timestamp();
-- PUG-1: the runtime role cannot choose the time of a version, and no version comes before the first one (1).
REVOKE INSERT ON phase_b.model_versions FROM phase_b_app;
GRANT INSERT (tenant_id, version, manifest) ON phase_b.model_versions TO phase_b_app;
ALTER TABLE phase_b.model_versions ADD CONSTRAINT model_versions_from_1 CHECK (version >= 1);

-- Questions with no data on both versions; who allowed a replay that compared nothing, and why.
ALTER TABLE phase_b.replay_runs
  ADD COLUMN empty int NOT NULL DEFAULT 0,
  ADD COLUMN actor text,
  ADD COLUMN reason text;

-- PUG-5: what a person accepted; counts only
ALTER TABLE phase_b.publish_log
  ADD COLUMN check_run_id text,
  ADD COLUMN numbers_wrong int,
  ADD COLUMN numbers_not_run int;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['confirmed_numbers','confirmed_runs'] LOOP
    EXECUTE format('ALTER TABLE phase_b.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE phase_b.%I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY tenant_isolation ON phase_b.%I FOR ALL TO phase_b_app
      USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
      WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))$p$, t);
  END LOOP;
END $$;

-- CNF-2: the runtime needs to know only that a number was stored, and when (PUG-1). It never reads a value and
-- writes nothing; it has no right at all on confirmed_runs.
GRANT SELECT (tenant_id, created_at) ON phase_b.confirmed_numbers TO phase_b_app;

RESET ROLE;
