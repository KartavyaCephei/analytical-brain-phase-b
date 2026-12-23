-- Task 4. Each short name is embedded separately. Existing versions may have no rows.
SET ROLE phase_b_owner;
CREATE TABLE phase_b.member_name_vectors (
    tenant_id text NOT NULL,
    model_version integer NOT NULL,
    member_id text NOT NULL,
    term text NOT NULL,
    embedding vector(384) NOT NULL,
    PRIMARY KEY (tenant_id, model_version, member_id, term)
);
ALTER TABLE phase_b.member_name_vectors ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.member_name_vectors FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.member_name_vectors FOR ALL TO phase_b_app
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
GRANT SELECT, INSERT, UPDATE, DELETE ON phase_b.member_name_vectors TO phase_b_app;
RESET ROLE;
