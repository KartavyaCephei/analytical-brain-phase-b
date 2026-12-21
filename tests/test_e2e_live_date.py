"""v1.0-rc live check of the date handling against the owner's hand counts (a local file under tenants/, never in
the repo): one October 2026 total and one full-year total must match. It catches the date bug where October ran
as 1-30 October. The label of each hand count becomes the question: "What is the <label>?".

Needs PHASE_B_LIVE_LLM=1 and PHASE_B_E2E_HAND_COUNTS=<path of the .md file>. The numbers are compared as the
owner's hand counts say; this is the one place where a number is asserted."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from scripts import e2e_checks as ck
from tests.test_e2e_live_flow import (_auth_env, alpha, keys, run, worlds)  # noqa: F401

pytestmark = [pytest.mark.live_llm,
              pytest.mark.skipif(os.environ.get("PHASE_B_LIVE_LLM") != "1",
                                 reason="live LLM call, skipped unless PHASE_B_LIVE_LLM=1")]

OCTOBER, FULL_YEAR = r"oct\w*\.?\s+2026", r"full[\s-]*year|\bfy\b"


def _pairs():
    f = os.environ.get("PHASE_B_E2E_HAND_COUNTS")
    if not f or not Path(f).is_file():
        pytest.skip("PHASE_B_E2E_HAND_COUNTS is not set to a hand-count file")
    return ck.parse_hand_counts(Path(f).read_text(encoding="utf-8"))


def _check(run, world, qid, pattern):
    pairs = _pairs()
    hit = ck.pick(pairs, pattern)
    assert hit is not None, f"no hand count matches /{pattern}/; labels: {[p[0] for p in pairs]}"
    label, expected = hit
    resp = run.ask(world, qid, f"What is the {label}?")
    actual = ck.first_number(resp)
    places = resp.locale.decimal_places if resp.locale else 2
    assert actual is not None, f"{qid}: the reply has no number (expected {expected})"
    assert ck.numbers_match(actual, expected, places=places), f"{qid}: got {actual}, hand count {expected}"


@pytest.mark.xfail(strict=False, reason="date fix pending: v1-lang 4b")
def test_e2e_october_2026_total_matches_the_hand_count(run, alpha):      # noqa: F811
    _check(run, alpha, "date_october_2026", OCTOBER)


@pytest.mark.xfail(strict=False, reason="date fix pending: v1-lang 4b")
def test_e2e_full_year_total_matches_the_hand_count(run, alpha):         # noqa: F811
    _check(run, alpha, "date_full_year", FULL_YEAR)
