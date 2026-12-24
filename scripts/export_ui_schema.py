"""BLD-6: write docs/contracts/ui-openapi.json from the pydantic contracts. `npm run api:types` makes the types of the
frontend from it. Run it again after a contract changed:

    uv run python scripts/export_ui_schema.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "contracts" / "ui-openapi.json"
sys.path.insert(0, str(ROOT))
os.environ.setdefault("STORE_DSN", "postgresql://unused")     # phase_b.config wants it; nothing connects

from pydantic.json_schema import models_json_schema      # noqa: E402

from phase_b.api.common import AskBody, ClarifyBody, VerdictBody      # noqa: E402
from phase_b.contracts import response, ui, ui_home, ui_pages      # noqa: E402
from phase_b.contracts.base import Contract      # noqa: E402


def _models() -> list[type]:
    own = [m for mod in (ui, ui_home, ui_pages, response) for m in vars(mod).values()
           if isinstance(m, type) and issubclass(m, Contract) and m.__module__ == mod.__name__]
    return [*own, AskBody, ClarifyBody, VerdictBody]


def schema() -> dict:
    # "serialization": what the server sends (a field with a default is always there)
    modes = {AskBody, ClarifyBody, VerdictBody, ui.Saved, ui.ViewCreate, ui.ViewRun, ui_pages.BoardCreate,
             ui_pages.BoardSave, ui_pages.Pinned, ui_pages.StartPage, ui_pages.WatchRuleBody}
    _, defs = models_json_schema([(m, "validation" if m in modes else "serialization") for m in _models()],
                                 ref_template="#/components/schemas/{model}")
    return {"openapi": "3.1.0", "info": {"title": "Phase B UI contracts", "version": "1"}, "paths": {},
            "components": {"schemas": defs.get("$defs", {})}}


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(schema(), indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(OUT)
