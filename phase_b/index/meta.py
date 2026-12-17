"""Embedding metadata check at startup."""
from __future__ import annotations


class EmbeddingMetaMismatch(RuntimeError):
    code = "embedding_dim_mismatch"


def check_embedding_meta(conn, model: str, dim: int) -> None:
    row = conn.execute(
        "SELECT embedding_model, embedding_dim FROM phase_b.index_meta"
    ).fetchone()
    if row is None:
        raise EmbeddingMetaMismatch("index_meta missing")
    m, d = row
    if (m, d) != (model, dim):
        raise EmbeddingMetaMismatch(
            f"embedding_dim_mismatch: index has {m}/{d}, config has {model}/{dim}"
        )
