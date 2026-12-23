"""The local re-ranker over the hits of B3's joined search. It only orders: it adds no member and removes none, it
gets only members the user may see, and exact name matches stay in front. Any failure or a too long run keeps the
order of the joined search; the trace gets a code, the user gets no error."""
from __future__ import annotations

import logging
import math
import threading
import time
from typing import Callable

from phase_b.config import LIMITS
from phase_b.contracts.pack import ContextPack
from phase_b.flow import b4_plan
from phase_b.flow.b1_load import LoadedContext
from phase_b.index import cards, policy, rerank

log = logging.getLogger("phase_b.rerank")

ScoreFn = Callable[[str, list[str]], list[float]]
_SEARCH = {"vector", "fts", "exact", "names", "fuzzy"}
_busy = threading.Lock()        # one scorer call at a time, so that a hung one never stacks up more


def _timed(score_fn: ScoreFn, query: str, docs: list[str]) -> list[float]:
    """score_fn in a daemon thread, limited to LIMITS.rerank_timeout_ms including the wait for an earlier call."""
    deadline = time.monotonic() + LIMITS.rerank_timeout_ms / 1000
    if not _busy.acquire(timeout=LIMITS.rerank_timeout_ms / 1000):
        raise TimeoutError
    done, box = threading.Event(), {}

    def work():
        try:
            box["scores"] = score_fn(query, docs)
        except BaseException as e:      # noqa: BLE001 - handed to the caller
            box["error"] = e
        finally:
            _busy.release()
            done.set()

    threading.Thread(target=work, daemon=True, name="rerank").start()
    if not done.wait(max(0.0, deadline - time.monotonic())):
        raise TimeoutError
    if "error" in box:
        raise box["error"]
    return box["scores"]


def order(question: str, ctx: LoadedContext, hits: list[str], exact: set[str],
          score_fn: ScoreFn) -> tuple[list[str], dict | None]:
    """(new order of the search hits, trace fields or None when nothing was to order). `hits` is the joined order.
    Result: the exact matches, then the first LIMITS.rerank_candidates other hits by score, then the rest."""
    started = time.monotonic()
    trace: dict = {}
    try:
        info = policy.get_model(ctx.manifest)
        allowed = policy.allowed_members(info, ctx.user)
        text = {r["member_id"]: r["card_text"] for r in cards.card_rows(info)}     # the text the search uses
        first = [m for m in hits if m in exact]
        scored = [m for m in hits if m not in exact and m in allowed and m in text][:LIMITS.rerank_candidates]
        if len(scored) < 2:
            return hits, None
        trace["candidates"] = len(scored)
        scores = _timed(score_fn, question, [text[m] for m in scored])
        if len(scores) != len(scored) or not all(math.isfinite(s) for s in scores):
            raise ValueError("bad scores")
        best = [m for _, m in sorted(zip(scores, scored), key=lambda x: -x[0])]     # stable: ties keep the order
        taken = set(first) | set(best)
        hits = first + best + [m for m in hits if m not in taken]
    except TimeoutError:
        trace["code"] = "rerank_timeout"
    except rerank.Unavailable:
        trace["code"] = "rerank_unavailable"
    except Exception as e:              # noqa: BLE001 - the search order is used
        log.warning("re-ranker failed: %s", type(e).__name__)
        trace["code"] = "rerank_failed"
    trace["ms"] = int((time.monotonic() - started) * 1000)
    return hits, trace


def apply(pack: ContextPack, question: str, ctx: LoadedContext,
          score_fn: ScoreFn | None) -> tuple[ContextPack, dict | None]:
    """The pack after B3, re-ordered only when not everything goes into the B4 prompt: a catalog that B3 did not
    send whole, or a whole one whose members and definitions do not all fit (b4_plan.everything_fits)."""
    if score_fn is None or pack.not_covered or (pack.whole_catalog and b4_plan.everything_fits(pack, ctx)):
        return pack, None
    by_id = {m.member_id: m for m in pack.members}
    hits = [m.member_id for m in pack.members if _SEARCH & set(m.sources)]
    new, trace = order(question, ctx, hits, {m for m in hits if "exact" in by_id[m].sources}, score_fn)
    if new == hits:
        return pack, trace
    rest = [m for m in pack.members if not _SEARCH & set(m.sources)]
    return pack.model_copy(update={"members": [by_id[m] for m in new] + rest}), trace
