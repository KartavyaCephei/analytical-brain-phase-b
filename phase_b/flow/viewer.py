"""UI-11: what may leave the server for this user, live or stored.

Today nothing in an answer depends on the role after it was made: every user may see SQL, tables, model, tokens and
cost (owner, 23 Dec 2026), and row values are filtered before the answer is built. So the answer goes out unchanged.
`response` is a TurnResponse as a dict (model_dump, or the stored JSON); it is never validated again (UI-14). Access
to an old answer as a whole is CNV-9 (flow/access.py), not this."""
from __future__ import annotations


def for_viewer(response: dict, user) -> dict:
    return response
