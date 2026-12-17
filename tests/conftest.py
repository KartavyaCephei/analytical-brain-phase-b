"""Fixtures for Phase B tests. Throw-away databases only: every name carries a per-run id.
One test run at a time: a session advisory lock (tests/fixtures/lock.py)."""
from __future__ import annotations

import secrets
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from phase_b import config
from phase_b.db import connect, migrate

from tests.fixtures import lock
from tests.fixtures.runid import RUN

TEST_DB = f"phase_b_test_{RUN}"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session", autouse=True)
def _one_run_at_a_time():
    conn = lock.try_acquire(config.ADMIN_DSN)
    if conn is None:
        pytest.exit("another Phase B test run is active", returncode=3)
    try:
        yield
    finally:
        conn.close()


def admin_conn_to(dbname: str, autocommit: bool = True) -> psycopg.Connection:
    params = conninfo_to_dict(config.ADMIN_DSN)
    params["dbname"] = dbname
    return psycopg.connect(make_conninfo(**params), autocommit=autocommit)


@pytest.fixture(scope="session")
def app_password():
    """Use PHASE_B_APP_PASSWORD if set, else a random one for this session (never printed)."""
    original = config.APP_PASSWORD
    if original is None:
        config.APP_PASSWORD = secrets.token_urlsafe(24)
    try:
        yield config.APP_PASSWORD
    finally:
        config.APP_PASSWORD = original


@pytest.fixture(scope="session")
def pb_db(app_password):
    migrate.create_database(config.ADMIN_DSN, TEST_DB, drop=True)
    try:
        migrate.apply(config.ADMIN_DSN, TEST_DB)
        yield TEST_DB
    finally:
        migrate.drop_database(config.ADMIN_DSN, TEST_DB)


@pytest.fixture
def app_conn(pb_db):
    conn = connect.connect_app(pb_db)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def owner_conn(pb_db):
    conn = admin_conn_to(pb_db)
    conn.execute(f"SET ROLE {config.OWNER_ROLE}")
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def admin_conn(pb_db):
    """Superuser connection to the test db, no SET ROLE (cleanup only)."""
    conn = admin_conn_to(pb_db)
    try:
        yield conn
    finally:
        conn.close()


# ---- Step 1: synthetic fixture warehouses (own throw-away databases) ----
@pytest.fixture(scope="session")
def fixture_alpha():
    from tests.fixtures import gen_alpha

    dsn = gen_alpha.build(config.ADMIN_DSN)
    try:
        yield dsn
    finally:
        gen_alpha.drop(config.ADMIN_DSN)


@pytest.fixture(scope="session")
def fixture_beta():
    from tests.fixtures import gen_beta

    dsn = gen_beta.build(config.ADMIN_DSN)
    try:
        yield dsn
    finally:
        gen_beta.drop(config.ADMIN_DSN)


@pytest.fixture(params=["alpha", "beta"])
def fx(request):
    """(name, dsn, model path, meta) for each synthetic fixture."""
    from tests.fixtures.meta import META

    dsn = request.getfixturevalue(f"fixture_{request.param}")
    return SimpleNamespace(
        name=request.param, dsn=dsn, model=FIXTURES / request.param / "model.yaml",
        meta=META[request.param],
    )
