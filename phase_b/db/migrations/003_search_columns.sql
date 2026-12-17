-- Step 2: columns and indexes for retrieval (member cards, value index, approved questions).
SET LOCAL ROLE phase_b_owner;

ALTER TABLE phase_b.member_cards
  ADD COLUMN kind text CHECK (kind IN ('measure', 'dimension', 'time_dimension', 'view')),
  ADD COLUMN view_name text,
  ADD COLUMN name text,
  ADD COLUMN label text,
  ADD COLUMN synonyms text[] NOT NULL DEFAULT '{}';
CREATE INDEX member_cards_tsv_english ON phase_b.member_cards USING gin (tsv_english);
CREATE INDEX member_cards_tsv_simple ON phase_b.member_cards USING gin (tsv_simple);

ALTER TABLE phase_b.value_index
  ADD COLUMN norm text,
  ADD COLUMN is_short_code boolean NOT NULL DEFAULT false;
CREATE INDEX value_index_trgm ON phase_b.value_index USING gin (norm gin_trgm_ops);

-- Dimensions that are routed to the live lookup at build time (for example above the cap).
-- Never any client value: ids and a reason only.
CREATE TABLE phase_b.s2_routes (
  tenant_id text NOT NULL,
  model_version int NOT NULL,
  dimension_id text NOT NULL,
  route text NOT NULL CHECK (route IN ('live', 'excluded')),
  reason text,
  PRIMARY KEY (tenant_id, model_version, dimension_id),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE phase_b.s2_routes ENABLE ROW LEVEL SECURITY;
ALTER TABLE phase_b.s2_routes FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON phase_b.s2_routes FOR ALL TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
GRANT SELECT, INSERT, UPDATE, DELETE ON phase_b.s2_routes TO phase_b_app;

-- S3: text and vector for the similarity search.
ALTER TABLE phase_b.approved_questions
  ADD COLUMN question_text text,
  ADD COLUMN embedding vector(384);

RESET ROLE;
