"""One gateway statement behind the distinct-values route.

The route validates visibility/PII and supplies policy.value_predicates. This source
resolves every SQL identifier through the model and refuses cross-dataset filters:
the single-table distinct query must never silently drop a filter or invent a join.

Like CubeLiveLookup, the per-turn factory binds the owning event loop. Sync fetch
calls from worker threads submit to that loop, preserving its Gateway semaphore and
the exact GatewayContext. Standalone sync use runs its own loop.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor

from phase_b.config import LIMITS
from phase_b.contracts.ir import Filter
from phase_b.contracts.user import UserContext
from phase_b.flow.b1_load import LoadedContext
from phase_b.flow.routes import Predicates
from phase_b.gateway.gateway import Gateway, GatewayContext
from phase_b.index import policy
from phase_b.s1 import value_meaning


_COMPARISONS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
# Same bounded worker wait as LiveLookup; the gateway owns the statement timeout.
_WAIT_SECONDS = 4 * LIMITS.per_query_timeout_seconds


def _filter_sql(expression: str, f: Filter, marker: str, dialect: str) -> tuple[str, list]:
    """Translate the closed Filter operator set; no value is interpolated into SQL."""
    op, values = f.op, list(f.values)
    if op in ("is_null", "is_not_null"):
        if values:
            raise ValueError("null filter operators take no values")
        return f"{expression} IS {'NOT ' if op == 'is_not_null' else ''}NULL", []
    if op in ("eq", "neq", "in", "not_in"):
        negative = op in ("neq", "not_in")
        if not values:
            # Empty membership has no matches; its complement has every value.
            if negative:
                return (f"{expression} IS NOT NULL" if f.null_policy == "exclude" else "1 = 1"), []
            return "1 = 0", []
        if len(values) == 1 and op in ("eq", "neq"):
            sql = f"{expression} {'<>' if negative else '='} {marker}"
        else:
            slots = ", ".join(marker for _ in values)
            sql = f"{expression} {'NOT IN' if negative else 'IN'} ({slots})"
        if negative and f.null_policy != "exclude":
            sql = f"({sql} OR {expression} IS NULL)"
        return sql, values
    if op in _COMPARISONS:
        if len(values) != 1:
            raise ValueError("comparison filter operators require one value")
        return f"{expression} {_COMPARISONS[op]} {marker}", values
    if op == "between":
        if len(values) != 2:
            raise ValueError("between requires two values")
        return f"{expression} BETWEEN {marker} AND {marker}", values
    if op == "contains":
        if not values or any(not isinstance(v, str) for v in values):
            raise ValueError("contains requires one or more text values")
        patterns = []
        for value in values:
            escaped = value.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            if dialect == "tsql":
                escaped = escaped.replace("[", "![")
            patterns.append("%" + escaped + "%")
        return "(" + " OR ".join(f"{expression} LIKE {marker} ESCAPE '!'" for _ in patterns) + ")", patterns
    raise ValueError("unsupported filter operator")


class GatewayDistinctSource:
    """DistinctValuesSource backed only by Gateway.run.

    `dialect` defaults to the ModelInfo/PostgreSQL convention. A T-SQL integration
    passes dialect="tsql" explicitly; the source never reaches into a runner.
    """

    def __init__(self, gateway: Gateway, gctx: GatewayContext, model, *,
                 loop: asyncio.AbstractEventLoop | None = None, dialect: str = "postgres"):
        if dialect not in ("postgres", "tsql"):
            raise ValueError("unsupported distinct-values SQL dialect")
        self._gateway = gateway
        self._gctx = gctx
        self._info = policy.get_model(model)
        self._loop = loop
        self._dialect = dialect

    def _expression(self, member: str, dataset: str) -> str:
        """The stored value: the only one that a right may be checked on (VAL-9)."""
        if not self._info.is_field(member):
            raise ValueError("unknown distinct-values field")
        if self._info.dataset_of(member) != dataset:
            raise ValueError("distinct-values cross-dataset filter is unsupported")
        return self._info.expr(member)

    def _word_expression(self, member: str, dataset: str) -> str:
        """What the user sees and filters on: the business word where the column has value meanings."""
        return value_meaning.business_sql(self._expression(member, dataset), value_meaning.of(self._info, member),
                                          self._dialect)

    def _query(self, *, user: UserContext, view: str, dimension: str,
               filters: list[Filter], predicates: Predicates, limit: int) -> tuple[str, list]:
        if user.tenant_id != self._gctx.tenant_id or user.user_id != self._gctx.user_id:
            raise ValueError("distinct-values user context mismatch")
        if type(limit) is not int or limit < 1:
            raise ValueError("distinct-values limit must be a positive integer")
        info = self._info
        if view not in info.views:
            raise ValueError("unknown distinct-values view")
        if info.kinds.get(dimension) not in ("dimension", "time_dimension"):
            raise ValueError("unknown distinct-values dimension")
        if dimension not in info.view_members(view):
            raise ValueError("distinct-values dimension is not in the view")
        if any(info.personal.kind(m) != "allow" for m in (dimension, *(f.member for f in filters))):
            raise ValueError("distinct-values of personal data are not available")          # PRV-9, behind the route
        dataset = info.dataset_of(dimension)
        expression = self._word_expression(dimension, dataset)
        marker = "?" if self._dialect == "tsql" else "%s"
        clauses, params = [], []
        for f in filters:
            f = value_meaning.filter_in_words(value_meaning.of(info, f.member), f)
            sql, bound = _filter_sql(self._word_expression(f.member, dataset), f, marker, self._dialect)
            clauses.append(f"({sql})")
            params.extend(bound)
        if predicates is not None:
            grants = []
            for member, allowed in predicates:
                grant_expr = self._expression(member, dataset)
                if not allowed:
                    continue
                values = sorted(allowed)
                slots = ", ".join(marker for _ in values)
                grants.append(f"{grant_expr} IN ({slots})")
                params.extend(values)
            clauses.append("(" + " OR ".join(grants) + ")" if grants else "1 = 0")
        where = " AND ".join(clauses) if clauses else "1 = 1"
        if self._dialect == "tsql":
            table = info._m.ds_ext[dataset].ident.quoted("tsql")
            # A named column is required when the gateway wraps an already limited T-SQL query.
            sql = f"SELECT DISTINCT TOP ({limit}) {expression} AS value FROM {table} WHERE {where} ORDER BY 1"
        else:
            sql = f"SELECT DISTINCT {expression} FROM {info.table(dataset)} WHERE {where} ORDER BY 1 LIMIT {limit}"
        return sql, params

    async def afetch(self, *, user: UserContext, view: str, dimension: str,
                     filters: list[Filter], predicates: Predicates, limit: int) -> Sequence[str | None]:
        sql, params = self._query(user=user, view=view, dimension=dimension, filters=filters,
                                  predicates=predicates, limit=limit)
        result = await self._gateway.run(sql, params, self._gctx)
        # Keep SQL NULL distinct from the literal text "None" and do not drop a row.
        # The route accepts objects; non-NULL codes such as "0007" remain exact text.
        return [None if row[0] is None else str(row[0]) for row in result.rows]

    def fetch(self, *, user: UserContext, view: str, dimension: str,
              filters: list[Filter], predicates: Predicates, limit: int) -> Sequence[str | None]:
        kwargs = dict(user=user, view=view, dimension=dimension, filters=filters,
                      predicates=predicates, limit=limit)
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if self._loop is not None:
            if running is self._loop:
                raise RuntimeError("a bound distinct fetch cannot block its own event loop: await afetch")
            if not self._loop.is_running():
                raise RuntimeError("the distinct-values event loop is not running")
            coro = self.afetch(**kwargs)
            try:
                future = asyncio.run_coroutine_threadsafe(coro, self._loop)
            except RuntimeError:
                coro.close()
                raise
            try:
                return future.result(timeout=_WAIT_SECONDS)
            except concurrent.futures.TimeoutError:
                future.cancel()
                raise
        if running is None:
            return asyncio.run(self.afetch(**kwargs))
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, self.afetch(**kwargs)).result()


def distinct_for(gateway: Gateway, model, *, dialect: str = "postgres"
                 ) -> Callable[[LoadedContext, GatewayContext], GatewayDistinctSource]:
    """Build TurnDeps' per-turn source on the owning event loop (same pattern as live_for)."""
    def make(ctx: LoadedContext, gctx: GatewayContext) -> GatewayDistinctSource:
        if ctx.tenant_id != gctx.tenant_id or ctx.user.user_id != gctx.user_id:
            raise ValueError("distinct-values turn context mismatch")
        return GatewayDistinctSource(gateway, gctx, model, loop=asyncio.get_running_loop(), dialect=dialect)
    return make
