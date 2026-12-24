"""Step 11 (spec block EF 5.1.2): GET /me, what the header and the Ask page show. Only members that this user may see
are named. A part without its value is null. The one warehouse read is the data date, through the gateway."""
from __future__ import annotations

import asyncio
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from phase_b import config
from phase_b.api.common import Api, HttpError
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.ui import AreaRef, Example, MeReply
from phase_b.flow import b6_resolve, fmt, home, number_text
from phase_b.flow.naming import display_name, readable
from phase_b.index import policy

log = logging.getLogger("phase_b.api.me")
DATA_UP_TO = "Data up to {date}"
BY, OVER_TIME = "{measure} by {dimension}", "{measure} over time"
MAX_EXAMPLES = 3                        # ASK-104
DATE_WAIT_SECONDS = 5.0                 # then the header goes out without the date
_READS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="me-date")    # own pool: a slow read holds no request


def _newest_day(api: Api, ctx, irs: list[IRv1], now: datetime) -> date | None:
    """The date of the data, as on a card (flow/freshness.py). A failure or a long wait gives None."""
    make = getattr(api.turn_deps, "freshness_for", None)
    if make is None or not irs:
        return None

    def read():
        from phase_b.flow import turn                  # heavy import: only when a statement runs
        return asyncio.run(make(ctx, turn.gateway_context(ctx, uuid.uuid4().hex)).for_card(irs, now))

    try:
        found = _READS.submit(read).result(timeout=DATE_WAIT_SECONDS)
    except Exception as e:      # noqa: BLE001 - /me answers without the date; a message could hold data
        log.warning("data date not read: %s", type(e).__name__)
        return None
    return None if found is None else found.day


def _nothing_to_show(info, user, areas: list[str], visible: dict) -> bool:
    """Zero grants (no role with all rows, no row grant) and no default measure of any area to see (an area without
    default measures: none of its measures). B1 keeps the areas of such a role (the tables without row rules stay
    open), so a role whose measures are open is let in."""
    names = {r for r in user.roles if r in info.roles}
    granted = any(info.roles[r].access_scope == "all_rows" for r in names) \
        or any(g.role in names for g in info.tenant.row_grants)
    return not granted and not any(a in visible.get(m, ()) for a in areas
                                   for m in info.views[a].ext.default_kpis or info.views[a].measures)


def _examples(info, ctx, view: str, kpis: list[str], visible: dict) -> list[Example]:
    ext = info.views[view].ext
    ranking = ext.page.ranking_dimension if ext.page else None
    if ranking and (view not in visible.get(ranking, ()) or info.personal.kind(ranking) != "allow"):
        ranking = None
    timed = view in visible.get(ext.default_time_dim, ())
    out: list[str] = []
    for measure in kpis:
        name = display_name(info, measure)
        if ranking:
            out.append(BY.format(measure=name, dimension=display_name(info, ranking)))
        if timed:
            out.append(OVER_TIME.format(measure=name))
    return [Example(question=q) for q in out[:MAX_EXAMPLES]]


def _me(api: Api, user) -> MeReply:
    ctx = api.load(user)
    info = policy.get_model(ctx.manifest)
    tenant, locale = info.tenant, info.tenant.locale
    areas = [v for v in info.views if v in ctx.allowed_views]
    default = home.default_area(ctx)                 # the area that Home opens
    ext = info.views[default].ext
    zone = b6_resolve.effective_timezone(None, ctx.user.timezone, tenant.calendar.timezone)
    now = api.turn_deps.now() if api.turn_deps is not None else datetime.now(timezone.utc)
    visible = policy.member_views(info, ctx.user)
    if _nothing_to_show(info, ctx.user, areas, visible):
        raise HttpError(403, "no_access")
    kpis = [m for m in ext.default_kpis if default in visible.get(m, ())]
    measures = kpis or [m for m in info.views[default].measures if default in visible.get(m, ())][:1]
    irs = [IRv1(view=default, measures=measures, time=TimeRange(kind="all_time"))] if measures else []
    day = _newest_day(api, ctx, irs, now)
    onboards = any(info.roles[r].can_open_onboarding for r in ctx.user.roles if r in info.roles)
    return MeReply(
        user_id=ctx.user.user_id, client_name=tenant.display_name, area_label=ext.label,
        onboarding_url=config.ONBOARDING_URL if onboards else None,
        data_as_of_text=None if day is None else DATA_UP_TO.format(date=fmt.local_date(day, locale)),
        locale=locale.babel_locale, timezone=zone,
        today_text=number_text.weekday_date(now.astimezone(ZoneInfo(zone)).date(), locale),
        can_view_sql=True,                               # every user (owner, 23 Dec 2026)
        default_area=default,
        areas=[AreaRef(name=v, label=info.views[v].ext.label or readable(v)) for v in areas],
        examples=_examples(info, ctx, default, kpis, visible))


def router(api: Api) -> APIRouter:
    out = APIRouter()

    @out.get("/me")
    async def me(request: Request):
        def work(token, user):
            return _me(api, user).model_dump(mode="json"), {}
        return await run_in_threadpool(api.handle, "api.me", request, work)

    return out
