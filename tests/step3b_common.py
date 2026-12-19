"""Shared helpers for the Step 3b engine tests. Synthetic fixtures (F-alpha, F-beta) only."""
from __future__ import annotations

import uuid
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from phase_b import config
from phase_b.contracts.s1_ext import WarehousePolicy
from phase_b.contracts.user import UserContext
from phase_b.db import connect
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.cube.process import CubeProcess
from phase_b.gateway.gateway import Gateway, GatewayContext
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures import helpers as h

FIXTURES = Path(__file__).parent / "fixtures"
SCHEMA_A = "wh_a"
TABLE_EVENTS = ["wh_a", "events_a"]


def new_tenant() -> str:
    return f"tenant_{uuid.uuid4().hex[:10]}"


def doc(name: str) -> dict:
    return h.clone(h.read_doc(FIXTURES / name / "model.yaml"))


def user(tenant: str, *roles: str, attributes: dict | None = None, uid: str = "user_1") -> UserContext:
    return UserContext(tenant_id=tenant, user_id=uid, roles=list(roles), attributes=attributes or {})


def ctx(tenant: str, version: int = 1, *, uid: str = "user_1", turn: str | None = None, policy_hash=None,
        freshness: str = "fresh_1", timeout: int = 10) -> GatewayContext:
    return GatewayContext(tenant_id=tenant, user_id=uid, turn_id=turn or uuid.uuid4().hex, model_version=version,
                          policy_hash=policy_hash, data_freshness=freshness,
                          warehouse_policy=WarehousePolicy(statement_timeout_seconds=timeout))


def gateway(runner, pb_db: str) -> Gateway:
    return Gateway(runner, lambda: connect.connect_app(pb_db))


def engine_for(proc: CubeProcess, dsn: str, pb_db: str) -> tuple[CubeEngine, ReadOnlyRunner]:
    runner = ReadOnlyRunner(dsn, budget=100_000)
    return CubeEngine(proc, gateway(runner, pb_db)), runner


def ref(dsn: str, sql: str, params=None) -> list[tuple]:
    """Reference rows from a hand-written SQL on the reader login of the throw-away database."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def admin_dsn_of(reader_dsn: str) -> str:
    """The admin DSN of the same throw-away database (to load data between two queries)."""
    p = conninfo_to_dict(config.ADMIN_DSN)
    p["dbname"] = conninfo_to_dict(reader_dsn)["dbname"]
    return make_conninfo(**p)


def tables(doc_: dict) -> dict[str, str]:
    return {d["name"]: ".".join(d["source"]["identifier"]) for d in doc_["datasets"]}


def sort_rows(rows):
    return sorted(rows, key=lambda r: tuple((x is None, str(x)) for x in r))
