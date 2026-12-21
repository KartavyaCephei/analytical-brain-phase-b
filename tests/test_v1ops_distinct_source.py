"""C5: distinct-values SQL and sync/async gateway bridge, on synthetic models only.

No database or runner is constructed. The gateway records one async call and returns
fixed rows. Imports of the new source are lazy so missing code fails each test.
"""
from __future__ import annotations

import asyncio
import dataclasses
import importlib
from datetime import date
from types import SimpleNamespace

import pytest
import sqlglot
from sqlglot import exp

from phase_b.contracts.ir import Filter
from phase_b.gateway.gateway import GatewayContext, GatewayResult
from phase_b.gateway.guard import GatewayRefusal
from phase_b.index import policy
from tests.fixtures import world4b_validate as w


def source_module():
    return importlib.import_module("phase_b.index.distinct")


class RecordingGateway:
    def __init__(self, rows=(), error=None):
        self.rows = list(rows)
        self.error = error
        self.calls = []
        self.loops = []

    async def run(self, sql, params, ctx):
        self.calls.append((sql, params, ctx))
        self.loops.append(asyncio.get_running_loop())
        if self.error is not None:
            raise self.error
        return GatewayResult(rows=self.rows, columns=["value"], from_cache=False,
                             executed_sql=sql)


@pytest.fixture(params=["alpha", "beta"])
def world(request):
    name = request.param
    model = w.doc_of(name)
    meta = w.W[name]
    ctx = w.ctx_of(model, meta.all_rows_role)
    info = policy.get_model(model)
    gctx = GatewayContext(tenant_id=ctx.tenant_id, user_id=ctx.user.user_id,
                          turn_id="turn_distinct_a", model_version=ctx.model_version,
                          policy_hash="policy_distinct_a", data_freshness="snapshot_a",
                          warehouse_policy=info.tenant.warehouse_policy)
    return SimpleNamespace(name=name, model=model, meta=meta, ctx=ctx, info=info, gctx=gctx)


def fetch(world, gateway, **overrides):
    source = source_module().GatewayDistinctSource(gateway, world.gctx, world.model)
    kwargs = dict(user=world.ctx.user, view=world.meta.view, dimension=world.meta.dim,
                  filters=[], predicates=None, limit=7)
    kwargs.update(overrides)
    return list(source.fetch(**kwargs))


def query(gateway):
    assert len(gateway.calls) == 1
    sql, params, ctx = gateway.calls[0]
    trees = sqlglot.parse(sql, read="postgres")
    assert len(trees) == 1 and isinstance(trees[0], exp.Select)
    return trees[0], sql, list(params), ctx


def unparen(node):
    while isinstance(node, exp.Paren):
        node = node.this
    return node


def column_names(node):
    return {c.name for c in node.find_all(exp.Column)}


def test_one_distinct_ordered_limited_statement_and_text_values(world):
    gateway = RecordingGateway([("0007",), (42,), (date(2025, 2, 3),)])
    assert fetch(world, gateway) == ["0007", "42", "2025-02-03"]
    tree, sql, params, ctx = query(gateway)
    assert tree.args.get("distinct") is not None
    assert len(tree.expressions) == 1
    expected_expr = sqlglot.parse_one(world.info.expr(world.meta.dim), read="postgres")
    assert unparen(tree.expressions[0]).sql() == unparen(expected_expr).sql()
    expected_table = sqlglot.parse_one("SELECT 1 FROM " + world.info.table(world.meta.fact),
                                      read="postgres").find(exp.Table)
    assert [t.sql() for t in tree.find_all(exp.Table)] == [expected_table.sql()]
    order = tree.args["order"].expressions
    assert len(order) == 1 and order[0].this.sql() == "1"
    assert ctx is world.gctx


def test_filter_and_policy_values_are_bound_never_interpolated(world):
    needle = "value_' OR 1=1 --"
    grant = "grant_' ; SELECT 2 --"
    gateway = RecordingGateway()
    fetch(world, gateway, filters=[Filter(member=world.meta.dim, op="eq", values=[needle])],
          predicates=[(world.meta.dim, frozenset({grant}))])
    tree, sql, params, _ = query(gateway)
    assert needle not in sql and grant not in sql
    assert needle in params and grant in params
    assert tree.args.get("where") is not None
    assert not list(tree.find_all(exp.Union))


def test_policy_grants_are_ored_inside_the_filter_conjunction(world):
    gateway = RecordingGateway()
    keys = [world.meta.dim, world.meta.num_plain]
    fetch(world, gateway,
          filters=[Filter(member=world.meta.num_filterable, op="gt", values=[47])],
          predicates=[(keys[0], frozenset({"grant_a", "grant_b"})),
                      (keys[1], frozenset({"73"}))])
    tree, sql, params, _ = query(gateway)
    where = unparen(tree.args["where"].this)
    assert isinstance(where, exp.And), "filter must constrain the complete OR of grants"
    alternatives = list(where.find_all(exp.Or))
    expected = {k.split(".", 1)[1] for k in keys}
    assert any(expected <= column_names(node) for node in alternatives)
    assert {"grant_a", "grant_b", "73"} <= set(params)
    assert 47 in params and list(where.find_all(exp.GT))


