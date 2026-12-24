"""Step 15 (spec block EF 6.1). POST /views, POST /views/{view_id}/run, GET .../extras, GET /values. Empty router of
the seam."""
from __future__ import annotations

from fastapi import APIRouter

from phase_b.api.common import Api


def router(api: Api) -> APIRouter:
    return APIRouter()
