"""Personal data (item 18), spec 5: contract, static load checks, records beside the model and B7 refusals. No
warehouse, no LLM, no stored row (the loader gets a runner that raises at the first statement; the B7 audit write is
replaced). Synthetic fixtures only.

Conventions these tests assume (each is a question or a proposal in the step report):
- A B7 refusal of spec 5 is ("not_covered", <code of the spec>), with a text for the user (as the gates of 3.5).
- A static refusal is a LoaderRefusal with the code of the spec, raised before any warehouse statement."""
from __future__ import annotations

import hashlib
from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from phase_b.contracts import beside as rec
from phase_b.contracts.ir import Compare, Filter, Having, IRv1, Rank, TimeRange
from phase_b.contracts.plan import ClarifyOption, CrossFactCombine, DistinctValuesRequest
from phase_b.contracts.s1_ext import DimensionExt
from phase_b.engine import capabilities as cap
from phase_b.engine.cube import translate
from phase_b.flow import b7_validate as b7
from phase_b.flow.b12_narrate import _follow_ups
from phase_b.index import policy
from phase_b.rca.loop import _names as why_names
from phase_b.s1 import beside
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from tests.fixtures import helpers as h
from tests.fixtures import world4b_validate as w

# PRV-14: draft default of the smallest group (owner decision 2 of the plan is open). The only place in the tests.
DEFAULT_SMALLEST_GROUP = 5
N = DEFAULT_SMALLEST_GROUP
KINDS = ("mask", "allow_aggregate_only")
CUBE_SHA = {  # the Cube model; renewed for C4: a date is written "(...)::date"
    "alpha": "5caf52eb1426167f1dfa03691e4615701f99d52e752f549ada53384430acf93a",
    "beta": "949d2916773e65b0ba417e49cf900cd14dcf26c4c9a4dd2508a81d69dfd3f79c"}


# ================================================================ PRV-1, PRV-2: contract and capabilities
def test_mask_form_is_full_by_default_and_closed():
    """PRV-1."""
    assert DimensionExt(pii="mask").mask_form == "full"
    assert DimensionExt(pii="mask", mask_form="first_letter").mask_form == "first_letter"
    with pytest.raises(ValidationError):
        DimensionExt(pii="mask", mask_form="hashed")


@pytest.mark.parametrize("setting", [f"pii:{k}" for k in KINDS] + ["min_group_size"])
def test_the_settings_are_built(setting):
    """PRV-2 PRV-14."""
    assert cap.setting(setting) is None


# ================================================================ static load checks
class _Reached(Exception):
    """The load got past the static checks and asked the warehouse."""


class _NoWarehouse:
    dialect = "postgres"

    def run(self, *a, **k):
        raise _Reached()

    def type_categories(self, *a, **k):
        raise _Reached()

    def close(self):
        pass


def _doc(name="alpha") -> dict:
    return w.doc_of(name)


def _protect(doc: dict, member: str, kind: str, **over) -> None:
    h.dim_ext(doc, *member.split(".")).update(pii=kind, **over)


def _metric(doc: dict, sql: str, name="measure_p", ds="events_a", view="view_a") -> str:
    new = h.clone(h.metric(doc, "events_a", "measure_b"))
    new["name"] = name
    new["expression"] = {"sql": sql}
    ext = h.ext_data(new)
    ext.pop("unit", None)
    if "DISTINCT" in sql or sql.startswith(("MIN", "MAX")):
        ext["additivity"] = "non_additive"
    h.dataset(doc, ds).setdefault("metrics", []).append(new)
    next(v for v in h.views(doc) if v["name"] == view)["measures"].append(f"{ds}.{name}")
    return f"{ds}.{name}"


def _static(doc: dict, code: str | None) -> None:
    """`code` None: the static checks pass and the loader asks the warehouse."""
    if code is None:
        with pytest.raises(_Reached):
            load(doc, _NoWarehouse())
        return
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, _NoWarehouse())
    assert exc.value.code == code, f"{exc.value.code} {exc.value.detail}"


@pytest.mark.parametrize("kind", KINDS)
def test_a_protected_column_passes_the_static_checks(kind):
    """PRV-2."""
    doc = _doc()
    _protect(doc, "segments_a.seg_name", kind, person_key="seg_id")
    _static(doc, None)


