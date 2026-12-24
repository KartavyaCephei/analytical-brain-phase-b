-- Step 9 (spec block D, BEN-40): dated events of a client, stored beside the model. One row per event; the list of a
-- client is replaced as a whole (flow/notices.store, after the check CHK-21). Forced row level security per client.
SET ROLE phase_b_owner;
CREATE TABLE phase_b.events (
    tenant_id text NOT NULL,
    position integer NOT NULL,              -- order of the stored list
    event jsonb NOT NULL,                   -- one contracts.beside.Event
    stored_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, position)
);
ALTER TABLE phase_b.events ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.events FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.events FOR ALL TO phase_b_app
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
GRANT SELECT, INSERT, UPDATE, DELETE ON phase_b.events TO phase_b_app;
RESET ROLE;
