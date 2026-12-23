"""Late data: "data as of" (HON-50 to HON-57). For each table of a card with freshness_source column_max, one
read-only statement through the gateway gives the newest date that is not after today. Built per turn."""
from __future__ import annotations

import asyncio
import logging
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Sequence
from zoneinfo import ZoneInfo

import sqlglot
from sqlglot import exp

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1
from phase_b.contracts.run import QueryRun
from phase_b.flow import problems
from phase_b.gateway import turn_counter
from phase_b.index import policy

log = logging.getLogger("phase_b.freshness")

SPARE_STATEMENTS = 3                   # fewer left: the statement is skipped, so the data never loses its place


def zone_of(info, view: str) -> ZoneInfo:
    """The zone of the area, else of the client. Never the zone of the user."""
    ext = info.views[view].ext if view in info.views else None
    return ZoneInfo((ext.timezone if ext else None) or info.tenant.calendar.timezone)


@dataclass(frozen=True)
class CardDate:
    day: date                          # the oldest date of the tables of the card
    stale_from: datetime               # after this instant the data is late

    def stamp(self, info, run: QueryRun) -> QueryRun:
        """HON-52: midnight of the day in the zone of the area."""
        if run.ir is None:
            return run
        as_of = datetime.combine(self.day, time.min, zone_of(info, run.ir.view))
        return run.model_copy(update={"data_as_of": as_of, "stale_from": self.stale_from})


class Freshness:
    def __init__(self, engine, ctx, gctx, store_connect: Callable):
        self._engine, self._ctx, self._gctx, self._connect = engine, ctx, gctx, store_connect
        self._info = policy.get_model(ctx.manifest)
        self._tables: dict[str, asyncio.Task] = {}          # one statement per table and turn

    async def for_card(self, irs: Sequence[IRv1], now: datetime) -> CardDate | None:
        """None: no date (no such table, a failed or skipped statement)."""
        info, user = self._info, self._ctx.user
        days, limits = [], []
        for table, views in problems.used(info, irs).tables.items():
            ext = info._m.ds_ext.get(table)
            if ext is None or ext.freshness_source != "column_max" or not ext.freshness_column:
                continue
            column = f"{table}.{ext.freshness_column}"
            access = [policy.resolve(info, user, view, table) for view in views]
            if any(a.kind == "DENIED" or column in a.blocked for a in access):
                continue
            zone = zone_of(info, sorted(views)[0])
            task = self._tables.get(table)
            if task is None:
                task = self._tables[table] = asyncio.ensure_future(
                    self._newest(table, column, now.astimezone(zone).date(), zone))
            day, failed = await task
            if failed:                  # never claim a newer date than the unread table may have
                return None
            if day is None:
                continue
            hours = ext.stale_after_hours or info.tenant.stale_after_hours
            days.append(day)
            limits.append(datetime.combine(day, time.min, zone) + timedelta(hours=hours))
        return CardDate(min(days), min(limits)) if days else None

    def _room(self) -> bool:
        with closing(self._connect()) as conn:
            taken = turn_counter.count(conn, self._ctx.tenant_id, self._gctx.turn_id)
        return LIMITS.max_total_warehouse_statements_per_turn - taken >= SPARE_STATEMENTS

    async def _newest(self, table: str, column: str, today: date, zone: ZoneInfo) -> tuple[date | None, bool]:
        """(day, failed). The whole table is read and one value comes back."""
        try:
            if not await asyncio.to_thread(self._room):
                return None, True
            dialect = self._engine.dialect
            read = self._info._m.dialect
            value = sqlglot.parse_one(self._info.expr(column), read=read)
            before = exp.cast(exp.Literal.string((today + timedelta(days=1)).isoformat()), "date")
            sql = (exp.select(exp.Max(this=value.copy()))
                   .from_(exp.to_table(self._info.table(table), dialect=read))
                   .where(exp.LT(this=value.copy(), expression=before))).sql(dialect=dialect)
            found = await self._engine.read(sql, self._gctx)
            if isinstance(found, datetime):
                aware = found if found.tzinfo else found.replace(tzinfo=timezone.utc)
                return min(aware.astimezone(zone).date(), today), False
            return (None if found is None else date.fromisoformat(str(found)[:10])), False
        except Exception as e:      # noqa: BLE001 - HON-57: the card still answers
            log.warning("freshness statement failed: %s", type(e).__name__)
            return None, True


def freshness_for(engine, store_connect: Callable) -> Callable:
    """TurnDeps.freshness_for: (LoadedContext, GatewayContext) -> Freshness of one turn."""
    return lambda ctx, gctx: Freshness(engine, ctx, gctx, store_connect)
