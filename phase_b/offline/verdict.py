"""F1: one verdict per answer card (spec 13), plus an optional rating per turn.
The caller passes the tenant and user from the verified token (B0)."""
from __future__ import annotations

from phase_b.db import connect
from phase_b.db.user_scope import user_scope
from phase_b.index.scope import scoped

CLEAR = "clear"                     # not a stored verdict: it deletes the user's own row
VERDICTS = ("correct", "wrong", "wrong_member", "wrong_time", "wrong_number", "should_clarify",
            "policy_leak", "not_covered_ok", "not_covered_wrong")


class VerdictRefused(Exception):
    """The card already has a verdict from another user or turn."""


def record(conn, tenant_id: str, user_id: str, turn_id: str, verdict_target_id: str,
           verdict: str, note: str | None = None) -> None:
    """Set the verdict of ONE card (a later call replaces it) or clear it. Other cards are never touched."""
    if verdict == CLEAR:
        return _clear(conn, tenant_id, user_id, turn_id, verdict_target_id)
    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict: {verdict!r}")
    with scoped(conn, tenant_id):
        cur = conn.execute(
            "INSERT INTO phase_b.verdicts (tenant_id, verdict_target_id, turn_id, user_id, verdict,"
            " note) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (tenant_id, verdict_target_id) "
            "DO UPDATE SET verdict = EXCLUDED.verdict, note = EXCLUDED.note, updated_at = now() "
            "WHERE phase_b.verdicts.user_id = EXCLUDED.user_id "       # only the owner may change it
            "AND phase_b.verdicts.turn_id = EXCLUDED.turn_id",          # and the card stays in its turn
            (tenant_id, verdict_target_id, turn_id, user_id, verdict, note))
        if cur.rowcount != 1:
            raise VerdictRefused("this card already has a verdict from another user or turn")


def _clear(conn, tenant_id: str, user_id: str, turn_id: str, verdict_target_id: str) -> None:
    """Delete the user's own row. No row at all: nothing changes. The database keeps the row of another user too."""
    with user_scope(conn, tenant_id, user_id):
        gone = conn.execute("DELETE FROM phase_b.verdicts WHERE tenant_id = %s AND verdict_target_id = %s "
                            "AND user_id = %s AND turn_id = %s",
                            (tenant_id, verdict_target_id, user_id, turn_id)).rowcount
        if not gone and conn.execute("SELECT 1 FROM phase_b.verdicts WHERE tenant_id = %s AND verdict_target_id = %s",
                                     (tenant_id, verdict_target_id)).fetchone():
            raise VerdictRefused("this card has a verdict from another user or turn")


def get(conn, tenant_id: str, verdict_target_id: str) -> str | None:
    with scoped(conn, tenant_id):
        row = conn.execute(
            "SELECT verdict FROM phase_b.verdicts WHERE tenant_id = %s AND verdict_target_id = %s",
            (tenant_id, verdict_target_id)).fetchone()
    return row[0] if row else None


def read_all(conn, tenant_id: str, turn_id: str) -> dict[str, str]:
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "SELECT verdict_target_id, verdict FROM phase_b.verdicts "
            "WHERE tenant_id = %s AND turn_id = %s", (tenant_id, turn_id)).fetchall()
    return dict(rows)


def rate_turn(conn, tenant_id: str, user_id: str, turn_id: str, rating: int) -> None:
    if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
        raise ValueError("rating must be an integer from 1 to 5")
    with scoped(conn, tenant_id):
        conn.execute(
            "INSERT INTO phase_b.turn_ratings (tenant_id, turn_id, user_id, rating) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (tenant_id, turn_id, user_id) "
            "DO UPDATE SET rating = EXCLUDED.rating", (tenant_id, turn_id, user_id, rating))
