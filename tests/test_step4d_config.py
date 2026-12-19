"""Step 4d: new Limits keys; s2 lookup_values uses the configured similarity floor."""
from __future__ import annotations

import dataclasses
from pathlib import Path

from phase_b.config import LIMITS
from phase_b.db import connect
from phase_b.index import s2
from tests.test_step2_index import _allrows_user, _put_values, _world


def test_new_limits_keys_and_defaults():
    assert LIMITS.max_share_slices == 7
    assert isinstance(LIMITS.suggestion_min_similarity, float)
    assert 0 < LIMITS.suggestion_min_similarity < 1
    assert LIMITS.suggestion_min_similarity == 0.3


def test_new_limits_keys_can_be_overridden():
    lim = dataclasses.replace(LIMITS, max_share_slices=5, suggestion_min_similarity=0.6)
    assert lim.max_share_slices == 5 and lim.suggestion_min_similarity == 0.6
    assert LIMITS.max_share_slices == 7


def test_s2_source_has_no_literal_similarity_floor():
    src = Path(s2.__file__).read_text(encoding="utf-8")
    assert "> 0.3" not in src and ">0.3" not in src


def test_lookup_values_uses_the_configured_floor(fx, app_conn):
    w = _world(fx, app_conn, cards_on=False)
    value, term = "zorbaquint", "zorbaquxyt"
    _put_values(app_conn, w.tenant, 1, [(w.dim, value, False, None)])
    with connect.tenant_scope(app_conn, w.tenant):
        sim = app_conn.execute("SELECT similarity(%s, %s)", (s2.normalize(value),
                                                            s2.normalize(term))).fetchone()[0]
    assert 0.1 < sim < 0.9 and s2.normalize(term) not in s2.normalize(value)
    low = dataclasses.replace(LIMITS, suggestion_min_similarity=sim - 0.05)
    high = dataclasses.replace(LIMITS, suggestion_min_similarity=sim + 0.05)
    stub = s2.StubLiveLookup()
    kw = dict(conn=app_conn, tenant_id=w.tenant, version=1)
    got_low = s2.lookup_values(w.dim, term, w.doc, _allrows_user(w), stub, limits=low, **kw)
    got_high = s2.lookup_values(w.dim, term, w.doc, _allrows_user(w), stub, limits=high, **kw)
    assert value in got_low
    assert value not in got_high
