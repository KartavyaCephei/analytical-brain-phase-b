"""Step 14 (spec block EF 5.4): the stored turns. Stub of the seam: nothing is stored.

`base_turns` (CNV-12) gives the newest stored turn with data cards that the user may still see (`access.allowed`), in
the form of `ctx.session_turns` (flow/s4_session.save_turn). flow/turn.py asks when no usable session turn exists."""
from __future__ import annotations

from typing import Callable


class DbConversationStore:
    def __init__(self, store_connect: Callable, access) -> None:
        self._connect, self._access = store_connect, access

    def save(self, ctx, record) -> None:
        return None

    def read_turn(self, ctx, turn_id: str):
        return None

    def base_turns(self, ctx, conversation_id: str) -> list[dict]:
        return []
