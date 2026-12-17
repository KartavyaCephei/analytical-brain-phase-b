"""One Phase B test run (or measurement) at a time, per Postgres cluster: a session advisory
lock on the admin DSN's database. The connection holds it until closed."""
from __future__ import annotations

import psycopg

LOCK_ID = 7_201_217_000_001      # fixed constant for Phase B test runs


def try_acquire(admin_dsn: str, lock_id: int = LOCK_ID):
    """Return the open connection holding the lock, or None when another session holds it."""
    conn = psycopg.connect(admin_dsn, autocommit=True)
    if conn.execute("SELECT pg_try_advisory_lock(%s)", (lock_id,)).fetchone()[0]:
        return conn
    conn.close()
    return None
