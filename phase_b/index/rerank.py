"""Local cross-encoder re-ranker (fastembed). Loaded once from the local model cache, never downloaded here; a load
that failed is not tried again (a restart does). Tests inject a fake scorer."""
from __future__ import annotations

import logging
import threading

from phase_b import config

log = logging.getLogger("phase_b.rerank")

_model = None
_failed = False
_lock = threading.Lock()


class Unavailable(Exception):
    """The model is not there or cannot be loaded."""


def _create():
    from fastembed.rerank.cross_encoder import TextCrossEncoder   # lazy: importing this module never loads the model
    return TextCrossEncoder(config.RERANK_MODEL, local_files_only=True)


def load():
    global _model, _failed
    with _lock:
        if _model is None and not _failed:
            try:
                _model = _create()
            except Exception as e:      # noqa: BLE001 - retrieval goes on without the re-ranker
                _failed = True
                log.warning("re-ranker not loaded: %s", type(e).__name__)
        if _model is None:
            raise Unavailable()
        return _model


def score(query: str, documents: list[str]) -> list[float]:
    """One score per document; higher fits better."""
    return [float(s) for s in load().rerank(query, documents)]


def warm() -> None:
    """Load and run once, so that the first question does not pay for it. Never raises."""
    try:
        score("warm", ["warm"])
    except Exception as e:              # noqa: BLE001 - start-up goes on
        log.warning("re-ranker not warmed: %s", type(e).__name__)
