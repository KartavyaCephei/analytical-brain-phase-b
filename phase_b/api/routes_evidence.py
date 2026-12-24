"""Step 12 (spec block EF). Dev 1: GET /turns/{turn_id}/evidence. Empty router of the seam."""
from __future__ import annotations

from fastapi import APIRouter

from phase_b.api.common import Api


def router(api: Api) -> APIRouter:
    return APIRouter()
