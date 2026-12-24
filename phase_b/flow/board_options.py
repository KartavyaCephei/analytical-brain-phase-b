"""Step 16 (DSH-3, DSH-5): which standard blocks and value filters a user may choose for a dashboard, for each area. Only
what POST /views and GET /values of this user would accept, so a kind without its setting or right is not named."""
from __future__ import annotations

from phase_b.contracts.ui_pages import BoardArea, BoardFilter, BoardKind, BoardOptions
from phase_b.flow import naming, standard_views
from phase_b.flow.saved_views import Refused, filter_dimension
from phase_b.index import policy

# kind -> its name in "Add a block"; None: the name of its dimension
_KINDS = {"metric": "Metric", "trend": "Trend", "split": None, "kpis": "Performance", "ranking": None}


def _kinds(ctx, info, area: str) -> list[BoardKind]:
    out = []
    for kind, label in _KINDS.items():
        need = standard_views.setting(ctx, area, kind)
        if need is not None and standard_views.may_see(ctx, area, need):
            out.append(BoardKind(kind=kind, label=label or naming.display_name(info, need.dimension)))
    return out


def _filters(ctx, info, area: str) -> list[BoardFilter]:
    page = info.views[area].ext.page
    out = []
    for dimension in dict.fromkeys([page.ranking_dimension, page.filter_dimension] if page else []):
        try:
            if dimension is not None and area in filter_dimension(ctx, dimension):
                out.append(BoardFilter(dimension=dimension, label=naming.display_name(info, dimension)))
        except Refused:                               # not visible, or personal data
            pass
    return out


def options(ctx) -> BoardOptions:
    info = policy.get_model(ctx.manifest)
    allowed = policy.allowed_views(info, ctx.user)
    areas = [BoardArea(area=a, label=naming.display_name(info, f"view:{a}"), kinds=_kinds(ctx, info, a),
                       filters=_filters(ctx, info, a)) for a in info.views if a in allowed]
    return BoardOptions(areas=[a for a in areas if a.kinds or a.filters])
