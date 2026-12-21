"""Thin client of the Phase B API for the test UI. The token is a signed TEST token
(`b0_auth.mint_test_token`) minted from a role of the test role table."""
from __future__ import annotations

import httpx

from phase_b.contracts.response import TurnResponse
from phase_b.flow.b0_auth import mint_test_token


class ApiRefused(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"{status}: {detail}")
        self.status, self.detail = status, detail


def mint(private_key: str, role: dict, *, audience: str, issuer: str, ttl_seconds: int = 600) -> str:
    return mint_test_token(private_key=private_key, tenant_id=role["tenant_id"],
                           user_id=role["user_id"], roles=role["roles"], audience=audience,
                           issuer=issuer, ttl_seconds=ttl_seconds)


class ApiClient:
    def __init__(self, base_url: str, token: str, http=None):
        self.base, self.token = base_url.rstrip("/"), token
        self.http = http or httpx.Client(timeout=120)
        self.log: list[dict] = []          # (endpoint, status): no question text, no token

    def _post(self, path: str, payload: dict) -> dict:
        r = self.http.post(f"{self.base}{path}", json=payload,
                           headers={"Authorization": f"Bearer {self.token}"})
        self.log.append({"endpoint": path, "status": r.status_code})
        if r.status_code != 200:
            try:
                detail = r.json().get("detail", "")
            except ValueError:
                detail = "error"
            raise ApiRefused(r.status_code, str(detail))
        return r.json()

    def ask(self, question: str, session_id: str | None) -> TurnResponse:
        return TurnResponse.model_validate(self._post(
            "/ask", {"question": question, "session_id": session_id}))

    def clarify(self, clarify_state_id: str, *, option_index: int | None = None,
                free_text: str | None = None, session_id: str | None = None) -> TurnResponse:
        """A clarify reply. `session_id` is the session of the ask (the API hands it to resume_turn)."""
        body = {"clarify_state_id": clarify_state_id}
        if session_id is not None:
            body["session_id"] = session_id
        if option_index is not None:
            body["option_index"] = option_index
        if free_text is not None:
            body["free_text"] = free_text
        return TurnResponse.model_validate(self._post("/clarify", body))

    def verdict(self, turn_id: str, verdict_target_id: str, verdict: str,
                note: str | None = None) -> bool:
        return self._post("/verdict", {"turn_id": turn_id, "verdict_target_id": verdict_target_id,
                                       "verdict": verdict, "note": note})["ok"] is True