@pytest.mark.parametrize("form", ["empty_list", "empty_values"])
def test_empty_policy_fails_closed_in_the_one_statement(world, form):
    gateway = RecordingGateway([])
    predicates = [] if form == "empty_list" else [(world.meta.dim, frozenset())]
    assert fetch(world, gateway, predicates=predicates) == []
    tree, _, _, _ = query(gateway)
    where = unparen(tree.args["where"].this)
    # The source is one statement per fetch, even if called directly with no grant.
    # routes normally short-circuits the empty-list case before calling the source.
    text = where.sql().upper().replace(" ", "")
    assert "FALSE" in text or "1=0" in text or "0=1" in text


def test_empty_grant_branch_does_not_override_a_nonempty_or_grant(world):
    gateway = RecordingGateway([("allowed_a",)])
    assert fetch(world, gateway, predicates=[(world.meta.dim, frozenset()),
                 (world.meta.dim, frozenset({"allowed_a"}))]) == ["allowed_a"]
    tree, sql, params, _ = query(gateway)
    assert "allowed_a" in params and "allowed_a" not in sql
    assert tree.args.get("where") is not None
    assert not isinstance(unparen(tree.args["where"].this), exp.Boolean)


def test_none_policy_adds_no_value_restriction(world):
    gateway = RecordingGateway([("value_a",)])
    assert fetch(world, gateway, predicates=None) == ["value_a"]
    tree, _, params, _ = query(gateway)
    where = tree.args.get("where")
    if where is not None:
        assert unparen(where.this).sql().upper() in ("TRUE", "1 = 1")
    assert not any(isinstance(v, str) for v in params)


@pytest.mark.parametrize("limit", [1, 17])
def test_requested_limit_is_in_sql_not_only_python_slicing(world, limit):
    gateway = RecordingGateway()
    fetch(world, gateway, limit=limit)
    tree, _, params, _ = query(gateway)
    clause = tree.args.get("limit")
    assert clause is not None
    bound = clause.expression
    if isinstance(bound, exp.Literal):
        assert int(bound.this) == limit
    else:
        assert isinstance(bound, exp.Placeholder) and limit in params


@pytest.mark.parametrize("op,values,node_type", [
    ("eq", [31], exp.EQ), ("neq", [31], exp.NEQ),
    ("in", [31, 53], exp.In), ("not_in", [31, 53], exp.In),
    ("gt", [31], exp.GT), ("gte", [31], exp.GTE),
    ("lt", [31], exp.LT), ("lte", [31], exp.LTE),
    ("between", [31, 53], exp.Between),
    ("is_null", [], exp.Is), ("is_not_null", [], exp.Is),
])
def test_ir_filter_operators_are_represented_and_values_bound(world, op, values, node_type):
    gateway = RecordingGateway()
    member = world.meta.num_filterable
    fetch(world, gateway, filters=[Filter(member=member, op=op, values=values)])
    tree, sql, params, _ = query(gateway)
    where = tree.args["where"].this
    assert list(where.find_all(node_type)), f"missing predicate for {op}"
    assert member.split(".", 1)[1] in column_names(where)
    for value in values:
        assert value in params and str(value) not in sql
    if op == "not_in":
        assert list(where.find_all(exp.Not))
    if op == "is_not_null":     # sqlglot writes IS NOT NULL as one Is node with negate=True
        assert any(n.args.get("negate") for n in where.find_all(exp.Is)) or list(where.find_all(exp.Not))


def test_contains_is_a_bound_substring_predicate(world):
    gateway = RecordingGateway()
    value = "substring_'a"
    fetch(world, gateway, filters=[Filter(member=world.meta.dim, op="contains", values=[value])])
    tree, sql, params, _ = query(gateway)
    where = tree.args["where"].this
    assert world.meta.dim.split(".", 1)[1] in column_names(where)
    assert value not in sql
    # LIKE wildcards in the value are escaped ('_' -> '!_'), so compare after removing the escapes
    unescaped = [p.replace("!!", "\0").replace("!", "").replace("\0", "!") for p in params if isinstance(p, str)]
    assert any(value in p for p in unescaped)
    assert any("!_'a" in p for p in params if isinstance(p, str))      # the '_' reaches LIKE escaped
    assert any(token in where.sql().upper() for token in ("LIKE", "POSITION", "STRPOS", "CHARINDEX"))


