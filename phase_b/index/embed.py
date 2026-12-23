"""Text embeddings: fastembed `bge-small` (adapted from the POC). The model loads on first use,
never at import. Tests inject a fake `embed_fn`; the real model is never loaded in tests."""
from __future__ import annotations

from typing import Callable

from phase_b import config

EmbedFn = Callable[[list[str]], list[list[float]]]

MODEL_NAMES = {"bge-small": "BAAI/bge-small-en-v1.5"}
MODEL_NAME = MODEL_NAMES[config.EMBEDDING_MODEL]
_model = None


def embed(texts: list[str]) -> list[list[float]]:
    """Embed `texts` with the platform model; each vector has config.EMBEDDING_DIM values."""
    global _model
    if not texts:
        return []
    if _model is None:
        from fastembed import TextEmbedding  # lazy: importing this module never loads the model
        _model = TextEmbedding(MODEL_NAME)
    vectors = [v.tolist() for v in _model.embed(list(texts))]
    check_dim(vectors)
    return vectors


def check_dim(vectors: list[list[float]]) -> None:
    for v in vectors:
        if len(v) != config.EMBEDDING_DIM:
            raise ValueError(
                f"embedding_dim_mismatch: model gave {len(v)}, config has {config.EMBEDDING_DIM}")


def question_text(text: str) -> str:
    """The BGE instruction is for a query only, never for stored cards or names."""
    return text if text.startswith(config.EMBEDDING_QUERY_PREFIX) else config.EMBEDDING_QUERY_PREFIX + text