@pytest.mark.parametrize("sql, code", [
    ("COUNT(region_code)", None),
    ("COUNT(DISTINCT region_code)", None),
    ("MIN(region_code)", "measure_shows_personal_data"),
    ("MAX(region_code)", "measure_shows_personal_data"),
    ("SUM(CASE WHEN region_code = 'code_1' THEN 1 ELSE 0 END)", "measure_shows_personal_data"),
    ("COUNT(CASE WHEN region_code = 'code_1' THEN 1 END)", "measure_shows_personal_data"),        # question Q5
], ids=["count", "count_distinct", "min", "max", "sum_case", "count_of_a_test_on_the_value"])
def test_a_number_reads_a_protected_column_only_as_the_thing_counted(sql, code):
    """PRV-3."""
    doc = _doc()
    _protect(doc, "events_a.region_code", "mask")
    h.tenant(doc)["row_grants"] = []                       # the alpha grant sits on region_code: question Q6
    _metric(doc, sql)
    _static(doc, code)


def _time_column(doc):
    h.ext_data(h.field(doc, "events_a", "date_a"))["dimension"] = {"pii": "mask"}


def _default_filter(doc):
    _protect(doc, "segments_a.seg_name", "allow_aggregate_only")
    h.views(doc)[0]["ext"]["default_filters"] = [
        {"filter": {"member": "segments_a.seg_name", "op": "neq", "values": ["x"]}, "overridable": False}]


def _benchmark(doc, **over):
    _protect(doc, "segments_a.seg_name", "mask")
    h.ext_data(h.metric(doc, "events_a", "measure_a"))["benchmarks"] = [
        {"name": "figure a", "source": "owner", **over}]


@pytest.mark.parametrize("mutate", [
    _time_column,
    _default_filter,
    lambda d: _benchmark(d, kind="target", measure="events_a.measure_b", per="month",
                         filters=[{"member": "segments_a.seg_name", "op": "eq", "values": ["x"]}]),
    lambda d: _benchmark(d, kind="target", measure="events_a.measure_b", per="month",
                         splits=["segments_a.seg_name"]),
    lambda d: _benchmark(d, kind="peer", by="segments_a.seg_name"),
], ids=["time_column", "default_filter", "benchmark_filter", "benchmark_split", "peer_group"])
def test_a_protected_column_has_no_place_that_filters_or_splits(mutate):
    """PRV-4."""
    doc = _doc()
    mutate(doc)
    _static(doc, "personal_data_not_allowed_here")


@pytest.mark.parametrize("record", [
    rec.ConfirmedNumber(measure="events_a.measure_a", start=date(2025, 1, 1), end=date(2025, 2, 1), value=1,
                        filters=[{"member": "segments_a.seg_name", "op": "eq", "values": ["x"]}], tolerance_pct=0,
                        data_cutoff=date(2025, 2, 1), source="s", confirmed_by="c"),
    rec.Event(name="e", kind="other", start=date(2025, 1, 1), end=date(2025, 1, 2),
              place={"member": "segments_a.seg_name", "value": "x"}, source="s", approved=True),
], ids=["confirmed_number_filter", "event_place"])
def test_a_record_beside_the_model_cannot_name_a_protected_column(record):
    """PRV-4."""
    doc = _doc()
    _protect(doc, "segments_a.seg_name", "mask")
    with pytest.raises(LoaderRefusal) as exc:
        beside.check(doc, [record])
    assert exc.value.code == "personal_data_not_allowed_here"


def test_a_second_field_on_a_protected_column_cannot_be_open():
    """PRV-11, question Q4: two fields that read one column, one of them protected."""
    doc = _doc()
    _protect(doc, "segments_a.seg_name", "mask")
    other = h.clone(h.field(doc, "segments_a", "tier"))
    other.update(name="seg_name_open", expression={"sql": "seg_name"})
    h.dataset(doc, "segments_a")["fields"].append(other)
    _static(doc, "personal_data_not_allowed_here")


@pytest.mark.parametrize("name", ["alpha", "beta"])
def test_a_model_without_protected_columns_compiles_to_the_same_cube_model(name):
    """PRV-2, spec 5.4 (passes today: it pins the bytes of today)."""
    digest = hashlib.sha256(translate.to_cube_model(_doc(name)).encode()).hexdigest()
    assert digest == CUBE_SHA[name]


