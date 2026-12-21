"""A plan runner that refuses to run. Use it only for a replay with zero approved questions
(for example a role-only model change): the replay then compares nothing and passes. If any
approved question exists, the first call raises, the replay is stored as blocked, and the
publish stays blocked. It is never a substitute for the engine.

    uv run python -m phase_b.cli replay ... --runner phase_b.offline.refusing_runner:RUNNER
"""
from __future__ import annotations


class RefusingRunner:
    def run(self, *, tenant_id, model_version, payload, as_of_date):
        raise RuntimeError("refusing runner: an approved question needs a real plan runner")


RUNNER = RefusingRunner()
