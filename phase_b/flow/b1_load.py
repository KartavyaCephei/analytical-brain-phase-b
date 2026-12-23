"""B1: load the context of a verified user: latest published model, settings, allowed views,
policy hash, earlier turns of the session (plan Step 4a). Fails closed on zero grants."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from phase_b.contracts.beside import DataProblem
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.index import policy


class LoadRefused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason       # "no_published_model" | "zero_grant_roles"


@dataclass
class LoadedContext:
    user: UserContext
    tenant_id: str
    model_version: int
    manifest: dict
    settings: dict
    allowed_views: set[str]
    session_turns: list[dict]
    data_problems: list[DataProblem] = field(default_factory=list)      # HON-04: for the cards only


def _grant(g) -> dict:
    return g.model_dump(mode="json")


def policy_hash(tenant_id: str, model_version: int, manifest: dict, user: UserContext) -> str:
    """SHA-256 of everything that decides what the user may see. The input policy_hash is
    ignored. Role order, attribute order and value order do not matter."""
    info = policy.get_model(manifest)
    views = sorted(policy.allowed_views(info, user))
    names = sorted(set(user.roles))
    roles = [info.roles[n] for n in names if n in info.roles]
    resolved = {}
    for v in views:
        per_ds = {}
        for ds in sorted({info.dataset_of(m) for m in info.view_members(v)}):
            acc = policy.resolve(info, user, v, ds)
            per_ds[ds] = {
                "kind": acc.kind,
                "predicates": sorted(
                    [p.key, p.op, sorted(p.values)] for p in acc.predicates),
                "denies": sorted(json.dumps(_grant(g), sort_keys=True) for g in acc.denies),
            }
        resolved[v] = per_ds
    role_defs = {r.name: {
        "access_scope": r.access_scope,
        "allowed_views": None if r.allowed_views is None else sorted(r.allowed_views),
        "grants": sorted(json.dumps(_grant(g), sort_keys=True)
                         for g in info.tenant.row_grants if g.role == r.name),
        "deny_rules": sorted(json.dumps(_grant(g), sort_keys=True) for g in r.deny_rules),
        "column_blocks": sorted(info.blocks[r.name]),
    } for r in roles}
    doc = {
        "tenant_id": tenant_id, "model_version": model_version, "roles": names,
        "attributes": {k: sorted(v) for k, v in sorted(user.attributes.items())},
        "allowed_views": views, "resolved": resolved, "role_defs": role_defs,
        "column_blocks": sorted({b for r in roles for b in info.blocks[r.name]}),
    }
    blob = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def _explicit_settings(manifest: dict) -> dict:
    """Calendar, timezone and locale keys exactly as written in the RAW published manifest.
    The contract defaults (gregorian, UTC, ...) are NOT added, so that a missing key reaches B4
    as missing and fails closed there ("missing_tenant_setting")."""
    raw: dict = {}
    for e in manifest.get("nonportable_extensions") or []:
        if e.get("vendor_name") == "CEPHEI":
            raw = (e.get("data") or {}).get("tenant") or {}
            break
    calendar = dict(raw.get("calendar") or {})
    settings = {"calendar": calendar, "locale": dict(raw.get("locale") or {})}
    if "timezone" in calendar:
        settings["timezone"] = calendar["timezone"]
    return settings


# PUG-7: the one place for "which version is served". The latest version that passed the publish gate (a logged override
# counts). The first version of a tenant has nothing to replay against: it is served as is, but only when the tenant had
# no confirmed number at the time that this version was loaded (PUG-1; a retired number counts, the state is not visible
# to the runtime role).
_SERVED = """SELECT mv.version FROM phase_b.model_versions mv WHERE mv.tenant_id = %(tenant)s AND (
  EXISTS (SELECT 1 FROM phase_b.publish_log pl WHERE pl.tenant_id = mv.tenant_id AND pl.to_version = mv.version
          AND pl.outcome IN ('published', 'overridden'))
  OR (mv.version = (SELECT min(version) FROM phase_b.model_versions WHERE tenant_id = mv.tenant_id)
      AND NOT EXISTS (SELECT 1 FROM phase_b.confirmed_numbers cn WHERE cn.tenant_id = mv.tenant_id
                      AND cn.created_at <= mv.created_at)))
ORDER BY mv.version DESC LIMIT 1"""


def served_version(conn, tenant_id: str) -> int | None:
    """The live version of a tenant, or None. `conn` is inside the scope of this tenant."""
    row = conn.execute(_SERVED, {"tenant": tenant_id}).fetchone()
    return None if row is None else row[0]


def load(conn, user: UserContext, *, session_id: str | None = None) -> LoadedContext:
    with connect.tenant_scope(conn, user.tenant_id):
        version = served_version(conn, user.tenant_id)
        row = None if version is None else conn.execute(
            "SELECT version, manifest FROM phase_b.model_versions WHERE tenant_id = %s AND version = %s",
            (user.tenant_id, version)).fetchone()
        turns: list[dict] = []
        if row is not None and session_id is not None:
            turns = [r[0] for r in conn.execute(
                "SELECT payload FROM phase_b.session_turns WHERE tenant_id = %s AND session_id = %s "
                "AND user_id = %s ORDER BY created_at, turn_id",
                (user.tenant_id, session_id, user.user_id))]
        records = [] if row is None else [
            DataProblem(**dict(zip(DataProblem.model_fields, r))) for r in conn.execute(
                f"SELECT {', '.join(DataProblem.model_fields)} FROM phase_b.data_problems WHERE tenant_id = %s "
                "ORDER BY affected_start NULLS FIRST, target, text", (user.tenant_id,))]
    if row is None:
        raise LoadRefused("no_published_model")
    version, manifest = row
    views = policy.allowed_views(manifest, user)
    if not views:
        raise LoadRefused("zero_grant_roles")
    settings = _explicit_settings(manifest)
    digest = policy_hash(user.tenant_id, version, manifest, user)
    return LoadedContext(user=user.model_copy(update={"policy_hash": digest}),
                         tenant_id=user.tenant_id, model_version=version, manifest=manifest,
                         settings=settings, allowed_views=views, session_turns=turns,
                         data_problems=records)
