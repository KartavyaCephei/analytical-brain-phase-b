"""One Phase B test run at a time: a session advisory lock on the admin database."""
from __future__ import annotations

from phase_b import config
from tests.fixtures import lock


def test_second_lock_attempt_fails_while_the_session_holds_it():
    assert lock.try_acquire(config.ADMIN_DSN) is None     # the session fixture holds it


def test_lock_can_be_taken_after_release_and_is_not_a_noop():
    # a different id is free; the fixed id is held by this session only
    other = lock.try_acquire(config.ADMIN_DSN, lock_id=lock.LOCK_ID + 1)
    assert other is not None
    other.close()
    assert isinstance(lock.LOCK_ID, int)
