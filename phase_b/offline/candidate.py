"""F2/F3: a `correct` card becomes an S3 candidate; the owner or a tenant admin approves or retires
it. Plans are stored before RLS with `as_of_date` (SEC-10). Storage is `phase_b.index.s3`."""
from __future__ import annotations

import uuid
from datetime import date

from psycopg.types.json import Jsonb

from phase_b.index import s3
from phase_b.index.embed import EmbedFn
from phase_b.index.scope import scoped
from phase_b.offline import verdict


class CandidateRefused(Exception):
    pass


def create_candidate(conn, tenant_id: str, question_id: str, question_text: str, payload: dict,
                     embed_fn: EmbedFn, as_of_date: date | None = None, plan: dict | None = None) -> None:
    """`plan`: the stored plan for the runner (PRN-8). It has its own column, because `payload` goes to the AI."""
    with scoped(conn, tenant_id):
        s3.add_candidate(conn, tenant_id, question_id, question_text, payload, embed_fn, as_of_date)
        if plan is not None:
            conn.execute("UPDATE phase_b.approved_questions SET plan = %s WHERE tenant_id = %s AND question_id = %s",
                         (Jsonb(plan), tenant_id, question_id))


def propose_from_verdict(conn, tenant_id: str, verdict_target_id: str, question_text: str,
                         payload: dict, as_of_date: date, embed_fn: EmbedFn) -> str:
    """F2: only a card with verdict `correct` may become a candidate. Returns the question id."""
    if verdict.get(conn, tenant_id, verdict_target_id) != "correct":
        raise CandidateRefused("only a card with the verdict 'correct' can become a candidate")
    question_id = f"cand_{uuid.uuid4().hex[:12]}"
    s3.add_candidate(conn, tenant_id, question_id, question_text, payload, embed_fn, as_of_date)
    return question_id


def _exists(conn, tenant_id: str, question_id: str) -> bool:
    with scoped(conn, tenant_id):
        return conn.execute(
            "SELECT 1 FROM phase_b.approved_questions WHERE tenant_id = %s AND question_id = %s",
            (tenant_id, question_id)).fetchone() is not None


def approve(conn, tenant_id: str, question_id: str) -> None:
    if not _exists(conn, tenant_id, question_id):
        raise CandidateRefused(f"no such question: {question_id!r}")
    s3.approve(conn, tenant_id, question_id)


def retire(conn, tenant_id: str, question_id: str) -> None:
    if not _exists(conn, tenant_id, question_id):
        raise CandidateRefused(f"no such question: {question_id!r}")
    s3.retire(conn, tenant_id, question_id)
