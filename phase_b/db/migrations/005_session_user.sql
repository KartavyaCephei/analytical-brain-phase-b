-- Step 4a (D4): bind S4 sessions to (tenant_id, user_id).
-- The table is empty in every environment so far. ADD COLUMN ... NOT NULL without a default fails
-- loudly if any row exists; there is no silent backfill. RLS (FORCE) and the table grants of
-- 001_schema.sql are table-level and stay as they are.
SET LOCAL ROLE phase_b_owner;

ALTER TABLE phase_b.session_turns ADD COLUMN user_id text NOT NULL;
CREATE INDEX session_turns_tenant_session_user_idx
  ON phase_b.session_turns (tenant_id, session_id, user_id, created_at);

RESET ROLE;
