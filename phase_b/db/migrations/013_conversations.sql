-- Step 14 (spec block EF 5.4, UI-12): the chats of a user and their turns, with the shown values. Forced row level
-- security on tenant AND user (db/user_scope.py). No client value goes to any other table.
SET ROLE phase_b_owner;
CREATE TABLE phase_b.conversations (
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    conversation_id text NOT NULL,
    title text NOT NULL,                    -- the first question
    saved boolean NOT NULL DEFAULT false,
    turn_count integer NOT NULL CHECK (turn_count >= 1),    -- also the seq of the last turn
    last_at timestamptz NOT NULL,
    last_summary jsonb NOT NULL,            -- kind_label, scope_line, value_text, spark of the last turn
    PRIMARY KEY (tenant_id, user_id, conversation_id)
);
CREATE INDEX conversations_newest ON phase_b.conversations (tenant_id, user_id, last_at DESC, conversation_id);
CREATE TABLE phase_b.conversation_turns (
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    turn_id text NOT NULL,
    conversation_id text NOT NULL,
    seq integer NOT NULL CHECK (seq >= 1),
    question text NOT NULL,
    created_at timestamptz NOT NULL,
    response jsonb NOT NULL,                -- returned as stored, never validated again (UI-14)
    evidence jsonb,
    plans jsonb NOT NULL,
    access jsonb NOT NULL,                  -- flow/access.py
    schema_version integer NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant_id, user_id, turn_id),
    UNIQUE (tenant_id, user_id, conversation_id, seq)
);
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['conversations','conversation_turns'] LOOP
    EXECUTE format('ALTER TABLE phase_b.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE phase_b.%I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY tenant_user_isolation ON phase_b.%I FOR ALL TO phase_b_app
      USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
             AND user_id = NULLIF(current_setting('app.user_id', true), ''))
      WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
             AND user_id = NULLIF(current_setting('app.user_id', true), ''))$p$, t);
  END LOOP;
END $$;
-- A stored turn never changes. Of a chat only the bookmark and the fields of the last turn change.
GRANT SELECT, INSERT ON phase_b.conversations, phase_b.conversation_turns TO phase_b_app;
GRANT UPDATE (saved, turn_count, last_at, last_summary) ON phase_b.conversations TO phase_b_app;
RESET ROLE;