# ================================================================ B7
@pytest.fixture(autouse=True)
def audit(monkeypatch):
    rows: list = []
    monkeypatch.setattr(b7.connect, "tenant_scope", lambda *a: nullcontext())
    monkeypatch.setattr(b7.security_audit, "write_event", lambda *a: rows.append(a))
    return rows


@pytest.fixture(params=["alpha", "beta"])
def name(request):
    return request.param


KEY = {"alpha": "seg_id", "beta": "entity_key"}


def _b7_doc(name: str, kind: str, key: bool = True) -> dict:
    x = w.W[name]
    doc = _doc(name)
    h.tenant(doc)["row_grants"] = []
    for role in h.tenant(doc)["roles"]:
        role.pop("deny_rules", None)
    _protect(doc, x.dim, kind, **({"person_key": KEY[name]} if key else {}))
    if h.ext_data(h.field(doc, x.fact, KEY[name])).get("dimension") is None:
        h.ext_data(h.field(doc, x.fact, KEY[name]))["dimension"] = {}
    _metric(doc, f"COUNT(DISTINCT {x.dim.split('.')[1]})", "protected_count", x.fact, x.view) if name == "alpha" \
        else _metric_b(doc, f"COUNT(DISTINCT {x.dim.split('.')[1]})")
    return doc


def _metric_b(doc: dict, sql: str) -> None:
    new = h.clone(h.metric(doc, "flows_b", "measure_e"))
    new["name"] = "protected_count"
    new["expression"] = {"sql": sql}
    ext = h.ext_data(new)
    ext.pop("unit", None)
    ext["additivity"] = "non_additive"
    h.dataset(doc, "flows_b")["metrics"].append(new)
    next(v for v in h.views(doc) if v["name"] == "view_b")["measures"].append("flows_b.protected_count")


def _count(name: str) -> str:
    return f"{w.W[name].fact}.protected_count"


def _ir(name: str, **kw) -> IRv1:
    return IRv1(**{"view": w.W[name].view, "measures": [w.W[name].measure], "time": TimeRange(kind="all_time"), **kw})


def _run(doc: dict, name: str, sq):
    return b7.validate(None, w.ctx_of(doc, w.W[name].all_rows_role), sq, turn_id="turn_personal")


def _card(name: str, **kw):
    return w.card(plans=[_ir(name, **kw)])


def _refused(result, code: str) -> None:
    assert (result.status, result.code) == ("not_covered", code), result
    assert result.detail or result.notice, "a text for the user"


@pytest.mark.parametrize("plan", [
    lambda n: {"dimensions": [w.W[n].dim]},
    lambda n: {"dimensions": [w.W[n].dim], "rank": Rank(by=w.W[n].measure, n=10)},
], ids=["split", "top_10_by_a_number"])
def test_a_masked_split_with_a_key_runs(name, plan):
    """PRV-6 PRV-10."""
    assert _run(_b7_doc(name, "mask"), name, _card(name, **plan(name))).status == "ok"


def test_a_masked_split_without_a_key_is_refused(name):
    """PRV-6."""
    r = _run(_b7_doc(name, "mask", key=False), name, _card(name, dimensions=[w.W[name].dim]))
    _refused(r, "masked_list_needs_key")


@pytest.mark.parametrize("plan", [
    lambda n: {"dimensions": [w.W[n].dim]},
    lambda n: {"measures": [_count(n)], "dimensions": [w.W[n].dim]},
    lambda n: {"dimensions": [w.W[n].dim], "rank": Rank(by=w.W[n].measure, n=10)},
    lambda n: {"dimensions": [w.W[n].other_dim], "rank": Rank(by=w.W[n].measure, n=1, partition_by=[w.W[n].dim])},
], ids=["split", "split_of_its_own_count", "rank", "rank_inside_groups"])
def test_a_count_only_column_is_no_split(name, plan):
    """PRV-8."""
    r = _run(_b7_doc(name, "allow_aggregate_only"), name, _card(name, **plan(name)))
    _refused(r, "personal_data_count_only")


