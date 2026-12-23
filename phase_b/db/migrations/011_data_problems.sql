-- Onboarding items, step 6 (HON-01): known data problems of a client. Not part of a model version; the CLI
-- replaces the whole list of a client. The text is client text: it goes to the card only.
SET ROLE phase_b_owner;
CREATE TABLE phase_b.data_problems (
    tenant_id text NOT NULL,
    target text NOT NULL,
    kind text NOT NULL,
    severity text NOT NULL CHECK (severity IN ('critical', 'warning', 'info')),
    text text NOT NULL,
    affected_start date,
    affected_end date,
    state text NOT NULL CHECK (state IN ('open', 'accepted', 'handled', 'ignored')),
    repaired boolean NOT NULL,
    source text NOT NULL,
    as_of date NOT NULL
);
CREATE INDEX data_problems_tenant ON phase_b.data_problems (tenant_id);
ALTER TABLE phase_b.data_problems ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.data_problems FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.data_problems FOR ALL TO phase_b_app
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
GRANT SELECT, INSERT, UPDATE, DELETE ON phase_b.data_problems TO phase_b_app;
RESET ROLE;
