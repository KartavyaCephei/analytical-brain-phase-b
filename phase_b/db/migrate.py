"""Create, migrate and drop Phase B databases."""
from __future__ import annotations

import re
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from phase_b import config

MIGRATIONS = Path(__file__).parent / "migrations"


def _dsn_for(admin_dsn: str, dbname: str) -> str:
    params = conninfo_to_dict(admin_dsn)
    params["dbname"] = dbname
    return make_conninfo(**params)


_THROWAWAY = re.compile(r"(phase_b_test|fixture_alpha_test|fixture_beta_test)_[0-9a-f]{8}")


def _refuse_unless_droppable(admin_dsn: str, dbname: str) -> None:
    ok = dbname == config.DEV_DB or _THROWAWAY.fullmatch(dbname)
    if not ok or dbname == conninfo_to_dict(admin_dsn).get("dbname"):
        raise ValueError(f"refusing to drop {dbname!r}")


def drop_database(admin_dsn: str, dbname: str) -> None:
    _refuse_unless_droppable(admin_dsn, dbname)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(dbname))
        )


def create_database(admin_dsn: str, dbname: str, drop: bool = False) -> str:
    """Create database `dbname`; return its DSN."""
    if drop:
        drop_database(admin_dsn, dbname)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
    return _dsn_for(admin_dsn, dbname)


_ROLE_ATTRS = "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION"


def _ensure_role(conn, name: str, login: bool) -> None:
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
    verb = "ALTER" if exists else "CREATE"
    login_attrs = "LOGIN NOINHERIT" if login else "NOLOGIN"
    conn.execute(
        sql.SQL("{} ROLE {} {} " + _ROLE_ATTRS).format(
            sql.SQL(verb), sql.Identifier(name), sql.SQL(login_attrs)
        )
    )


def apply(admin_dsn: str, dbname: str) -> None:
    if config.APP_PASSWORD is None:
        raise RuntimeError("PHASE_B_APP_PASSWORD not set")
    app = sql.Identifier(config.APP_ROLE)
    with psycopg.connect(_dsn_for(admin_dsn, dbname), autocommit=False) as conn:
        _ensure_role(conn, config.OWNER_ROLE, login=False)
        _ensure_role(conn, config.APP_ROLE, login=True)
        # hash client-side: the plaintext password never reaches the server
        hashed = conn.pgconn.encrypt_password(
            config.APP_PASSWORD.encode(), config.APP_ROLE.encode(), b"scram-sha-256"
        ).decode()
        conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(app, sql.Literal(hashed)))
        conn.execute(sql.SQL("ALTER ROLE {} SET search_path = phase_b, public").format(app))
        memberships = conn.execute(
            "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member "
            "WHERE r.rolname = %s",
            (config.APP_ROLE,),
        ).fetchone()[0]
        if memberships:
            raise RuntimeError(f"{config.APP_ROLE} must not be a member of any other role")

        db = sql.Identifier(dbname)
        conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(db))
        conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(db, app))
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")

        for path in sorted(MIGRATIONS.glob("*.sql")):
            version = path.stem
            has_table = conn.execute(
                "SELECT to_regclass('phase_b.schema_migrations')"
            ).fetchone()[0]
            if has_table and conn.execute(
                "SELECT 1 FROM phase_b.schema_migrations WHERE version = %s", (version,)
            ).fetchone():
                continue
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO phase_b.schema_migrations (version) VALUES (%s) "
                "ON CONFLICT DO NOTHING",
                (version,),
            )
        if not conn.execute("SELECT 1 FROM phase_b.index_meta").fetchone():
            conn.execute(
                "INSERT INTO phase_b.index_meta (embedding_model, embedding_dim) VALUES (%s, %s)",
                (config.EMBEDDING_MODEL, config.EMBEDDING_DIM),
            )