@pytest.mark.parametrize("kind", KINDS)
def test_the_count_of_a_protected_column_runs(name, kind):
    """PRV-8 PRV-13."""
    assert _run(_b7_doc(name, kind), name, _card(name, measures=[_count(name)])).status == "ok"


def _flt(name: str, op: str, value: str) -> Filter:
    values = [] if op.startswith("is_") else [value]
    return Filter(member=w.W[name].dim, op=op, values=values)


def _clarify(name: str, value: str):
    patch = _ir(name, filters=[_flt(name, "eq", value)]).model_dump(mode="json", exclude_none=True)
    return w.card(route="clarify", clarify_question="which?",
                  clarify_options=[ClarifyOption(label="one", ir_patch=patch)])


def _dv(name: str, dimension: str, filters=()):
    return w.card(route="distinct_values", distinct_values=DistinctValuesRequest(
        view=w.W[name].view, dimension=dimension, filters=list(filters)))


USES = {
    **{op: (lambda n, v, op=op: _card(n, filters=[_flt(n, op, v)]))
       for op in ("eq", "neq", "in", "not_in", "contains", "gte", "is_null", "is_not_null")},
    "left_side": lambda n, v: _card(n, compare=Compare(kind="segments", filter_left=[_flt(n, "eq", v)],
                                                       filter_right=[_flt(n, "neq", v)])),
    "sort": lambda n, v: _card(n, order_by=[(w.W[n].dim, "asc")]),
    "list_of_values": lambda n, v: _dv(n, w.W[n].dim),
    "filter_of_a_list": lambda n, v: _dv(n, w.W[n].other_dim, [_flt(n, "eq", v)]),
    "clarify_option": _clarify,
}


@pytest.mark.parametrize("use", USES, ids=list(USES))
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name", ["alpha"])
def test_a_protected_column_is_never_filtered_sorted_or_listed(name, kind, use):
    """PRV-9: refused; the answer for a person who exists and one who does not is the same."""
    doc = _b7_doc(name, kind)
    first, second = (_run(doc, name, USES[use](name, v)) for v in ("code_1", "nobody of that name"))
    _refused(first, "personal_data_no_filter")
    assert first == second
    assert "nobody" not in str(second) and "code_1" not in str(first)


def test_a_masked_split_sorted_by_the_name_is_refused(name):
    """PRV-9: the order of the masked rows would follow the real names."""
    x = w.W[name]
    r = _run(_b7_doc(name, "mask"), name, _card(name, dimensions=[x.dim], order_by=[(x.dim, "asc")]))
    _refused(r, "personal_data_no_filter")


@pytest.mark.parametrize("kind", KINDS)
def test_a_count_only_column_is_not_offered_as_a_follow_up(name, kind):
    """PRV-8: a split that is always refused is not offered (a mask without a key is refused as well)."""
    doc = _b7_doc(name, kind, key=False)
    offered = _follow_ups([w.W[name].dim, w.W[name].other_dim], w.ctx_of(doc, w.W[name].all_rows_role))
    assert len(offered) == 1, offered


@pytest.mark.parametrize("sq", [
    lambda n: _card(n, dimensions=[w.W[n].dim],
                    compare=Compare(kind="previous_period", ops=["diff"]),
                    time=TimeRange(kind="relative", unit="month", n=1, anchor="completed")),
    lambda n: _card(n, dimensions=[w.W[n].dim], compare=Compare(
        kind="segments", filter_left=[Filter(member=w.W[n].other_dim, op="eq", values=["a"])],
        filter_right=[Filter(member=w.W[n].other_dim, op="eq", values=["b"])], ops=["diff"])),
    lambda n: w.card(plans=[_ir(n, dimensions=[w.W[n].dim]), _ir(n, dimensions=[w.W[n].dim])],
                     combine=CrossFactCombine(side_indices=[0, 1], shared_dimensions=[w.W[n].dim], ops=["diff"])),
], ids=["periods", "segments", "two_query_plans"])
def test_a_masked_split_inside_a_comparison_is_refused(name, sq):
    """PRV-10."""
    _refused(_run(_b7_doc(name, "mask"), name, sq(name)), "masked_comparison_not_supported")


