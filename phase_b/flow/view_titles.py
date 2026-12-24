"""Steps 15 and 16: which view ids a user may put on a board, and the title of each."""
from __future__ import annotations

from collections.abc import Callable

from pydantic import ValidationError

from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.db import views as db_views
from phase_b.flow import saved_views, standard_views


def _standard(ctx, view_id: str) -> str | None:
    """The title of "std:<area>:<kind>" or "std:<area>:metric:<measure id>". `ranking_detail` needs a chosen value and
    `main` is a part of Home, so they are no tiles (as in POST /views)."""
    parts = view_id.split(":", 2)
    if len(parts) != 3 or parts[2] in ("ranking_detail", "main"):
        return None
    need = standard_views.setting(ctx, parts[1], parts[2])
    if need is None or not standard_views.may_see(ctx, parts[1], need):
        return None
    return standard_views.title_of(ctx, parts[2], need)


def _pinned(ctx, title: str, plan: dict) -> str:
    """SAV-4: a stored title can name a member that is gone or that this user may not see now."""
    try:
        irs = PlannedSubQuestion.model_validate(plan).query_plans
    except ValidationError:                           # stored by another version of the product
        return saved_views.NEUTRAL_TITLE
    return title if saved_views.names_status(ctx, irs) == "ok" else saved_views.NEUTRAL_TITLE


def titles_of(store_connect: Callable, ctx, view_ids: list[str]) -> dict[str, str]:
    """The title of each view that this user has or may use; a missing id is absent. One query for the stored ones."""
    found = {v: title for v in view_ids if v.startswith("std:") and (title := _standard(ctx, v)) is not None}
    stored = [v for v in view_ids if ":" not in v]
    if stored:
        found |= {view_id: _pinned(ctx, title, plan)
                  for view_id, title, plan in db_views.titles(store_connect, ctx, stored)}
    return found
