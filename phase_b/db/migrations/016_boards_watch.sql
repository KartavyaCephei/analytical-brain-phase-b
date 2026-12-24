-- Step 16 (spec block EF 6.2, UI-12): dashboards, the pinned board and start page, and watch rules of one user. Forced row
-- security checks the tenant AND the user (db/user_scope.py). "Delete a client" finds the tables by tenant_id.
SET LOCAL ROLE phase_b_owner;

CREATE TABLE phase_b.boards (
  tenant_id text NOT NULL,
  user_id text NOT NULL,
  board_id text NOT NULL,
  title text NOT NULL,
  tiles jsonb NOT NULL,                      -- {"schema_version": 1, "tiles": [contracts.ui_pages.Tile]}
  revision int NOT NULL DEFAULT 1 CHECK (revision >= 1),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, user_id, board_id)
);
CREATE TABLE phase_b.user_preferences (
  tenant_id text NOT NULL,
  user_id text NOT NULL,
  pinned_board_id text,
  start_board_id text,
  PRIMARY KEY (tenant_id, user_id)
);
CREATE TABLE phase_b.watch_rules (
  tenant_id text NOT NULL,
  user_id text NOT NULL,
  rule_id text NOT NULL,
  area text NOT NULL,
  measure text NOT NULL,
  scope_value text,                          -- a value of the ranking dimension of the area; null: all
  above boolean NOT NULL,
  limit_value numeric NOT NULL,              -- as the user typed it: 12 for 12 %
  enabled boolean NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, user_id, rule_id)
);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['boards','user_preferences','watch_rules'] LOOP
    EXECUTE format('ALTER TABLE phase_b.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE phase_b.%I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY user_isolation ON phase_b.%I FOR ALL TO phase_b_app
      USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
             AND user_id = NULLIF(current_setting('app.user_id', true), ''))
      WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
             AND user_id = NULLIF(current_setting('app.user_id', true), ''))$p$, t);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON phase_b.%I TO phase_b_app', t);
  END LOOP;
END $$;

-- a deleted board takes its saved views with it (015 gave only SELECT and INSERT)
GRANT DELETE ON phase_b.saved_views TO phase_b_app;

RESET ROLE;
