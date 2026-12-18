"""Type-tagged JSON for cache rows, cache keys and audit parameters.
A value is [tag, text] (None is [\"n\"]), so 1 and \"1\" differ and a cache hit returns the same
Python types."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal


def encode_value(v):
    # bool before int, datetime before date
    if v is None:
        return ["n"]
    if isinstance(v, bool):
        return ["b", "1" if v else "0"]
    if isinstance(v, int):
        return ["i", str(v)]
    if isinstance(v, float):
        return ["f", repr(v)]
    if isinstance(v, Decimal):
        return ["d", str(v)]
    if isinstance(v, str):
        return ["s", v]
    if isinstance(v, datetime):
        return ["T", v.isoformat()]
    if isinstance(v, date):
        return ["D", v.isoformat()]
    if isinstance(v, time):
        return ["t", v.isoformat()]
    if isinstance(v, timedelta):
        return ["u", str(v.total_seconds())]
    if isinstance(v, uuid.UUID):
        return ["g", str(v)]
    if isinstance(v, (bytes, bytearray, memoryview)):
        return ["x", bytes(v).hex()]
    raise TypeError(f"cannot encode a {type(v).__name__}")


_DECODE = {
    "n": lambda s: None, "b": lambda s: s == "1", "i": int, "f": float, "d": Decimal,
    "s": str, "T": datetime.fromisoformat, "D": date.fromisoformat, "t": time.fromisoformat,
    "u": lambda s: timedelta(seconds=float(s)), "g": uuid.UUID, "x": bytes.fromhex,
}


def decode_value(item):
    tag, *rest = item
    return _DECODE[tag](*rest) if rest else _DECODE[tag](None)


def encode_params(params) -> list | dict:
    """JSON form of statement parameters: a list (also for None) or a dict for named ones."""
    if params is None:
        return []
    if isinstance(params, dict):
        return {str(k): _audit_value(v) for k, v in params.items()}
    return [_audit_value(v) for v in params]


def _audit_value(v):
    try:
        return encode_value(v)
    except TypeError:
        return ["?", type(v).__name__ + ":" + str(v)]    # audit and key must never fail


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
