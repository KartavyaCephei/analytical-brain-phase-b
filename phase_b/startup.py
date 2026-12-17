"""Startup checks."""
from __future__ import annotations

from phase_b import config
from phase_b.index.meta import check_embedding_meta


def check_startup(conn) -> None:
    check_embedding_meta(conn, config.EMBEDDING_MODEL, config.EMBEDDING_DIM)
