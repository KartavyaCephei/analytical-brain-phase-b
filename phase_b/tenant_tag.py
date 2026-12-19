"""The tag that marks a tenant's Langfuse traces. It is a keyed hash (HMAC-SHA256 with the server
secret PHASE_B_AUDIT_HMAC_KEY, the same method as the audit table), never the plain tenant id.
The tracer (Step 4f), the API spans and `delete_tenant` must all use this function."""
from __future__ import annotations

import hashlib
import hmac

from phase_b.flow import b0_auth


def tenant_tag(tenant_id: str) -> str:
    key = b0_auth._audit_hmac_key()
    return "tenant:" + hmac.new(key.encode("utf-8"), tenant_id.encode("utf-8"),
                                hashlib.sha256).hexdigest()
