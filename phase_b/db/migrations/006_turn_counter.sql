-- Step 4c: the per-turn warehouse statement counter lives in the store (spec 7.3 #2), so every
-- process and worker shares one count per (tenant, turn). Same RLS pattern as 001_schema.sql.
-- The runtime role may SELECT, INSERT, UPDATE and DELETE its own tenant's rows (DELETE: age-based
-- cleanup, turn_counter.cleanup, owner 19 Dec 2026); no TRUNCATE. FORCE RLS limits DELETE to own rows.
SET LOCAL ROLE phase_b_owner;

CREATE TABLE phase_b.turn_statements (
  tenant_id text NOT NULL,
  turn_id text NOT NULL,
  statements int NOT NULL CHECK (statements >= 0),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, turn_id)
);
ALTER TABLE phase_b.turn_statements ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.turn_statements FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.turn_statements FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

GRANT SELECT, INSERT, UPDATE, DELETE ON phase_b.turn_statements TO phase_b_app;

RESET ROLE;
