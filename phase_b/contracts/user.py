"""UserContext (spec 8.1)."""
from __future__ import annotations

from pydantic import field_validator

from phase_b.contracts.base import Contract, check_timezone


class UserContext(Contract):
    tenant_id: str
    user_id: str
    roles: list[str]
    attributes: dict[str, list[str]] = {}
    timezone: str | None = None
    policy_hash: str | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        return check_timezone(v)
