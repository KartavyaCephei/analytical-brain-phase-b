"""Step 13 (spec block EF). Dev 1: POST /ask/stream, /clarify/stream. Empty router of the seam."""
from __future__ import annotations

from fastapi import APIRouter

from phase_b.api.common import Api


def router(api: Api) -> APIRouter:
    return APIRouter()
