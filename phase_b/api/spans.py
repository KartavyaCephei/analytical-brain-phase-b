"""Span export with an allowlist (SEC-7). Only these fields leave the process: step name, latency,
tokens, cost, route, member ids, error code, status (and the tenant tag that `delete_tenant` uses
to remove Langfuse traces). The question text, SQL, filter values, rows, tokens and headers are
never kept: an unknown field is dropped, a value of the wrong shape is dropped."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from phase_b import config

ALLOWED_FIELDS = frozenset({"step", "latency_ms", "status", "route", "member_ids", "tokens_in",
                            "tokens_out", "cost_usd", "error_code", "tags"})
_CODE = re.compile(r"[a-z0-9_.:-]{1,64}")
_ID = re.compile(r"[A-Za-z0-9_.:,-]{1,200}")      # ids and codes only: no spaces, quotes, text
_NUM = ("latency_ms", "tokens_in", "tokens_out", "cost_usd")
_STR = ("step", "status", "route", "error_code")
_LIST = ("member_ids", "tags")
LOG_PATH = config.ROOT / "logs" / "api_spans.jsonl"       # git-ignored


def export_span(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in _STR:
        v = raw.get(k)
        if v is None:
            out[k] = None if k in raw else out.get(k)
        elif isinstance(v, str) and (_ID if k == "route" else _CODE).fullmatch(v):
            out[k] = v
    for k in _NUM:
        v = raw.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[k] = v
    for k in _LIST:
        v = raw.get(k)
        if isinstance(v, (list, tuple)) and all(isinstance(x, str) and _ID.fullmatch(x) for x in v):
            out[k] = list(v)
    return {k: v for k, v in out.items() if k in ALLOWED_FIELDS and (v is not None or k == "error_code")}


def jsonl_exporter(path: Path = LOG_PATH) -> Callable[[dict], None]:
    """Local mode: append the allowlisted span as one JSON line. No network call."""
    def emit(span: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(export_span(span)) + "\n")
    return emit
