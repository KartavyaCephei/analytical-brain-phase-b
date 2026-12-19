-- B1 reads the publish log to find the latest version that passed the gate. READ only: the app
-- role still cannot write publish_log or replay_runs (the gate cannot be forged by the runtime).
SET LOCAL ROLE phase_b_owner;
GRANT SELECT ON phase_b.publish_log TO phase_b_app;
RESET ROLE;
