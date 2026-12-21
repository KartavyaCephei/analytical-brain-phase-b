from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
import yaml

from phase_b.s1.errors import LoaderRefusal

from phase_b.contracts.ir import IRv1, Filter
from phase_b.contracts.user import UserContext
from phase_b.flow import b7_validate as b7, routes, b4_tools, b4_extras
from phase_b.flow.b1_load import policy_hash
from phase_b.index import policy, cards
from phase_b.rca.tools import decompose_metric

D = "events_a.amount_dim"
R = "events_a.ratio_a"
B = "events_a.measure_b"
A = "events_a.amount_a"


@pytest.fixture
def ctx():
    doc = yaml.safe_load((Path(__file__).parent / "fixtures/alpha/model.yaml").read_text())
    data = doc["nonportable_extensions"][0]["data"]
    data["tenant"]["roles"].append(dict(name="role_blk4c", access_scope="all_rows",
                                         column_blocks=["events_a.measure_a"]))
    view = data["views"][0]
    view["ext"]["default_kpis"] = [R, B]
    fields = doc["datasets"][0]["fields"]
    fields.append(dict(fields[2], name="amount_dim", expression=dict(sql="amount_a")))
    view["dimensions"].append(D)
    metrics = doc["datasets"][0]["metrics"]
    for name, sql in [("avg_a", "AVG(amount_a)"), ("chain", "ratio_a * 2"),
                      ("rows_a", "COUNT(*)"), ("broken", "SUM(")]:
        m = dict(metrics[1], name=name, expression=dict(sql=sql))
        if name == "avg_a":     # AVG cannot be summed across groups: the loader's shape gate needs non_additive
            m["nonportable_extensions"] = [{"vendor_name": "CEPHEI", "data": {"unit": "unit_a",
                                                                              "additivity": "non_additive"}}]
        metrics.append(m)
        view["measures"].append("events_a." + name)
    user = UserContext(tenant_id="t", user_id="u", roles=["role_blk4c"])
    return NS(manifest=doc, user=user, tenant_id="t", model_version=1, allowed_views={"view_a"})


@pytest.fixture
def control(ctx):
    return NS(**{**vars(ctx), "user": ctx.user.model_copy(update={"roles": ["role_all"]})})


def test_blocks(ctx, control):
    assert R in policy.member_views(control.manifest, control.user)
    blocked = policy.resolve(ctx.manifest, ctx.user, "view_a", "events_a").blocked
    assert blocked == {D, A, R, "events_a.measure_a", "events_a.avg_a", "events_a.chain", "events_a.broken"}


def test_cards(ctx, control):
    assert R in ({r['member_id'] for r in cards.card_rows(policy.get_model(control.manifest))} & policy.allowed_members(control.manifest, control.user))
    info = policy.get_model(ctx.manifest)
    visible = {r["member_id"] for r in cards.card_rows(info)} & policy.allowed_members(info, ctx.user)
    assert {B, "events_a.rows_a"} <= visible
    assert R not in visible


def test_catalog(ctx, control):
    assert R in routes.catalog_overview(control).tables[0].columns
    assert R not in routes.catalog_overview(ctx).tables[0].columns


def test_b4(ctx, control):
    assert 'member' in b4_tools.make_tools(Mock(), control, None, None)[0].handler({'member_id': R})
    tool = b4_tools.make_tools(Mock(), ctx, None, None)[0]
    assert tool.handler({"member_id": R}) == {"error": "not_allowed"}


def test_defaults(ctx, control):
    assert R in b4_extras.default_kpi_pack(control)['kpis']
    assert b4_extras.default_kpi_pack(ctx)["kpis"] == [B]


def test_decompose(ctx, control):
    assert 'result' in decompose_metric(NS(ctx=control, baseline=NS(view='view_a')), {'measure': R})
    rc = NS(ctx=ctx, baseline=NS(view="view_a"))
    assert decompose_metric(rc, {"measure": R}) == {"error": "member_not_allowed"}


@pytest.mark.parametrize("kwargs", [dict(measures=[R]), dict(dimensions=[D]),
                                    dict(filters=[Filter(member=A, op="gt", values=[5])]),
                                    dict(order_by=[(D, "asc")])])
def test_b7(ctx, control, monkeypatch, kwargs):
    info = policy.get_model(ctx.manifest)
    ir = IRv1.model_construct(**dict({"view": "view_a", "measures": [B]}, **kwargs))
    deny = Mock()
    monkeypatch.setattr(b7, "_deny", deny)
    refs = [(ir.view, b7._plan_refs(info, ir, None), None)]
    b7._check_policy(None, control, None, None, info, refs, [], None)
    deny.assert_not_called()
    b7._check_policy(None, ctx, None, None, info, refs, [], None)
    assert deny.called and deny.call_args.args[4] == "member_not_allowed"


def test_hash(ctx):
    before = policy_hash("t", 1, ctx.manifest, ctx.user)
    ctx.manifest["datasets"][0]["metrics"][3]["expression"]["sql"] = "AVG(qty_a)"
    assert before != policy_hash("t", 1, ctx.manifest, ctx.user)


def test_qualified_column(ctx, control):
    data = ctx.manifest["nonportable_extensions"][0]["data"]
    data["tenant"]["roles"][-1]["column_blocks"] = [A]
    items = next(d for d in ctx.manifest["datasets"] if d["name"] == "event_items_a")
    items["metrics"][0]["expression"]["sql"] = "SUM(events_a.amount_a)"
    mid = "event_items_a.measure_c"
    assert mid in policy.member_views(control.manifest, control.user)
    assert mid in policy.resolve(ctx.manifest, ctx.user, "view_a", "event_items_a").blocked


@pytest.fixture
def report_loader(monkeypatch):
    from phase_b.s1 import loader

    # Isolate the report from warehouse probes.
    for name in ("members", "grain", "joins", "measures", "shared_dimensions"):
        monkeypatch.setattr(loader, "_check_" + name, Mock())
    return lambda doc: loader.load(doc, NS(dialect="postgres", close=Mock()))


def _drop(manifest, *names):
    """Loader tests only: drop test metrics the merged shape gate refuses for another reason (no aggregate)."""
    ds = manifest["datasets"][0]
    ds["metrics"] = [m for m in ds["metrics"] if m["name"] not in names]
    view = manifest["nonportable_extensions"][0]["data"]["views"][0]
    view["measures"] = [m for m in view["measures"] if m.split(".")[-1] not in names]


def test_invalid_member_is_refused_or_named(ctx, report_loader):
    """An unparseable member never loads silently: the shape gate refuses it, or the lineage warning names it."""
    _drop(ctx.manifest, "chain")
    try:
        report = report_loader(ctx.manifest)
    except LoaderRefusal as e:
        assert "events_a.broken" in str(e)
        return
    assert any("warning" in item.evidence and "events_a.broken" in item.evidence for item in report.items)


def test_loader_warning(ctx, report_loader):
    _drop(ctx.manifest, "chain", "broken")
    metrics = ctx.manifest["datasets"][0]["metrics"]
    metrics[0]["expression"]["sql"] = "SUM(amount_a) + SUM(qty_a)"
    metrics[0]["nonportable_extensions"][0]["data"]["additivity"] = "non_additive"   # shape gate: compound
    metrics[-1]["expression"]["sql"] = "SUM(amount_a)"
    report = report_loader(ctx.manifest)
    assert any("warning" in item.evidence and "measure_a" in item.evidence
               and "role_blk4c" in item.evidence for item in report.items)
