"""A SELECT-only login role for each fixture database (the loader never uses the admin login)."""
from __future__ import annotations

import secrets

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


def create_reader(db_dsn: str, role: str, schema: str) -> str:
    """Create `role` (SELECT on the schema's tables, USAGE on its sequences, random password
    for this session) and return a DSN that logs in as it. `db_dsn` is the admin DSN of the
    fixture database."""
    password = secrets.token_urlsafe(24)
    params = conninfo_to_dict(db_dsn)
    db = params["dbname"]
    r, s = sql.Identifier(role), sql.Identifier(schema)
    with psycopg.connect(db_dsn, autocommit=True) as conn:
        hashed = conn.pgconn.encrypt_password(
            password.encode(), role.encode(), b"scram-sha-256").decode()
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
        conn.execute(sql.SQL("{} ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE "
                             "NOREPLICATION NOINHERIT PASSWORD {}").format(
            sql.SQL("ALTER" if exists else "CREATE"), r, sql.Literal(hashed)))
        conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(db), r))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(s, r))
        conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(s, r))
        conn.execute(sql.SQL("GRANT USAGE ON ALL SEQUENCES IN SCHEMA {} TO {}").format(s, r))
    params.update(user=role, password=password)
    return make_conninfo(**params)


def drop_reader(admin_dsn: str, role: str) -> None:
    """Drop the login role after its database is gone."""
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
