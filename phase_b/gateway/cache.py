"""S5 result cache (SEC-4). The key holds tenant, model version, SQL, parameters, policy and data
freshness, so a hit can never mix users, parameters, model versions or data states."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from psycopg.types.json import Jsonb

from phase_b.config import LIMITS
from phase_b.db import connect
from phase_b.gateway.codec import (
    canonical, decode_value, encode_params, encode_value, sha256,
)


@dataclass(frozen=True)
class CachedResult:
    rows: list[tuple]
    columns: list[str] | None


def cache_key(tenant_id: str, model_version: int, sql: str, params, policy_hash: str | None,
              data_freshness: str | None) -> str | None:
    """sha256 of the six parts. None when the policy hash or the freshness is missing, or a parameter is not encodable:
    nothing is then read from or written to the cache."""
    if not policy_hash or not data_freshness:
        return None
    # a parameter that cannot be encoded exactly could collide with another value: no caching
    values = params.values() if isinstance(params, dict) else (params or ())
    try:
        for v in values:
            encode_value(v)
    except TypeError:
        return None
    parts = [tenant_id, model_version, sha256(sql), sha256(canonical(encode_params(params))),
             policy_hash, data_freshness]
    return sha256(canonical(parts))


def encodable(rows: list[tuple]) -> bool:
    try:
        for r in rows:
            for v in r:
                encode_value(v)
    except TypeError:
        return False
    return True


def get(conn, tenant_id: str, key: str | None, now: datetime) -> CachedResult | None:
    if key is None:
        return None
    with connect.tenant_scope(conn, tenant_id):
        row = conn.execute(
            "SELECT payload FROM phase_b.result_cache "
            "WHERE tenant_id = %s AND cache_key = %s AND expires_at > %s",
            (tenant_id, key, now)).fetchone()
    if row is None:
        return None
    payload = row[0]
    return CachedResult([tuple(decode_value(v) for v in r) for r in payload["rows"]],
                        payload["columns"])


def put(conn, tenant_id: str, key: str | None, rows: list[tuple], columns: list[str] | None,
        model_version: int, data_freshness: str | None, now: datetime) -> None:
    """Upsert one entry. Raises TypeError for a value that cannot be encoded (see encodable)."""
    if key is None:
        return
    payload = {"rows": [[encode_value(v) for v in r] for r in rows], "columns": columns}
    expires = now + timedelta(minutes=LIMITS.result_cache_ttl_minutes)
    with connect.tenant_scope(conn, tenant_id):
        conn.execute(
            "INSERT INTO phase_b.result_cache "
            "(tenant_id, cache_key, payload, expires_at, model_version, data_freshness) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, cache_key) DO UPDATE SET payload = EXCLUDED.payload, "
            "expires_at = EXCLUDED.expires_at, model_version = EXCLUDED.model_version, "
            "data_freshness = EXCLUDED.data_freshness, created_at = now()",
            (tenant_id, key, Jsonb(payload), expires, model_version, data_freshness))
