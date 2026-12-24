"""Step 14 (spec block EF). Dev 3: GET /conversations, turns, saved. Empty router of the seam."""
from __future__ import annotations

from fastapi import APIRouter

from phase_b.api.common import Api


def router(api: Api) -> APIRouter:
    return APIRouter()
