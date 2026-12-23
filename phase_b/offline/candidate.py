"""F2/F3: a `correct` card becomes an S3 candidate; the owner or a tenant admin approves or retires
it. Plans are stored before RLS with `as_of_date` (SEC-10). Storage is `phase_b.index.s3`."""
from __future__ import annotations

import uuid
from datetime import date

from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.index import s3
from phase_b.index.embed import EmbedFn
from phase_b.index.scope import scoped
from phase_b.offline import verdict

PLAN_TEXT = "approved question"        # the question text of a stored plan: nothing of the user


class CandidateRefused(Exception):
    pass


def create_candidate(conn, tenant_id: str, question_id: str, question_text: str, payload: dict,
                     embed_fn: EmbedFn, as_of_date: date | None = None, plan: dict | None = None) -> None:
    """`plan`: the stored plan for the runner (PRN-8)."""
    s3.add_candidate(conn, tenant_id, question_id, question_text, payload, embed_fn, as_of_date, plan)


def _saved_plan(conn, tenant_id: str, verdict_target_id: str) -> dict | None:
    """PRN-8: the plan of the card with this verdict, from the saved turn of the same user. The turn holds it only for a
    card with one query and no comparison (`base`); None for every other card. The user's words are not in it."""
    with scoped(conn, tenant_id):
        row = conn.execute(
            "SELECT s.turn_id, s.payload FROM phase_b.verdicts v JOIN phase_b.session_turns s ON s.tenant_id = v.tenant_id "
            "AND s.turn_id = v.turn_id AND s.user_id = v.user_id WHERE v.tenant_id = %s AND v.verdict_target_id = %s",
            (tenant_id, verdict_target_id)).fetchone()
    if row is None:
        return None
    base = next((c.get("base") for c in row[1].get("cards", [])
                 if f"{row[0]}:{c['sub_question_id']}" == verdict_target_id and c["route"] == "data"), None)
    if base is None:
        return None
    ir = IRv1.model_validate(base)
    return PlannedSubQuestion(sub_question_id="sq_1", question_span=PLAN_TEXT, route="data", query_plans=[ir],
                              purposes=["breakdown" if ir.dimensions else "headline_kpi"]).model_dump(mode="json")


def propose_from_verdict(conn, tenant_id: str, verdict_target_id: str, question_text: str,
                         payload: dict, as_of_date: date, embed_fn: EmbedFn) -> str:
    """F2: only a card with verdict `correct` may become a candidate. Its plan comes from the saved turn, when that
    holds it. Returns the question id."""
    if verdict.get(conn, tenant_id, verdict_target_id) != "correct":
        raise CandidateRefused("only a card with the verdict 'correct' can become a candidate")
    question_id = f"cand_{uuid.uuid4().hex[:12]}"
    create_candidate(conn, tenant_id, question_id, question_text, payload, embed_fn, as_of_date,
                     _saved_plan(conn, tenant_id, verdict_target_id))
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
