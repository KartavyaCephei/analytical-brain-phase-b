"""Step 4b (B6) test helpers: calendar settings read from the synthetic model documents, and
test-only variants. Synthetic names only."""
from __future__ import annotations

from pathlib import Path

from phase_b.contracts.s1_ext import CalendarConfig
from tests.fixtures import helpers as h

FIXTURES = Path(__file__).parent


def calendar_raw(name: str) -> dict:
    """The calendar block of F-alpha ("alpha") or F-beta ("beta"), as written in the model."""
    return dict(h.tenant(h.read_doc(FIXTURES / name / "model.yaml"))["calendar"])


def calendar(name: str, **overrides) -> CalendarConfig:
    return CalendarConfig(**{**calendar_raw(name), **overrides})
