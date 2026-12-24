"""S3: approved questions (spec 5.2 step 5, SEC-10). Minimal: add, approve, retire, search.

Payload shape (plans before RLS; never rows):
  {"view": "<view name>", "members": ["<member id>", ...],
   "filters": [{"member": "<dimension id>", "values": ["<literal>", ...]}], "approved": bool}
`status` is `active` or `retired`. A candidate is `active` with `approved = false` and is never
returned. A retired entry is never returned."""
from __future__ import annotations

from datetime import date

from psycopg.types.json import Jsonb

from phase_b.config import LIMITS
from phase_b.contracts.user import UserContext
from phase_b.index import policy, s2
from phase_b.index.embed import EmbedFn, check_dim
from phase_b.index.scope import scoped, vec_text
from phase_b.s1 import value_meaning

OVERFETCH = 10      # candidates read per returned example, before the literal check


def add_candidate(conn, tenant_id: str, question_id: str, question_text: str, payload: dict,
                  embed_fn: EmbedFn, as_of_date: date | None = None, plan: dict | None = None) -> None:
    """`plan`: the stored plan for the offline runner. It has its own column: `payload` goes to the AI."""
    vec = embed_fn([question_text])
    check_dim(vec)
    with scoped(conn, tenant_id):
        conn.execute(
            "INSERT INTO phase_b.approved_questions (tenant_id, question_id, status, payload,"
            " as_of_date, question_text, embedding, plan) VALUES (%s, %s, 'active', %s, %s, %s,"
            " %s::vector, %s)",
            (tenant_id, question_id, Jsonb({**payload, "approved": False}), as_of_date,
             question_text, vec_text(vec[0]), None if plan is None else Jsonb(plan)))


def approve(conn, tenant_id: str, question_id: str) -> None:
    with scoped(conn, tenant_id):
        conn.execute(
            "UPDATE phase_b.approved_questions SET payload = payload || '{\"approved\": true}'::jsonb "
            "WHERE tenant_id = %s AND question_id = %s", (tenant_id, question_id))


def retire(conn, tenant_id: str, question_id: str) -> None:
    with scoped(conn, tenant_id):
        conn.execute(
            "UPDATE phase_b.approved_questions SET status = 'retired' "
            "WHERE tenant_id = %s AND question_id = %s", (tenant_id, question_id))


def _literal_visible(conn, tenant_id, version, info, user, dimension_id: str, value: str) -> bool:
    if info.kinds.get(dimension_id) != "dimension":
        return dimension_id in info.kinds          # measures / time members carry no value to hide
    r = s2.route(info, dimension_id, conn=conn, tenant_id=tenant_id, version=version)
    if r == "excluded":
        return False                               # PII values are never shown
    ds = info.dataset_of(dimension_id)
    if not info.governed(ds):
        return True
    if r != "indexed":                             # deny rules / non-equality grants / live:
        return False                               # cannot verify, so fail closed (before all_rows)
    if policy.value_predicates(info, user, dimension_id) is None:
        return True                                # all_rows / unrestricted in an allowed view
    with scoped(conn, tenant_id):
        row = conn.execute(
            "SELECT policy_tags FROM phase_b.value_index WHERE tenant_id = %s AND "
            "model_version = %s AND dimension_id = %s AND value = %s",
            (tenant_id, version, dimension_id, str(value))).fetchone()
    return row is not None and policy.value_visible(row[0], info, user, dimension_id)


def _in_words(conn, tenant_id, version, info, user, payload: dict) -> dict | None:
    """VAL-15: the example with the business word in place of a stored code. None: it holds a code that the user may
    not see."""
    filters = []
    for f in payload.get("filters", []):
        if value_meaning.of(info, f["member"]):
            words = [s2.word_of(info, user, f["member"], str(v), conn=conn, tenant_id=tenant_id, version=version)
                     for v in f.get("values", [])]
            if None in words:
                return None
            f = {**f, "values": words}
        filters.append(f)
    return {**payload, "filters": filters} if filters else payload


def search(conn, tenant_id: str, version: int, qvec: list[float], model, user: UserContext,
           k: int = LIMITS.max_approved_examples) -> list[dict]:
    """Up to `k` active, approved examples, most similar first. The view filter is in the SQL
    WHERE; an example with a literal the user may not see is dropped."""
    info = policy.get_model(model)
    views = sorted(policy.allowed_views(info, user))
    if not views or k <= 0:
        return []
    q = vec_text(qvec)
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "SELECT question_id, question_text, payload, 1 - (embedding <=> %s::vector) "
            "FROM phase_b.approved_questions WHERE tenant_id = %s AND status = 'active' "
            "AND payload->>'approved' = 'true' AND payload->>'view' = ANY(%s) "
            "AND embedding IS NOT NULL ORDER BY embedding <=> %s::vector, question_id LIMIT %s",
            (q, tenant_id, views, q, k * OVERFETCH)).fetchall()
    visible = policy.member_views(info, user)
    out: list[dict] = []
    for qid, text, payload, sim in rows:
        used = [*payload.get("members", []), *(f["member"] for f in payload.get("filters", []))]
        if any(payload.get("view") not in visible.get(m, []) for m in used):
            continue            # unknown, blocked, or not visible in the example's own view
        payload = _in_words(conn, tenant_id, version, info, user, payload)
        if payload is None:
            continue
        # N5: Step 3 (time-dimension literals are not value-checked here)
        if all(_literal_visible(conn, tenant_id, version, info, user, f["member"], v)
               for f in payload.get("filters", []) for v in f.get("values", [])):
            out.append({"question_id": qid, "question_text": text, "payload": payload,
                        "similarity": float(sim)})
        if len(out) >= k:
            break
    return out
