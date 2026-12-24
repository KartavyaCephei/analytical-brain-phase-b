"""The Cube REST client: the ONE choke point (Gate G condition 1, SEC-5).

Every request to Cube goes through `CubeClient.post`, which sets `"cache": "no-cache"` in the REST request
body whether or not the caller asks. The caller cannot switch it off."""
from __future__ import annotations

from dataclasses import dataclass

import httpx

from phase_b.engine.cube.process import CubeProcess

NO_CACHE = "no-cache"


class CubeCompileError(Exception):
    """Cube refused to compile. `code`: schema_drift | policy_denied | model_unavailable | time_zone_not_supported |
    cube_error."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


@dataclass(frozen=True)
class CompiledSql:
    sql: str                      # Cube's text, with $1, $2 ... placeholders
    params: list
    alias_to_member: dict[str, str]


def classify(message: str) -> str:
    m = message.lower()
    if "policy_missing" in m or "policy_denied" in m:
        return "policy_denied"
    if "tenant_id and model_version" in m or "model not registered" in m or "not valid" in m:
        return "model_unavailable"
    if "unknown iana timezone" in m:        # SQL Server: no Windows name for the zone (server/dialects.js)
        return "time_zone_not_supported"
    if "not found" in m:
        return "schema_drift"
    return "cube_error"


class CubeClient:
    def __init__(self, process: CubeProcess, *, timeout: float = 60.0):
        self._p = process
        self._timeout = timeout
        self.requests: list[dict] = []        # bodies sent, for tests and audit (no tokens)

    def post(self, path: str, body: dict, token: str) -> tuple[int, dict]:
        sent = {**body, "cache": NO_CACHE}    # the choke point: always, also when the caller says otherwise
        self.requests.append({"path": path, "body": sent})
        r = httpx.post(f"{self._p.base_url}{path}", json=sent, headers={"Authorization": token},
                       timeout=self._timeout)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {"error": r.text[:300]}

    def sql(self, query: dict, token: str) -> CompiledSql:
        """POST /cubejs-api/v1/sql: compile only. No warehouse statement is sent by Cube."""
        status, body = self.post("/cubejs-api/v1/sql", {"query": query}, token)
        if status != 200 or "error" in body:
            msg = str(body.get("error", body))[:600]
            raise CubeCompileError(classify(msg), msg)
        s = body["sql"]
        return CompiledSql(s["sql"][0], list(s["sql"][1]), dict(s.get("aliasNameToMember", {})))
