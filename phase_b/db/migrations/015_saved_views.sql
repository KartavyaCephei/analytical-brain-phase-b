-- Step 15 (spec block EF 6.1, UI-12): the views a user pinned. A view is a copy of a stored plan, so it does not depend
-- on the chat. Forced row level security on tenant AND user (db/user_scope.py).
SET ROLE phase_b_owner;
CREATE TABLE phase_b.saved_views (
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    view_id text NOT NULL,
    title text NOT NULL,
    area text NOT NULL,
    kind text NOT NULL,                     -- the list of the pinned visual: kpi_cards, charts or tables
    visual jsonb NOT NULL,                  -- names by which the visual is found again (SAV-14)
    plan jsonb NOT NULL,                    -- the `rerun` plan (5.4), with the question part
    question_part text NOT NULL,
    model_version integer NOT NULL,         -- of the creation
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, user_id, view_id)
);
ALTER TABLE phase_b.saved_views ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.saved_views FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_user_isolation ON phase_b.saved_views FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
         AND user_id = NULLIF(current_setting('app.user_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
         AND user_id = NULLIF(current_setting('app.user_id', true), ''));
GRANT SELECT, INSERT ON phase_b.saved_views TO phase_b_app;
RESET ROLE;
