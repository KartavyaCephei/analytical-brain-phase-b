-- Step 11 (spec block EF 5.1.3): the verdict "wrong", and a user may delete the own verdict. Runs as owner.
SET LOCAL ROLE phase_b_owner;

ALTER TABLE phase_b.verdicts DROP CONSTRAINT verdicts_verdict_check;
ALTER TABLE phase_b.verdicts ADD CONSTRAINT verdicts_verdict_check CHECK (verdict IN
  ('correct', 'wrong', 'wrong_member', 'wrong_time', 'wrong_number', 'should_clarify', 'policy_leak',
   'not_covered_ok', 'not_covered_wrong'));

-- restrictive: it narrows tenant_isolation. For the app role only, so the admin delete-tenant command still removes
-- every row. The verdict code sets app.user_id in the same transaction.
CREATE POLICY own_delete ON phase_b.verdicts AS RESTRICTIVE FOR DELETE TO phase_b_app
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
         AND user_id = NULLIF(current_setting('app.user_id', true), ''));
GRANT DELETE ON phase_b.verdicts TO phase_b_app;
RESET ROLE;