def test_the_policy_answer_comes_before_the_personal_data_answer(name, audit):
    """PRV-9, GEN-6: a role that may not see the column learns nothing about its protection."""
    doc = _b7_doc(name, "mask")
    w.v_role_blk(doc, name)
    r = b7.validate(None, w.ctx_of(doc, w.ROLE_BLK), _card(name, filters=[_flt(name, "eq", "x")]),
                    turn_id="turn_personal")
    assert r.status == "policy_denied" and len(audit) == 1


# ================================================================ PRV-14, PRV-17
@pytest.mark.parametrize("size", [1, 7], ids=["not_set", "set"])
def test_a_smallest_group_no_longer_refuses_the_question(name, size):
    """PRV-14."""
    doc = _b7_doc(name, "mask")
    h.tenant(doc)["min_group_size"] = size
    assert _run(doc, name, _card(name, measures=[_count(name)])).status == "ok"


# the filter is refused when its truth is not the same for every hidden count 1..N-1 (question Q7)
@pytest.mark.parametrize("op, values, refused", [
    ("eq", [1], True), ("eq", [N - 1], True), ("neq", [2], True), ("gte", [2], True), ("gt", [1], True),
    ("lt", [N - 1], True), ("lte", [N - 2], True), ("between", [1, 3], True),
    ("eq", [0], False), ("gt", [0], False), ("gte", [1], False), ("gte", [N], False), ("gt", [N - 1], False),
    ("lt", [N], False), ("eq", [N + 2], False), ("between", [N, 100], False),
])
def test_a_filter_that_separates_small_groups_is_refused(name, op, values, refused):
    """PRV-17."""
    x = w.W[name]
    sq = _card(name, measures=[_count(name)], dimensions=[x.other_dim],
               having=[Having(measure=_count(name), op=op, values=values)])
    r = _run(_b7_doc(name, "mask"), name, sq)
    if refused:
        _refused(r, "small_group_filter")
    else:
        assert r.status == "ok", r


# ================================================================ PRV-12
def test_why_is_never_offered_a_protected_column(name):
    """PRV-12 (passes today)."""
    doc = _b7_doc(name, "mask")
    rc = SimpleNamespace(ctx=w.ctx_of(doc, w.W[name].all_rows_role), baseline=_ir(name))
    offered = why_names(rc)
    assert w.W[name].other_dim in offered and w.W[name].dim not in offered


# ================================================================ PRV-20 to PRV-23: which count is a count of people
def _is_protected_count(doc: dict, measure: str, view: str) -> bool:
    """Seen from outside: a filter "exactly 1" on a count of people is refused, on another number it runs."""
    sq = w.card(plans=[IRv1(view=view, measures=[measure], dimensions=[w.W["alpha"].other_dim],
                            time=TimeRange(kind="all_time"), having=[Having(measure=measure, op="eq", values=[1])])])
    r = _run(doc, "alpha", sq)
    assert (r.status, r.code) in (("ok", None), ("not_covered", "small_group_filter")), r
    return r.code == "small_group_filter"


@pytest.mark.parametrize("sql, protected", [
    ("COUNT(DISTINCT CASE WHEN site_id = 1 THEN seg_id END)", True),
    ("COUNT(DISTINCT CASE WHEN site_id = 1 THEN region_code END)", True),
    ("COUNT(DISTINCT CASE WHEN site_id = 1 THEN event_id END)", False),
    ("COUNT(*)", False),
], ids=["people_with_an_open_condition", "a_protected_column", "an_open_column", "rows_of_many_visits"])
def test_a_distinct_count_with_a_condition_counts_what_its_then_value_names(sql, protected):
    """PRV-23."""
    doc = _b7_doc("alpha", "mask")
    measure = _metric(doc, sql)
    _static(doc, None)
    assert _is_protected_count(doc, measure, "view_a") is protected


@pytest.mark.parametrize("sql", [
    "COUNT(DISTINCT CASE WHEN region_code = 'code_1' THEN event_id END)",
    "COUNT(DISTINCT CASE WHEN region_code IS NOT NULL THEN region_code END)",
    "COUNT(DISTINCT CASE WHEN event_id > 5 THEN region_code ELSE region_code END)",
    "COUNT(DISTINCT CONCAT(region_code, 'x'))",
], ids=["condition", "condition_and_then", "else", "inside_a_function"])
def test_a_condition_never_reads_a_protected_column(sql):
    """PRV-23."""
    doc = _doc()
    _protect(doc, "events_a.region_code", "mask")
    h.tenant(doc)["row_grants"] = []
    _metric(doc, sql)
    _static(doc, "measure_shows_personal_data")


