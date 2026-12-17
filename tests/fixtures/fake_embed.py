"""Deterministic fake embedding for tests: hashed bag of words, unit length, 384 values."""
from __future__ import annotations

import hashlib
import math
import re

from phase_b import config


def fake_embed(texts: list[str]) -> list[list[float]]:
    out = []
    for t in texts:
        v = [0.0] * config.EMBEDDING_DIM
        for w in re.findall(r"\w+", t.lower()):
            h = int.from_bytes(hashlib.sha256(w.encode()).digest()[:4], "big")
            v[h % config.EMBEDDING_DIM] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append([x / n for x in v])
    return out
