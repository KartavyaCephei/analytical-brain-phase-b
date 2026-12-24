"""Step 17 (spec block EF 6.3): the Home page of an area. Only names and view ids: no warehouse query, no AI. Which
section is there, and what this user may see, is decided by flow/standard_views.py."""
from __future__ import annotations

from phase_b.contracts.ui_home import HomeCard, HomeMain, HomeRanking, HomeReply, HomeSections
from phase_b.flow import b6_resolve, fmt, naming
from phase_b.flow import saved_views as sv
from phase_b.flow import standard_views as std
from phase_b.flow.b1_load import LoadedContext
from phase_b.index import policy

PERIODS = [7, 30, 90]          # HOM-2
MAX_KPIS = 3                   # HOM-4


def default_area(ctx: LoadedContext) -> str | None:
    """The tenant's default area when this user may use it, else the first one in model order that he may use."""
    info = policy.get_model(ctx.manifest)
    allowed = policy.allowed_views(info, ctx.user)
    if info.tenant.default_view in allowed:
        return info.tenant.default_view
    return next((v for v in info.views if v in allowed), None)


def page(deps, ctx: LoadedContext, area: str | None) -> HomeReply:
    info = policy.get_model(ctx.manifest)
    area = area or default_area(ctx)
    if area not in policy.allowed_views(info, ctx.user):      # UI-9: forbidden and unknown give the same reply
        raise sv.Refused(*sv.NOT_FOUND)
    today = b6_resolve.local_today(deps.now(), info.tenant.calendar.timezone)
    return HomeReply(date_text=fmt.local_date(today, info.tenant.locale), client_name=info.tenant.display_name,
                     area_label=naming.display_name(info, f"view:{area}"), periods=PERIODS,
                     sections=_sections(ctx, area))


def _sections(ctx: LoadedContext, area: str) -> HomeSections:
    info = policy.get_model(ctx.manifest)
    view = info.views[area]
    settings = view.ext.page
    if settings is None:                                      # HOM-8: the page is not set up
        return HomeSections()

    def shown(kind: str) -> std.Setting | None:
        need = std.setting(ctx, area, kind)
        return need if need is not None and std.may_see(ctx, area, need) else None

    out = HomeSections(kpis=[HomeCard(view_id=f"std:{area}:metric:{m}") for m in view.ext.default_kpis
                             if m != settings.main_measure and shown(f"metric:{m}")][:MAX_KPIS])
    if (main := shown("main")) is not None:
        split = "" if main.dimension is None else naming.display_name(info, main.dimension)
        out.main = HomeMain(view_id=f"std:{area}:main", split_label=split)
    if shown("focus") is not None:
        out.focus = HomeCard(view_id=f"std:{area}:focus")
    if (ranking := shown("ranking")) is not None and shown("ranking_detail") is not None:
        chosen = settings.filter_dimension
        if chosen is not None and not std.may_see(ctx, area, std.Setting([], chosen)):
            chosen = None
        out.ranking = HomeRanking(view_id=f"std:{area}:ranking", detail_view_id=f"std:{area}:ranking_detail",
                                  label=naming.display_name(info, ranking.dimension), filter_dimension=chosen,
                                  filter_label=None if chosen is None else naming.display_name(info, chosen))
    return out
