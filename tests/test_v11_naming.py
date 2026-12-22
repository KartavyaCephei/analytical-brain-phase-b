"""v1.1 Task 8 (NAM-1 to NAM-6, CUR-6): one function gives every shown name.

No database and no warehouse: the synthetic models alpha and beta, and stubs for the loader's warehouse."""
from __future__ import annotations

import copy
import re
from datetime import date
from types import SimpleNamespace

import pytest

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.contracts.run import QueryRun
from phase_b.contracts.user import UserContext
from phase_b.index import policy
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h

AMOUNT, ITEMS, REGION = "events_a.measure_a", "event_items_a.measure_c", "events_a.region_code"


def naming():
    from phase_b.flow import naming as n
    return n


def _doc(name: str = "alpha") -> dict:
    return h.clone(h.read_doc(FIXTURES / name / "model.yaml"))


def _item(doc: dict, mid: str) -> dict:
    ds, name = mid.split(".", 1)
    d = next(d for d in doc["datasets"] if d["name"] == ds)
    return next(x for x in [*d.get("fields", []), *d.get("metrics", [])] if x["name"] == name)


def _ctx(doc: dict, role: str = "role_all") -> SimpleNamespace:
    return SimpleNamespace(manifest=doc, user=UserContext(tenant_id="t", user_id="u", roles=[role]))


def _run(ir: IRv1, **derived) -> QueryRun:
    return QueryRun(run_id="r", sub_question_id="sq_1", purpose="headline_kpi", ir=ir, sql=None, params=None,
                    statements=1, rows_meta=None, shape="scalar", status="ok", **derived)


def _no_raw(text: str, doc: dict) -> None:
    """No member id, and no column, measure or table name that looks like code, in a shown text."""
    names = set()
    for d in doc["datasets"]:
        names |= {d["name"], *(x["name"] for x in [*d.get("fields", []), *d.get("metrics", [])])}
    for name in (n for n in names if "_" in n):
        assert not re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text), (name, text)


@pytest.mark.parametrize("model", ["alpha", "beta"])
def test_the_label_else_the_readable_raw_name(model):
    doc = _doc(model)
    info = policy.ModelInfo(doc)
    for mid in info.kinds:
        _no_raw(naming().display_name(info, mid), doc)
    mid = next(m for m, k in info.kinds.items() if k == "measure")
    plain = naming().display_name(info, mid)
    for label, want in (("Approved name", "Approved name"), (mid.split(".", 1)[1], plain)):
        labelled = _doc(model)
        _item(labelled, mid)["display_name"] = label
        assert naming().display_name(policy.ModelInfo(labelled), mid) == want


def test_two_sides_have_their_own_name_unit_side_and_period():
    """The same label in two business lines: both get the line. A guarded measure never gets the fixed unit."""
    doc = _doc()
    second = copy.deepcopy(h.views(doc)[0])
    second["name"] = "view_b"
    h.views(doc).append(second)
    for mid in (AMOUNT, ITEMS):
        _item(doc, mid)["display_name"] = "Volume"
    _item(doc, ITEMS)["nonportable_extensions"][0]["data"]["unit"] = "unit_b"
    jan, feb = (date(2026, 1, 1), date(2026, 2, 1)), (date(2026, 2, 1), date(2026, 3, 1))
    irs = [IRv1(view=v, measures=[m], time=TimeRange(kind="absolute", start=p[0], end=p[1]))
           for v, m, p in (("view_a", AMOUNT, jan), ("view_b", ITEMS, feb))]
    cols = naming().describe_columns(policy.ModelInfo(doc), _run(irs[0]), [f"a:{AMOUNT}", f"b:{ITEMS}"], irs)
    assert [c.name for c in cols] == ["Volume (View a)", "Volume (View b)"]
    assert [(c.unit, c.side, c.period) for c in cols] == [("unit_a", "view_a", jan), ("unit_b", "view_b", feb)]
    assert [c.member_id for c in cols] == [AMOUNT, ITEMS]


@pytest.mark.parametrize("row_unit", ["EUR", None])
def test_the_row_unit_on_the_run_wins_over_the_fixed_unit(row_unit):
    """CUR-6. turn._single replaces ShapedRun.unit after shape; None (several currencies) wins too."""
    from dataclasses import replace

    from phase_b.flow.steps import ShapedRun
    doc = _doc()
    run = _run(IRv1(view="view_a", measures=[AMOUNT]))
    cols = naming().describe_columns(policy.ModelInfo(doc), run, [AMOUNT, f"{AMOUNT}__baseline"], [run.ir])
    assert [c.unit for c in cols] == ["unit_a", "unit_a"]
    sr = ShapedRun(run=run, rows=[], subtitle="", measure_label="m", unit="unit_a", dimension_label=None,
                   columns=cols)
    assert [c.unit for c in replace(sr, unit=row_unit).columns] == [row_unit, row_unit]
    _item(doc, AMOUNT)["nonportable_extensions"][0]["data"]["currency_column"] = "region_code"
    # through B10: a guarded measure gets no fixed unit on the run either (a cross-view run has no row unit)
    from phase_b.flow.b10_shape import Shaper
    from phase_b.flow.b6_resolve import ResolvedIR, ResolvedRange
    resolved = ResolvedIR(ir=run.ir, tz="UTC", today=date(2026, 3, 1), time=ResolvedRange(None, None, "ir"),
                          compare=None, applied=[])
    shaped = Shaper(_ctx(doc), SimpleNamespace(rows=lambda r: [{AMOUNT: 1}])).shape(run, resolved)
    assert shaped.unit is None and [c.unit for c in shaped.columns] == [None]