@pytest.mark.parametrize("sql, ds", [
    ("COUNT(*)", "segments_a"), ("COUNT(seg_id)", "segments_a"),
    ("COUNT(DISTINCT seg_id)", "events_a"),
], ids=["rows_of_a_table_of_people", "the_row_key", "the_joined_key"])
def test_a_table_with_one_row_for_each_person_counts_people(sql, ds):
    """PRV-20."""
    doc = _b7_doc("alpha", "mask")
    assert _is_protected_count(doc, _metric(doc, sql, ds=ds), "view_a")


def test_a_daily_list_of_people_counts_people():
    """PRV-20 with a stock measure: one row for each person and day, the rows of the last day are counted."""
    doc = _b7_doc("alpha", "mask")
    h.ext_data(h.dataset(doc, "events_a"))["grain_keys"] = ["seg_id", "date_a"]
    measure = _metric(doc, "COUNT(*)")
    h.ext_data(h.metric(doc, "events_a", "measure_p")).update(additivity="semi_additive", semi_additive_rule="last")
    info = policy.get_model(doc)
    assert info.personal.counts(measure) is not None and info.personal.smallest_group == N


def test_a_person_key_that_is_a_split_can_only_be_counted():
    """PRV-21."""
    doc = _b7_doc("alpha", "mask")
    view = next(v for v in h.views(doc) if v["name"] == "view_a")
    view["dimensions"] = [*view["dimensions"], "events_a.seg_id"]
    _refused(_run(doc, "alpha", _card("alpha", dimensions=["events_a.seg_id"])), "personal_data_count_only")
    _refused(_run(doc, "alpha", _card("alpha", filters=[Filter(member="events_a.seg_id", op="eq", values=[1])])),
             "personal_data_no_filter")


def _grant(doc, column):
    f = h.ext_data(h.field(doc, "segments_a", column)).setdefault("field", {})
    f["row_filterable"] = True
    h.tenant(doc)["row_grants"] = [{"role": h.tenant(doc)["roles"][0]["name"], "dataset":
                                    {"parts": ["wh_a", "segments_a"]}, "column": column, "op": "eq",
                                    "value_source": "literal", "values": ["1"]}]


@pytest.mark.parametrize("column, code", [("seg_name", "personal_data_not_allowed_here"), ("seg_id", None)],
                         ids=["the_name", "the_person_key"])
def test_a_row_right_sits_on_the_person_key_only(column, code):
    """PRV-22."""
    doc = _doc()
    _protect(doc, "segments_a.seg_name", "mask", person_key="seg_id")
    _grant(doc, column)
    _static(doc, code)


@pytest.mark.parametrize("setting", ["currency_column", "unit_column"])
def test_a_unit_column_is_never_protected(setting):
    """PRV-22: the unit of a number is shown."""
    doc = _doc()
    h.tenant(doc)["row_grants"] = []
    _protect(doc, "events_a.region_code", "mask")
    h.ext_data(h.metric(doc, "events_a", "measure_a"))[setting] = "region_code"
    _static(doc, "personal_data_not_allowed_here")


# ================================================================ PRV-24, PRV-27
@pytest.mark.parametrize("plan", [
    lambda n: {"rank": Rank(by=_count(n), n=3)}, lambda n: {"order_by": [(_count(n), "asc")]},
], ids=["rank", "sort"])
def test_ranking_and_sorting_by_a_protected_count_run(name, plan):
    """PRV-24."""
    sq = _card(name, measures=[_count(name)], dimensions=[w.W[name].other_dim], **plan(name))
    assert _run(_b7_doc(name, "mask"), name, sq).status == "ok"


def test_every_personal_refusal_has_a_text_without_its_code():
    """PRV-27."""
    for code in cap.PERSONAL_CODES:
        assert code not in cap.SENTENCES[code] and cap.SENTENCES[code].endswith(".")
