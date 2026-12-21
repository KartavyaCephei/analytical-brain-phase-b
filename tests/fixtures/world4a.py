"""Step 4a test helpers: publish variants of the synthetic fixture models into the throw-away
test database (own tenant id per variant) and read back the published manifest.
Synthetic names only. Never edits the fixture generators or model.yaml (variants are clones)."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import psycopg

from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.index import cards, s2
from phase_b.s1.loader import load as s1_load
from phase_b.s1.publish import publish
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures import helpers as h
from tests.fixtures.fake_embed import fake_embed

# (dataset, column) of the text dimension of the fact dataset, per fixture
TEXT_DIM = {"alpha": ("events_a", "region_code"), "beta": ("flows_b", "channel_b")}
ALL_ROWS_ROLE = {"alpha": "role_all", "beta": "role_b2"}
ROLE_G = "role_g"          # grants role: one `in` grant on the text dimension (first value only)
ROLE_BLK = "role_blk"      # all_rows role with column blocks (fact measure and text dimension)
ROLE_DENY = "role_deny"    # all_rows role with a deny rule on the text dimension (first value)
ROLE_NONE = "role_none"    # grants role without any row grant (zero grants)


def text_dim_id(fx) -> str:
    return ".".join(TEXT_DIM[fx.name])


def measure_id(fx) -> str:
    return f"{fx.meta['fact']}.{fx.meta['measure']}"


def distinct_values(fx) -> list[str]:
    ds, col = TEXT_DIM[fx.name]
    schema = fx.meta["fact_table"].split(".")[0]
    with psycopg.connect(fx.dsn) as c:
        return [r[0] for r in c.execute(
            f"SELECT DISTINCT {col} FROM {schema}.{ds} WHERE {col} IS NOT NULL ORDER BY 1")]


def grant(fx, role: str, op: str, values: list[str]) -> dict:
    ds, col = TEXT_DIM[fx.name]
    schema = fx.meta["fact_table"].split(".")[0]
    return {"role": role, "dataset": {"parts": [schema, ds]}, "column": col, "op": op,
            "value_source": "literal", "values": values}


def doc_of(fx) -> dict:
    return h.clone(h.read_doc(fx.model))


# ---- mutations: each takes (doc, fx) ----
def m_role_g(doc, fx):
    t = h.tenant(doc)
    t["roles"].append({"name": ROLE_G, "access_scope": "grants"})
    t["row_grants"].append(grant(fx, ROLE_G, "in", [distinct_values(fx)[0]]))


def m_role_blk(doc, fx):
    h.tenant(doc)["roles"].append({
        "name": ROLE_BLK, "access_scope": "all_rows",
        "column_blocks": [measure_id(fx), text_dim_id(fx)]})


def m_role_deny(doc, fx):
    h.tenant(doc)["roles"].append({
        "name": ROLE_DENY, "access_scope": "all_rows",
        "deny_rules": [grant(fx, ROLE_DENY, "eq", [distinct_values(fx)[0]])]})


def m_role_none(doc, fx):
    h.tenant(doc)["roles"].append({"name": ROLE_NONE, "access_scope": "grants"})


def user(tenant: str, *roles: str, attributes=None, policy_hash=None) -> UserContext:
    return UserContext(tenant_id=tenant, user_id="user_1", roles=list(roles),
                       attributes=attributes or {}, policy_hash=policy_hash)


def publish_doc(fx, pb_db: str, doc: dict, *, tenant: str | None = None, index: bool = False):
    """Load (against the fixture warehouse, read-only), publish as the next version of `tenant`
    (default: a new unique tenant id) and, with index=True, build the cards and the S2 index."""
    tenant = tenant or f"t4a_{uuid.uuid4().hex[:10]}"
    conn = connect.connect_app(pb_db)
    try:
        report = s1_load(doc, ReadOnlyRunner(fx.dsn, budget=500))
        version = publish(conn, tenant, report)
        if index:
            cards.build_cards(conn, tenant, version, report.model, fake_embed)
            s2.build_value_index(conn, tenant, version, report.model,
                                 ReadOnlyRunner(fx.dsn, budget=500))
        conn.commit()
        with connect.tenant_scope(conn, tenant):
            manifest = conn.execute(
                "SELECT manifest FROM phase_b.model_versions WHERE tenant_id = %s AND version = %s",
                (tenant, version)).fetchone()[0]
    finally:
        conn.close()
    return SimpleNamespace(tenant=tenant, version=version, manifest=manifest, doc=doc)


def release_version(pb_db: str, tenant: str, from_version: int, to_version: int) -> None:
    """Pass the publish gate for a new model version (replay with nothing to compare, then
    publish), as the admin CLI does. B1 serves only gated versions (plan Step 6 follow-up)."""
    from datetime import date

    from phase_b.offline import replay
    from tests.conftest import admin_conn_to

    class _NoRunner:
        def run(self, **kw):
            raise AssertionError("no approved question expected")

    with admin_conn_to(pb_db) as conn:
        replay.replay(conn, tenant, from_version, to_version, _NoRunner(),
                      default_as_of=date(2026, 1, 1), profile="test", allow_empty=True,
                      reason="Synthetic fixture has no approved questions", actor="test-owner")
        replay.publish(conn, tenant, from_version, to_version)