def test_column_labels_of_a_card_never_show_a_column_id():
    from phase_b.flow.step_visuals import _Values
    from phase_b.flow.steps import ShapedRun
    doc = _doc()
    ir = IRv1(view="view_a", measures=[AMOUNT, "events_a.measure_b"], dimensions=[REGION, "segments_a.seg_name"])
    keys = [*ir.dimensions, "bucket", *ir.measures, f"{AMOUNT}__baseline", f"diff:{AMOUNT}", "share"]
    run = _run(ir)
    cols = naming().describe_columns(policy.ModelInfo(doc), run, keys, [ir])
    sr = ShapedRun(run=run, rows=[dict.fromkeys(keys, 1)], subtitle="", measure_label="m", unit=None,
                   dimension_label="d", columns=cols)
    data = _Values(_ctx(doc), {"r": sr}, 10)._table([sr], keys)
    assert set(data.column_labels) == set(data.columns) == set(keys)
    assert len(set(data.column_labels.values())) == len(keys)
    for label in data.column_labels.values():
        _no_raw(label, doc)


def test_catalog_text_and_follow_ups_have_names_only_and_never_a_hidden_member():
    from phase_b.flow import b12_narrate
    doc = _doc()
    next(r for r in h.tenant(doc)["roles"] if r["name"] == "role_all")["column_blocks"] = ["events_a.qty_a"]
    _item(doc, "events_a.measure_a")["display_name"] = "Shown total"
    _item(doc, "events_a.measure_b")["display_name"] = "Hidden total"
    ctx = _ctx(doc)
    assert "events_a.measure_b" not in policy.allowed_members(doc, ctx.user)
    text = b12_narrate._catalog_text(ctx) + " " + " ".join(b12_narrate._follow_ups(
        ["view:view_a", AMOUNT, "events_a.measure_b", "events_a.date_a", REGION], ctx))
    assert "Shown total" in text and "Hidden total" not in text and "Measure b" not in text
    _no_raw(text, doc)


def test_explain_and_clarify_options_use_names():
    from phase_b.flow import b5_clarify, routes
    doc = _doc()
    for name in ("seg_name", "tier"):
        _item(doc, f"segments_a.{name}")["nonportable_extensions"][0]["data"]["dimension"][
            "shared_dimension_id"] = "role_group"
        _item(doc, f"segments_a.{name}")["label"] = "Segment"
    ir = IRv1(view="view_a", measures=[AMOUNT], filters=[Filter(member="segments_a.tier", op="eq", values=["x"])])
    tie = b5_clarify.role_playing_tie(doc, ir, {"segments_a.tier": {"x"}, "segments_a.seg_name": {"x"}},
                                      _ctx(doc).user)
    labels = [o.label for o in tie.options]
    assert len(set(labels)) == 2
    text = routes.explain(_ctx(doc), [AMOUNT]).narrative
    for shown in [*labels, text]:
        _no_raw(shown, doc)


def test_the_catalog_overview_has_names():
    from phase_b.flow import routes
    doc = _doc()
    table = routes.catalog_overview(_ctx(doc)).tables[0]
    assert AMOUNT in table.columns                       # payload column ids stay
    for shown in [table.title, *table.data.column_labels.values()]:
        _no_raw(shown, doc)


def test_how_made_filters_use_names():
    from phase_b.flow import b14_answer
    doc = _doc()
    ir = IRv1(view="view_a", measures=[AMOUNT], filters=[Filter(member=REGION, op="eq", values=["code_1"])])
    assert b14_answer._filters_text(_ctx(doc), [ir]) == ["Region code eq ['code_1']"]


def test_publish_warnings_for_wording():
    doc = _doc()
    _item(doc, AMOUNT).update(display_name="Total amount_a", description="Read from events_a.")
    _item(doc, "events_a.measure_b").update(display_name="Quantity", description="How many units.")
    _item(doc, "sites_a.area").update(label="Area", description="The area of a site.")
    got = naming().wording_warnings(policy.ModelInfo(doc))
    assert {c for m, c in got if m == AMOUNT} == {"label_has_internal_name", "meaning_has_internal_name"}
    assert {c for m, c in got if m in ("events_a.measure_b", "sites_a.area")} == set()
    assert ("events_a.ratio_a", "measure_without_meaning") in got and (REGION, "member_without_label") in got


def test_the_loader_report_lists_the_warnings_and_does_not_refuse():
    from phase_b.s1.loader import load
    from tests.test_step1b_loader_tsql import FakeRunner
    items = load(_doc(), FakeRunner("postgres")).items
    warning = next(i for i in items if i.name == f"wording:measure_without_meaning:{AMOUNT}")
    assert warning.status == "ok" and warning.evidence.startswith("warning:")
