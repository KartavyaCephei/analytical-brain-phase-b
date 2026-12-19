"""The test role table: who the test UI may sign in as. Synthetic names only (spec 0.1, SEC-6).
Used for signed TEST tokens only; the API accepts a token only if the server key verifies it."""
from __future__ import annotations

import json
import os
from pathlib import Path

ROLE_FILE = Path(__file__).with_name("test_roles.json")


def load_roles(path: Path | None = None) -> list[dict]:
    """The path argument wins, then PHASE_B_TEST_ROLES_FILE, then the default file."""
    if path is None:
        path = Path(os.environ.get("PHASE_B_TEST_ROLES_FILE") or ROLE_FILE)
    return json.loads(path.read_text(encoding="utf-8"))
