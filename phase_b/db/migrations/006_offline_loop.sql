-- Step 6: offline loop tables (verdicts F1, replay runs F4, publish log F5). Runs as owner.
SET LOCAL ROLE phase_b_owner;

CREATE TABLE phase_b.verdicts (
  tenant_id text NOT NULL,
  verdict_target_id text NOT NULL,           -- one verdict per answer card
  turn_id text NOT NULL,
  user_id text NOT NULL,
  verdict text NOT NULL CHECK (verdict IN ('correct','wrong_member','wrong_time','wrong_number',
    'should_clarify','policy_leak','not_covered_ok','not_covered_wrong')),
  note text,
  PRIMARY KEY (tenant_id, verdict_target_id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE phase_b.turn_ratings (
  tenant_id text NOT NULL,
  turn_id text NOT NULL,
  user_id text NOT NULL,
  rating int NOT NULL CHECK (rating BETWEEN 1 AND 5),
  PRIMARY KEY (tenant_id, turn_id, user_id),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE phase_b.replay_runs (
  tenant_id text NOT NULL,
  run_id text NOT NULL,
  from_version int NOT NULL,
  to_version int NOT NULL,
  as_of_date date,
  profile text,                              -- name of the test policy profile used
  status text NOT NULL CHECK (status IN ('passed','blocked')),
  compared int NOT NULL DEFAULT 0,
  skipped int NOT NULL DEFAULT 0,
  regressions jsonb NOT NULL DEFAULT '[]',   -- question ids and the two result hashes, no values
  PRIMARY KEY (tenant_id, run_id),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE phase_b.publish_log (
  tenant_id text NOT NULL,
  id bigint GENERATED ALWAYS AS IDENTITY,
  from_version int NOT NULL,
  to_version int NOT NULL,
  run_id text,
  outcome text NOT NULL CHECK (outcome IN ('published','blocked','overridden')),
  actor text,
  reason text,
  PRIMARY KEY (tenant_id, id),
  created_at timestamptz NOT NULL DEFAULT now()
);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['verdicts','turn_ratings','replay_runs','publish_log'] LOOP
    EXECUTE format('ALTER TABLE phase_b.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE phase_b.%I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY tenant_isolation ON phase_b.%I FOR ALL TO phase_b_app
      USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
      WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))$p$, t);
  END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON phase_b.verdicts, phase_b.turn_ratings TO phase_b_app;
-- replay_runs and publish_log gate the publish: the app role gets no access at all. Only the
-- admin CLI writes them, so the runtime (API) cannot forge a "passed" replay.

RESET ROLE;