@pytest.mark.parametrize("op", ["neq", "not_in"])
@pytest.mark.parametrize("null_policy", [None, "include", "exclude"])
def test_negative_filters_keep_nulls_unless_explicitly_excluded(world, op, null_policy):
    gateway = RecordingGateway()
    fetch(world, gateway, filters=[Filter(member=world.meta.dim, op=op,
                                         values=["value_a"], null_policy=null_policy)])
    tree, _, _, _ = query(gateway)
    where = tree.args["where"].this
    nulls = [n for n in where.find_all(exp.Is) if isinstance(n.expression, exp.Null)]
    if null_policy != "exclude":
        assert nulls and list(where.find_all(exp.Or))
    else:
        # A plain SQL <> / NOT IN already excludes NULL; explicit IS NOT NULL is also valid.
        for node in nulls:
            assert isinstance(node.parent, exp.Not)


def test_multiple_filters_are_anded_and_date_values_bound(world):
    gateway = RecordingGateway()
    dates = [date(2025, 2, 1), date(2025, 3, 1)]
    fetch(world, gateway, filters=[
        Filter(member=world.meta.dim, op="eq", values=["value_a"]),
        Filter(member=f"{world.meta.fact}.{world.meta.time_field}", op="between", values=dates)])
    tree, sql, params, _ = query(gateway)
    assert isinstance(unparen(tree.args["where"].this), exp.And)
    assert "value_a" in params and "value_a" not in sql
    for value in dates:
        assert value in params or value.isoformat() in params
        assert value.isoformat() not in sql


def test_unknown_filter_operator_is_refused_before_gateway(world):
    gateway = RecordingGateway()
    invalid = Filter(member=world.meta.dim, op="eq", values=["value_a"]).model_copy(
        update={"op": "unsupported_operator"})
    with pytest.raises(ValueError, match="(?i)(unsupported|unknown).*op|op.*(unsupported|unknown)"):
        fetch(world, gateway, filters=[invalid])
    assert gateway.calls == []


@pytest.mark.parametrize("slot", ["dimension", "filter", "predicate"])
def test_unknown_identifiers_are_refused_before_sql_reaches_gateway(world, slot):
    gateway = RecordingGateway()
    unknown = f"{world.meta.fact}.unknown_field; SELECT 2"
    kwargs = {"dimension": unknown} if slot == "dimension" else (
        {"filters": [Filter(member=unknown, op="eq", values=["value_a"])]}
        if slot == "filter" else {"predicates": [(unknown, frozenset({"value_a"}))]})
    with pytest.raises((ValueError, KeyError)):
        fetch(world, gateway, **kwargs)
    assert gateway.calls == []


def test_gateway_refusal_propagates_without_retry_or_runner_bypass(world):
    error = GatewayRefusal("statement_cap_exceeded")
    gateway = RecordingGateway(error=error)
    with pytest.raises(GatewayRefusal) as caught:
        fetch(world, gateway)
    assert caught.value is error and len(gateway.calls) == 1


def test_factory_binds_each_turn_context_and_runs_gateway_on_owning_loop(world):
    async def scenario():
        gateway = RecordingGateway([("value_a",)])
        factory = source_module().distinct_for(gateway, world.model)
        loop = asyncio.get_running_loop()
        contexts = [world.gctx, dataclasses.replace(world.gctx, turn_id="turn_distinct_b",
                                                    policy_hash="policy_distinct_b")]
        sources = [factory(world.ctx, ctx) for ctx in contexts]
        assert sources[0] is not sources[1]
        for source in sources:
            values = await asyncio.to_thread(source.fetch, user=world.ctx.user,
                view=world.meta.view, dimension=world.meta.dim, filters=[], predicates=None, limit=7)
            assert list(values) == ["value_a"]
        assert len(gateway.calls) == 2
        assert gateway.loops == [loop, loop]
        for call, expected in zip(gateway.calls, contexts):
            assert call[2] is expected
            assert call[2].turn_id == expected.turn_id
            assert call[2].policy_hash == expected.policy_hash

    asyncio.run(scenario())

@pytest.mark.parametrize("op", ["eq", "neq", "in", "not_in"])
def test_multivalue_filters_keep_every_bound_value(world, op):
    gateway = RecordingGateway()
    values = ["value_a", "value_b"]
    fetch(world, gateway, filters=[Filter(member=world.meta.dim, op=op, values=values)])
    tree, sql, params, _ = query(gateway)
    assert all(value in params and value not in sql for value in values)
    assert world.meta.dim.split(".", 1)[1] in column_names(tree.args["where"])
    # Equality lists need membership or an OR; inequality lists need NOT IN or AND.
    where = tree.args["where"].this
    assert list(where.find_all(exp.In)) or list(where.find_all(exp.Or if op in ("eq", "in") else exp.And))
