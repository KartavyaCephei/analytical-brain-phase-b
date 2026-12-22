"""Five made-up companies (v1.1 Task 1): test data for five different kinds of business. All names are invented.

One folder per company: model.yaml (the semantic model), data.py (tables, hand-written rows, users) and
expected.sql (named queries, written by hand, never copied from the engine).

`load_company(name, conn)` gives the model, the users and the expected results (run on `conn`).
`warehouse(name, admin_dsn)` builds the throw-away database of one company, gives the DSN of its SELECT-only
login, and drops database and login again, also when the build or the test fails."""
from __future__ import annotations

import importlib
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql

from phase_b.contracts.user import UserContext
from phase_b.db import migrate
from tests.fixtures import helpers as h
from tests.fixtures import reader

NAMES = ("subscription", "bank", "hospital", "shop", "multi_country")
ROOT = Path(__file__).parent
_QUERY = re.compile(r"^-- name: (\w+)[ \t]*$", re.MULTILINE)


def data_of(name: str):
    """data.py of one company: SCHEMA, DDL, USERS, rows()."""
    if name not in NAMES:
        raise ValueError(f"unknown company: {name}")
    return importlib.import_module(f"{__name__}.{name}.data")


def tenant_of(name: str) -> str:
    """The tenant id of the company in the throw-away store: the users carry it, so publish under it."""
    return f"co_{name}"


def read_queries(name: str) -> dict[str, str]:
    parts = _QUERY.split((ROOT / name / "expected.sql").read_text(encoding="utf-8"))
    keys = parts[1::2]
    if len(keys) != len(set(keys)):
        raise ValueError(f"{name}: a query name is used twice")
    return {key: body.strip().rstrip(";") for key, body in zip(keys, parts[2::2])}


@dataclass
class Company:
    name: str
    model: dict
    users: dict[str, UserContext]
    queries: dict[str, str]
    conn: psycopg.Connection | None

    def expected(self, key: str) -> list[tuple]:
        """Rows of one named query of expected.sql."""
        return [tuple(r) for r in self.conn.execute(self.queries[key]).fetchall()]


def load_company(name: str, conn: psycopg.Connection | None) -> Company:
    """`conn`: a connection with the read-only login of the company's database (None: model and users only)."""
    users = {key: UserContext(tenant_id=tenant_of(name), user_id=f"user_{key}", roles=list(roles),
                              attributes=attributes)
             for key, (roles, attributes) in data_of(name).USERS.items()}
    return Company(name, h.read_doc(ROOT / name / "model.yaml"), users, read_queries(name), conn)


@contextmanager
def warehouse(name: str, admin_dsn: str):
    """The read-only DSN of a new throw-away database of the company. Database and login have random names of
    their own; the database name has the form that phase_b.db.migrate allows to drop."""
    data = data_of(name)
    dbname = f"phase_b_test_{uuid.uuid4().hex[:8]}"
    role = f"fixture_reader_{name}_{uuid.uuid4().hex[:8]}"
    try:
        dsn = migrate.create_database(admin_dsn, dbname)
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(data.DDL)
            with conn.cursor() as cur:
                for table, rows in data.rows().items():          # in the order of rows(): parents first
                    cur.executemany(sql.SQL("INSERT INTO {} VALUES ({})").format(
                        sql.Identifier(data.SCHEMA, table),
                        sql.SQL(", ").join([sql.Placeholder()] * len(rows[0]))), rows)
        yield reader.create_reader(dsn, role, data.SCHEMA)
    finally:
        try:
            migrate.drop_database(admin_dsn, dbname)
        finally:
            reader.drop_reader(admin_dsn, role)
