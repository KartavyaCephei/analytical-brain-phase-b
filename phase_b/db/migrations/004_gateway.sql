-- Step 3a: gateway audit detail and result cache metadata. No new table, no new grant:
-- the audit tables stay append-only (SELECT, INSERT) for phase_b_app.
SET LOCAL ROLE phase_b_owner;

ALTER TABLE phase_b.gateway_audit
  ADD COLUMN user_id text,
  ADD COLUMN status text,
  ADD COLUMN ms int,
  ADD COLUMN row_count int,
  ADD COLUMN sql_hash text;
CREATE INDEX gateway_audit_turn ON phase_b.gateway_audit (tenant_id, turn_id);

ALTER TABLE phase_b.security_audit
  ADD COLUMN user_id text;

ALTER TABLE phase_b.result_cache
  ADD COLUMN model_version int,
  ADD COLUMN data_freshness text;
CREATE INDEX result_cache_expiry ON phase_b.result_cache (tenant_id, expires_at);

RESET ROLE;
