-- Step 0: platform base. Runs as superuser; roles are created by migrate.apply (no password here).
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;

CREATE SCHEMA phase_b AUTHORIZATION phase_b_owner;
SET LOCAL ROLE phase_b_owner;

CREATE TABLE phase_b.model_versions (
  tenant_id text NOT NULL,
  version int NOT NULL, manifest jsonb, published_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, version),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.model_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.model_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.model_versions FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.member_cards (
  tenant_id text NOT NULL,
  model_version int NOT NULL, member_id text NOT NULL, card_text text, embedding vector(384), tsv_english tsvector, tsv_simple tsvector, PRIMARY KEY (tenant_id, model_version, member_id),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.member_cards ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.member_cards FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.member_cards FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.value_index (
  tenant_id text NOT NULL,
  model_version int NOT NULL, dimension_id text NOT NULL, value text NOT NULL, policy_tags jsonb, PRIMARY KEY (tenant_id, model_version, dimension_id, value),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.value_index ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.value_index FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.value_index FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.approved_questions (
  tenant_id text NOT NULL,
  question_id text NOT NULL, status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')), payload jsonb, as_of_date date, PRIMARY KEY (tenant_id, question_id),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.approved_questions ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.approved_questions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.approved_questions FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.session_turns (
  tenant_id text NOT NULL,
  turn_id text NOT NULL, session_id text, payload jsonb NOT NULL, PRIMARY KEY (tenant_id, turn_id),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.session_turns ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.session_turns FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.session_turns FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.result_cache (
  tenant_id text NOT NULL,
  cache_key text NOT NULL, payload jsonb, expires_at timestamptz, PRIMARY KEY (tenant_id, cache_key),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.result_cache ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.result_cache FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.result_cache FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.clarify_state (
  tenant_id text NOT NULL,
  clarify_state_id text NOT NULL, user_id text, payload jsonb, expires_at timestamptz, PRIMARY KEY (tenant_id, clarify_state_id),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.clarify_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.clarify_state FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.clarify_state FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.security_audit (
  tenant_id text NOT NULL,
  id bigint GENERATED ALWAYS AS IDENTITY, event text, payload jsonb, PRIMARY KEY (tenant_id, id),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.security_audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.security_audit FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.security_audit FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.trace_turn (
  tenant_id text NOT NULL,
  trace_id text NOT NULL, payload jsonb, PRIMARY KEY (tenant_id, trace_id),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.trace_turn ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.trace_turn FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.trace_turn FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.trace_span (
  tenant_id text NOT NULL,
  span_id text NOT NULL, trace_id text, parent_span_id text, payload jsonb, PRIMARY KEY (tenant_id, span_id),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.trace_span ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.trace_span FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.trace_span FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

CREATE TABLE phase_b.gateway_audit (
  tenant_id text NOT NULL,
  id bigint GENERATED ALWAYS AS IDENTITY, turn_id text, sql text, params jsonb, payload jsonb, PRIMARY KEY (tenant_id, id),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.gateway_audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.gateway_audit FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.gateway_audit FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

-- Platform tables (no tenant_id, no RLS)
CREATE TABLE phase_b.index_meta (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  embedding_model text NOT NULL,
  embedding_dim int NOT NULL
);
CREATE TABLE phase_b.schema_migrations (
  version text PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);
-- No client data. Readable by the owner role only.
CREATE TABLE phase_b.deletion_log (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_hash text,
  deleted_at timestamptz NOT NULL DEFAULT now(),
  tables_cleared jsonb,
  row_counts jsonb
);

GRANT USAGE ON SCHEMA phase_b TO phase_b_app;

GRANT SELECT, INSERT, UPDATE, DELETE ON
  phase_b.model_versions, phase_b.member_cards, phase_b.value_index,
  phase_b.approved_questions, phase_b.session_turns, phase_b.result_cache,
  phase_b.clarify_state TO phase_b_app;
-- audit and trace tables are append-only for the runtime role
GRANT SELECT, INSERT ON
  phase_b.security_audit, phase_b.gateway_audit, phase_b.trace_turn, phase_b.trace_span
  TO phase_b_app;
GRANT SELECT ON phase_b.index_meta TO phase_b_app;

RESET ROLE;
