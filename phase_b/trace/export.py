"""Langfuse export (SEC-7 allowlist). The event holds the step name, ids, allowlisted metadata and the hashed
tenant tag `tenant:<HMAC>` (phase_b.tenant_tag). No tenant id, question text, SQL, filter value or row."""
from __future__ import annotations

from phase_b.tenant_tag import tenant_tag

EXPORT_KEYS = frozenset({"id", "trace_id", "parent_id", "name", "tags", "metadata", "ids"})


def to_event(tenant_id: str, turn_id: str, step: str, sub_question_id: str | None, run_id: str | None,
             fields: dict, *, span_id: str | None = None, parent_id: str | None = None) -> dict:
    from phase_b.trace.spans import clean_fields, safe_id         # one allowlist for the store and the export
    meta, dropped = clean_fields(fields)
    if dropped:
        meta["dropped_fields"] = dropped
        meta["dropped_count"] = len(dropped)
    ids = {k: v for k, v in (('sub_question_id', safe_id(sub_question_id)), ('run_id', safe_id(run_id))) if v}
    return {"id": span_id, "trace_id": turn_id, "parent_id": parent_id, "name": step,
            "tags": [tenant_tag(tenant_id)], "metadata": meta, "ids": ids}
