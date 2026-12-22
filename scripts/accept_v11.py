"""Acceptance on a company that is not in this repository (v1.1 GEN-3 to GEN-6, spec section 14). No LLM call.

    uv run python scripts/accept_v11.py FOLDER [--out REPORT.md]

FOLDER has company/ (model.yaml, data.py, expected.sql) and questions.yaml (a query plan and the expected query or
refusal of each question). The company is published in a throw-away database; every plan runs through dates, policy,
engine and shape, and its rows are compared with the hand-written SQL. Needs the test database, like the tests."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("folder", type=Path)
    args.add_argument("--out", type=Path, default=ROOT / "logs" / "accept_v11.md")
    opts = args.parse_args()
    os.environ["PHASE_B_ACCEPT_FOLDER"] = str(opts.folder.resolve())
    os.environ["PHASE_B_ACCEPT_REPORT"] = str(opts.out.resolve())
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    code = pytest.main(["tests/acceptance_v11.py", "-q", "--tb=line", "-p", "no:cacheprovider"])
    print(f"Report: {opts.out}")
    return int(code)


if __name__ == "__main__":
    sys.exit(main())
