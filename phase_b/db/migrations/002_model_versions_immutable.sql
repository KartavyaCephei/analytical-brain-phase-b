-- Step 1: a published model version is immutable. The runtime role can add versions, never change them.
SET LOCAL ROLE phase_b_owner;
REVOKE UPDATE, DELETE ON phase_b.model_versions FROM phase_b_app;
RESET ROLE;
