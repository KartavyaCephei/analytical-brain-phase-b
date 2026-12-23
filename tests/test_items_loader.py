"""Onboarding items, block A step 1: load checks (CHK-1..21), publication guard (PUB-1, PUB-2) and unchanged
behaviour (GEN-1) on the two synthetic warehouses. Synthetic names only."""
from __future__ import annotations

import hashlib
import importlib
import re
import uuid

import psycopg
import pytest

from phase_b.db import connect
from phase_b.engine.cube import translate
from phase_b.index import policy
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from phase_b.s1.publish import publish
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures import helpers as h

A_M, A_M2, A_DIM, A_TIER, A_SEG = ("events_a.measure_a", "events_a.measure_b", "events_a.region_code",
                                   "segments_a.tier", "segments_a.seg_name")


# ---------- helpers ----------
def _load(dsn: str, doc: dict):
    return load(doc, ReadOnlyRunner(dsn, budget=500))


def _refused(dsn: str, doc: dict, code: str, *hidden: str) -> LoaderRefusal:
    with pytest.raises(LoaderRefusal) as exc:
        _load(dsn, doc)
    assert exc.value.code == code, str(exc.value.detail)
    for value in hidden:                                  # a refusal never holds a data value
        assert value not in str(exc.value.detail)
    return exc.value


def _scalar(dsn: str, sql: str):
    with psycopg.connect(dsn) as conn:
        return conn.execute(sql).fetchone()[0]


def _doc(name: str) -> dict:
    return h.clone(h.read_doc(h.FIXTURES_DIR / name / "model.yaml"))


def _items(report, prefix: str) -> list:
    return [i for i in report.items if i.name.startswith(prefix)]


def _m(doc: dict, member: str) -> dict:
    return h.ext_data(h.metric(doc, *member.split(".")))


def _d(doc: dict, member: str) -> dict:
    return h.dim_ext(doc, *member.split("."))


def _model(doc: dict, key: str, *entries: dict) -> None:
    h.ext_data(doc)[key] = list(entries)


def _term(term="word_a", linked=(A_M,), **over) -> dict:
    return {"term": term, "meaning": "a meaning", "linked": list(linked), **over}


def _levels(*members: str, name="list_a") -> dict:
    return {"name": name, "members": list(members)}


def _rule(name="active segments", **over) -> dict:
    return {"name": name, "description": "d", "kind": "classification", "entity": A_SEG,
            "measure": A_M, "op": "gte", "value": 1, "per": "month", **over}


def _target(name="figure a", **over) -> dict:
    return {"name": name, "kind": "target", "source": "owner", "measure": A_M2, "per": "month", **over}


def _bm(doc: dict, *entries, member=A_M) -> None:
    _m(doc, member)["benchmarks"] = list(entries)


def _second_date(doc: dict, *views: str) -> str:
    """A second time field on the alpha fact table, listed in `views`."""
    ds = h.dataset(doc, "events_a")
    new = h.clone(h.field(doc, "events_a", "date_a"))
    new["name"] = "date_alt"
    ds["fields"].append(new)
    for v in h.views(doc):
        if v["name"] in views:
            v["time_dimensions"].append("events_a.date_alt")
    return "events_a.date_alt"


# ================================================================ CHK-1: members and their kind
@pytest.mark.parametrize("mutate", [
    lambda d: _model(d, "glossary", _term(linked=["events_a.no_such"])),
    lambda d: _model(d, "levels", _levels(A_TIER, "segments_a.no_such")),
    lambda d: _model(d, "levels", _levels(A_TIER, A_M)),
    lambda d: _model(d, "calculated_rules", _rule(entity=A_M)),
    lambda d: _model(d, "calculated_rules", _rule(measure=A_DIM)),
    lambda d: _bm(d, _target(measure=A_DIM)),
    lambda d: _bm(d, _target(rule="no such rule")),
    lambda d: _bm(d, _target(splits=["events_a.no_such"])),
    lambda d: _bm(d, _target(filters=[{"member": "events_a.no_such", "op": "eq", "values": ["x"]}])),
    lambda d: _bm(d, {"name": "p", "kind": "peer", "source": "s", "by": A_M}),
    lambda d: _m(d, A_M).update(date="events_a.no_such"),
    lambda d: _m(d, A_M).update(date=A_DIM),
], ids=["glossary_link", "level_unknown", "level_is_measure", "rule_entity", "rule_measure", "target_measure",
        "target_rule", "target_split", "target_filter", "peer_by", "date_unknown", "date_not_time"])
def test_a_missing_or_wrong_kind_member_is_refused(fixture_alpha, mutate):
    """CHK-1."""
    doc = _doc("alpha")
    mutate(doc)
    _refused(fixture_alpha, doc, "member_not_found")


def test_a_document_with_every_new_place_loads(fixture_alpha):
    """CHK-1 near miss, PLC-1..13: valid declarations load without a refusal or a blocker."""
    doc = _doc("alpha")
    h.views(doc)[0]["ext"].update(label="Area A", description="d")
    h.ext_data(h.dataset(doc, "events_a")).update(label="Events", when_to_use="counts", row_meaning="one event")
    _model(doc, "glossary", _term(linked=[A_M, A_DIM], other_words=["word_b"]))
    _model(doc, "levels", _levels(A_TIER, A_SEG))
    _model(doc, "calculated_rules", _rule())
    _d(doc, A_DIM)["dirty_value_map"] = {"north": ["code_1"]}
    date = _second_date(doc, "view_a")
    _m(doc, A_M).update(rules=["r"], desired_direction="increase", display_scale="thousand", date=date,
                        usual_change=0.1, usual_change_source="owner", high_months=[1], low_months=[6])
    _bm(doc, _target(measure=A_M, rule="active segments", splits=[A_DIM],
                     filters=[{"member": A_DIM, "op": "eq", "values": ["code_1"]}]),
        {"name": "p", "kind": "peer", "source": "s", "by": A_DIM}, member=A_M2)
    report = _load(fixture_alpha, doc)
    assert report.blockers == []


# ================================================================ CHK-2, CHK-3: glossary
@pytest.mark.parametrize("terms", [
    (_term("Word_A"), _term("word_a")),
    (_term("word_a"), _term("word_b", other_words=["WORD_A"])),
    (_term("word_a", other_words=["x_one"]), _term("word_b", other_words=["X_One"])),
], ids=["term_term", "term_other", "other_other"])
def test_a_glossary_word_used_twice_is_refused(fixture_alpha, terms):
    """CHK-2."""
    doc = _doc("alpha")
    _model(doc, "glossary", *terms)
    _refused(fixture_alpha, doc, "glossary_term_repeated")


def test_a_term_without_a_link_is_a_report_line(fixture_alpha):
    """CHK-3."""
    doc = _doc("alpha")
    _model(doc, "glossary", _term("loose_word", linked=[]), _term("tied_word"))
    report = _load(fixture_alpha, doc)
    assert [i.name for i in _items(report, "glossary_not_linked:")] == ["glossary_not_linked:loose_word"]


# ================================================================ CHK-4, CHK-5, CHK-6: levels
def test_a_level_member_twice_is_refused(fixture_alpha):
    """CHK-4."""
    doc = _doc("alpha")
    _model(doc, "levels", _levels(A_TIER, A_SEG, A_TIER))
    _refused(fixture_alpha, doc, "level_repeated")


def test_a_level_on_personal_data_is_refused(fixture_alpha):
    """CHK-5 (`sites_a.site_name` is pii hide)."""
    doc = _doc("alpha")
    _model(doc, "levels", _levels("sites_a.area", "sites_a.site_name"))
    _refused(fixture_alpha, doc, "level_on_personal_data")


@pytest.mark.parametrize("fixture, top, lower, table, up_col, low_col", [
    ("alpha", A_DIM, "events_a.seg_id", "wh_a.events_a", "region_code", "seg_id"),
    ("beta", "flows_b.channel_b", "flows_b.entity_key", "wh_b.flows_b", "channel_b", "entity_key"),
])
def test_a_level_that_is_not_unique_is_a_report_line_with_the_count(request, fixture, top, lower, table, up_col,
                                                                     low_col):
    """CHK-6: the count of lower values with several upper values, blanks left out, never a value."""
    dsn = request.getfixturevalue(f"fixture_{fixture}")
    doc = _doc(fixture)
    _model(doc, "levels", _levels(top, lower))
    count = _scalar(dsn, f"SELECT count(*) FROM (SELECT {low_col} FROM {table} WHERE {low_col} IS NOT NULL AND "
                         f"{up_col} IS NOT NULL GROUP BY {low_col} HAVING count(DISTINCT {up_col}) > 1) x")
    assert count > 1
    lines = _items(_load(dsn, doc), "level_not_unique:list_a:")
    assert len(lines) == 1 and lines[0].name.split(":")[2] in (top, lower)
    assert re.search(rf"\b{count}\b", lines[0].evidence)
    assert not re.search(r"code_\d|chan_\d", lines[0].evidence)


@pytest.mark.parametrize("fixture, top, lower", [
    ("alpha", A_TIER, A_SEG),                     # one segment has a blank tier: blanks are left out
    ("beta", "entities_b.entity_kind", "entities_b.entity_label"),
])
def test_a_unique_level_has_no_report_line(request, fixture, top, lower):
    """CHK-6 near miss."""
    doc = _doc(fixture)
    _model(doc, "levels", _levels(top, lower))
    report = _load(request.getfixturevalue(f"fixture_{fixture}"), doc)
    assert not _items(report, "level_not_unique:")


def test_levels_of_two_datasets_are_not_verified(fixture_alpha):
    """CHK-6."""
    doc = _doc("alpha")
    _model(doc, "levels", _levels(A_TIER, A_DIM))
    report = _load(fixture_alpha, doc)
    assert [i for i in report.items if "list_a" in i.name and i.status == "skipped_unverified"]


# ================================================================ CHK-7..11: value meanings
@pytest.mark.parametrize("meanings", [
    {"north": ["code_1"], "south": ["code_1"]},
    {"north": ["code_1"], "code_1": ["code_2"]},
], ids=["stored_under_two_words", "word_is_a_stored_value_of_another"])
def test_a_repeated_value_meaning_is_refused(fixture_alpha, meanings):
    """CHK-7."""
    doc = _doc("alpha")
    _d(doc, A_DIM)["dirty_value_map"] = meanings
    _refused(fixture_alpha, doc, "value_meaning_repeated", "code_1", "code_2")


@pytest.mark.parametrize("fixture, member", [("alpha", "sites_a.site_name"), ("beta", "entities_b.entity_label")])
def test_value_meanings_on_personal_data_are_refused(request, fixture, member):
    """CHK-8."""
    doc = _doc(fixture)
    _d(doc, member).update(pii="hide", dirty_value_map={"first": ["stored_secret"]})
    _refused(request.getfixturevalue(f"fixture_{fixture}"), doc, "value_meaning_on_personal_data", "stored_secret")


SHARED = ("flows_b.entity_key", "ledger_b.entity_key", "snap_b.entity_key")


@pytest.mark.parametrize("maps", [
    [{"first": ["1"]}],
    [{"first": ["1"]}, {"first": ["2"]}, {"first": ["1"]}],
], ids=["only_one_has_meanings", "different_meanings"])
def test_shared_dimensions_with_other_value_meanings_are_refused(fixture_beta, maps):
    """CHK-9."""
    doc = _doc("beta")
    for member, meanings in zip(SHARED, maps):
        _d(doc, member)["dirty_value_map"] = meanings
    _refused(fixture_beta, doc, "value_meaning_mismatch")


def test_shared_dimensions_with_the_same_value_meanings_load(fixture_beta):
    """CHK-9 near miss."""
    doc = _doc("beta")
    for member in SHARED:
        _d(doc, member)["dirty_value_map"] = {"first": ["1"]}
    _load(fixture_beta, doc)


@pytest.mark.parametrize("sql, additivity, warned", [
    ("COUNT(DISTINCT region_code)", "non_additive", True),
    ("COUNT(*)", "additive", False),
    ("COUNT(1)", "additive", False),
    ("COUNT(region_code)", "additive", False),
], ids=["reads_the_column", "row_count", "row_count_1", "filled_cells"])
def test_a_measure_that_reads_a_column_with_meanings_is_a_report_line(fixture_alpha, sql, additivity, warned):
    """CHK-10."""
    doc = _doc("alpha")
    _d(doc, A_DIM)["dirty_value_map"] = {"north": ["code_1"]}
    h.dataset(doc, "events_a")["metrics"].append(
        {"name": "codes", "expression": {"sql": sql}, "datatype": "Integer",
         "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"additivity": additivity}}]})
    h.views(doc)[0]["measures"].append("events_a.codes")
    names = [i.name for i in _items(_load(fixture_alpha, doc), "value_meaning_in_measure:")]
    assert bool(names) is warned
    if warned:
        assert names[0].startswith("value_meaning_in_measure:events_a.codes:") and names[0].endswith("region_code")


@pytest.mark.parametrize("fixture, member, table, column", [
    ("alpha", A_DIM, "wh_a.events_a", "region_code"),
    ("beta", "flows_b.channel_b", "wh_b.flows_b", "channel_b"),
])
def test_values_without_a_meaning_are_counted_never_shown(request, fixture, member, table, column):
    """CHK-11."""
    dsn = request.getfixturevalue(f"fixture_{fixture}")
    doc = _doc(fixture)
    prefix = "code" if fixture == "alpha" else "chan"
    known = [f"{prefix}_1", f"{prefix}_2"]
    _d(doc, member)["dirty_value_map"] = {"first": known[:1], "second": known[1:]}
    count = _scalar(dsn, f"SELECT count(DISTINCT {column}) FROM {table} WHERE {column} NOT IN "
                         f"('{known[0]}', '{known[1]}')")
    lines = _items(_load(dsn, doc), "value_without_meaning:")
    assert [i.name for i in lines] == [f"value_without_meaning:{member}"]
    assert re.search(rf"\b{count}\b", lines[0].evidence) and not re.search(rf"{prefix}_\d", lines[0].evidence)


# ================================================================ CHK-12: direction
@pytest.mark.parametrize("higher, direction, ossie, ok", [
    (True, "increase", "higher_is_better", True),
    (False, "decrease", "lower_is_better", True),
    (None, "neutral", "neutral", True),
    (True, "decrease", None, False),
    (False, "increase", None, False),
    (True, "neutral", None, False),
    (None, "decrease", "higher_is_better", False),
    (None, "neutral", "lower_is_better", False),
])
def test_the_three_directions_must_agree(fixture_alpha, higher, direction, ossie, ok):
    """CHK-12, PLC-7."""
    doc = _doc("alpha")
    ext = _m(doc, A_M)
    ext.pop("higher_is_better")
    ext["desired_direction"] = direction
    if higher is not None:
        ext["higher_is_better"] = higher
    if ossie is not None:
        h.metric(doc, "events_a", "measure_a")["extended_metadata"] = {"desired_direction": ossie}
    if ok:
        _load(fixture_alpha, doc)
    else:
        _refused(fixture_alpha, doc, "direction_mismatch")


# ================================================================ CHK-13, CHK-14: benchmarks
@pytest.mark.parametrize("own, target, ok", [
    ({}, {"unit": "unit_z"}, False),
    ({"currency_column": "region_code"}, {}, False),
    ({"currency_column": "region_code"}, {"currency_column": "seg_id"}, False),
    ({"currency_column": "region_code"}, {"currency_column": "region_code"}, True),
], ids=["unit", "currency_on_one", "other_column", "same"])
def test_a_target_has_the_unit_and_currency_of_its_measure(fixture_alpha, own, target, ok):
    """CHK-13."""
    doc = _doc("alpha")
    _m(doc, A_M).update(own)
    _m(doc, A_M2).update(target)
    _bm(doc, _target())
    if ok:
        _load(fixture_alpha, doc)
    else:
        _refused(fixture_alpha, doc, "benchmark_unit_mismatch")


@pytest.mark.parametrize("own, target, ok", [
    ({}, {}, True),
    ({"currency_column": "region_code"}, {"currency_column": "item_qty"}, True),
    ({"currency_column": "region_code"}, {}, False),
    ({}, {"currency_column": "item_qty"}, False),
    ({}, {"unit": "unit_z"}, False),
], ids=["no_currency", "both_have_one", "only_measure", "only_target", "unit"])
def test_a_target_of_another_dataset(fixture_alpha, own, target, ok):
    """CHK-13: two datasets."""
    doc = _doc("alpha")
    _m(doc, A_M).update(own)
    _m(doc, "event_items_a.measure_c").update(target)
    _bm(doc, _target(measure="event_items_a.measure_c"))
    if ok:
        _load(fixture_alpha, doc)
    else:
        _refused(fixture_alpha, doc, "benchmark_unit_mismatch")


def test_two_benchmarks_with_one_name_are_refused(fixture_alpha):
    """CHK-14."""
    doc = _doc("alpha")
    _bm(doc, _target(), {"name": "figure a", "kind": "peer", "source": "s", "by": A_DIM})
    _refused(fixture_alpha, doc, "benchmark_repeated")


def test_one_benchmark_name_on_two_measures_loads(fixture_alpha):
    """CHK-14 near miss."""
    doc = _doc("alpha")
    _bm(doc, _target())
    _bm(doc, {"name": "figure a", "kind": "peer", "source": "s", "by": A_DIM}, member=A_M2)
    _load(fixture_alpha, doc)


# ================================================================ CHK-15: the date of a measure
def test_a_date_in_no_view_of_the_measure_is_refused(fixture_alpha):
    """CHK-15."""
    doc = _doc("alpha")
    _m(doc, A_M)["date"] = _second_date(doc)
    _refused(fixture_alpha, doc, "measure_date_not_in_view")


@pytest.mark.parametrize("in_both", [False, True])
def test_the_date_must_be_in_every_view_of_the_measure(fixture_alpha, in_both):
    """CHK-15."""
    doc = _doc("alpha")
    other = h.clone(h.views(doc)[0])
    other["name"] = "view_a2"
    h.views(doc).append(other)
    _m(doc, A_M)["date"] = _second_date(doc, *(("view_a", "view_a2") if in_both else ("view_a",)))
    if in_both:
        _load(fixture_alpha, doc)
    else:
        _refused(fixture_alpha, doc, "measure_date_not_in_view")


def test_a_date_of_another_area_is_refused(fixture_beta):
    """CHK-15."""
    doc = _doc("beta")
    _m(doc, "flows_b.measure_d")["date"] = "ledger_b.date_c"
    _refused(fixture_beta, doc, "measure_date_not_in_view")


# ================================================================ CHK-16, CHK-17: personal data
@pytest.mark.parametrize("key, ok", [("seg_id", True), ("no_such", False), ("site_id", False)],
                         ids=["field", "unknown", "field_of_another_dataset"])
def test_person_key_is_a_field_of_the_dataset(fixture_alpha, key, ok):
    """CHK-16."""
    doc = _doc("alpha")
    _d(doc, A_SEG)["person_key"] = key
    if ok:
        _load(fixture_alpha, doc)
    else:
        _refused(fixture_alpha, doc, "member_not_found")


@pytest.mark.parametrize("pii, code", [("mask", "deferred_feature:pii_mask"),
                                       ("allow_aggregate_only", "deferred_feature:pii_count_only")])
def test_masked_and_count_only_data_are_refused_until_step_3(fixture_alpha, pii, code):
    """CHK-17."""
    doc = _doc("alpha")
    _d(doc, A_SEG)["pii"] = pii
    _refused(fixture_alpha, doc, code)


# ================================================================ CHK-18..20: calculated rules
@pytest.mark.parametrize("over, code", [
    ({"kind": "band"}, "rule_kind_not_supported"),
    ({"kind": "mapping"}, "rule_kind_not_supported"),
    ({"kind": "calculation"}, "rule_kind_not_supported"),
    ({"per": "none"}, "rule_period_required"),
], ids=["CHK-18-band", "CHK-18-mapping", "CHK-18-calculation", "CHK-19"])
def test_a_rule_that_is_not_built_is_refused(fixture_alpha, over, code):
    """CHK-18 CHK-19."""
    doc = _doc("alpha")
    _model(doc, "calculated_rules", _rule(**over))
    _refused(fixture_alpha, doc, code)


def test_a_threshold_rule_loads(fixture_alpha):
    """CHK-18 near miss."""
    doc = _doc("alpha")
    _model(doc, "calculated_rules", _rule(kind="threshold", per="year", op="lte"))
    _load(fixture_alpha, doc)


@pytest.mark.parametrize("rules, terms", [
    ([_rule("name a"), _rule("Name A")], []),
    ([_rule("name a"), _rule("name b", other_words=["NAME A"])], []),
    ([_rule("name a", other_words=["w"]), _rule("name b", other_words=["W"])], []),
    ([_rule("name a")], [_term("Name A", linked=["sites_a.area"])]),
    ([_rule("name a", other_words=["w"])], [_term("w", linked=["sites_a.area"])]),
], ids=["name_name", "name_other", "other_other", "glossary_name", "glossary_other"])
def test_a_repeated_rule_word_is_refused(fixture_alpha, rules, terms):
    """CHK-20."""
    doc = _doc("alpha")
    _model(doc, "calculated_rules", *rules)
    _model(doc, "glossary", *terms)
    _refused(fixture_alpha, doc, "rule_name_repeated")


@pytest.mark.parametrize("linked", [["sites_a.area"], [A_SEG], [A_M], ["sites_a.area", A_M], []],
                         ids=["other", "entity", "measure", "measure_among_others", "no_link"])
def test_a_glossary_term_of_a_rule_word_with_a_fitting_link_loads(fixture_alpha, linked):
    """CHK-20: a term that links to the entity or the measure of the rule, or has no link, is no conflict."""
    doc = _doc("alpha")
    _model(doc, "calculated_rules", _rule("name a"))
    _model(doc, "glossary", _term("name a", linked=linked))
    if linked == ["sites_a.area"]:                        # neither the entity nor the measure of the rule
        _refused(fixture_alpha, doc, "rule_name_repeated")
    else:
        _load(fixture_alpha, doc)


# ================================================================ CHK-21: records beside the model
def _confirmed(**over) -> dict:
    return {"measure": A_M, "start": "2025-01-01", "end": "2025-02-01", "filters": [], "value": 1,
            "tolerance_pct": 1, "data_cutoff": "2025-02-15", "source": "s", "confirmed_by": "owner", **over}


def _problem(**over) -> dict:
    return {"target": "events_a", "kind": "gap", "severity": "info", "text": "t", "state": "open",
            "repaired": False, "source": "s", "as_of": "2025-02-01", **over}


def _event(**over) -> dict:
    return {"name": "n", "kind": "other", "start": "2025-01-01", "end": "2025-01-01", "source": "s",
            "approved": True, **over}


def _check(cls: str, record: dict):
    beside = importlib.import_module("phase_b.contracts.beside")
    check = importlib.import_module("phase_b.s1.beside").check
    check(_doc("alpha"), [getattr(beside, cls).model_validate(record)])


@pytest.mark.parametrize("cls, record", [
    ("ConfirmedNumber", _confirmed()), ("ConfirmedNumber", _confirmed(data_cutoff="2025-01-31")),
    ("DataProblem", _problem()), ("DataProblem", _problem(target=A_DIM)),
    ("Event", _event()), ("Event", _event(place={"member": A_DIM, "value": "code_1"})),
], ids=["confirmed", "cutoff_on_last_day", "problem_dataset", "problem_member", "one_day_event", "event_place"])
def test_a_good_record_passes(cls, record):
    """CHK-21 near miss."""
    _check(cls, record)


@pytest.mark.parametrize("cls, record, code", [
    ("ConfirmedNumber", _confirmed(measure="events_a.no_such"), "member_not_found"),
    ("ConfirmedNumber", _confirmed(measure=A_DIM), "member_not_found"),
    ("ConfirmedNumber", _confirmed(filters=[{"member": "events_a.no_such", "op": "eq", "values": ["secret_v"]}]),
     "member_not_found"),
    ("DataProblem", _problem(target="no_such"), "member_not_found"),
    ("Event", _event(place={"member": "events_a.no_such", "value": "secret_v"}), "member_not_found"),
    ("ConfirmedNumber", _confirmed(end="2024-12-01"), "period_invalid"),
    ("DataProblem", _problem(affected_start="2025-02-01", affected_end="2025-01-01"), "period_invalid"),
    ("Event", _event(start="2025-01-02"), "period_invalid"),
    ("ConfirmedNumber", _confirmed(data_cutoff="2025-01-15"), "period_not_closed"),
    ("ConfirmedNumber", _confirmed(data_cutoff="2025-01-30"), "period_not_closed"),
    ("ConfirmedNumber", _confirmed(end="2025-01-01"), "period_invalid"),
    ("DataProblem", _problem(affected_start="2025-02-01", affected_end="2025-02-01"), "period_invalid"),
], ids=["measure_unknown", "measure_is_dimension", "filter_member", "target", "place", "confirmed_order",
        "problem_order", "event_order", "period_open",
        "cutoff_one_day_early", "confirmed_empty", "problem_empty"])
def test_a_bad_record_is_refused(cls, record, code):
    """CHK-21."""
    with pytest.raises(LoaderRefusal) as exc:
        _check(cls, record)
    assert exc.value.code == code and "secret_v" not in str(exc.value.detail)


# ================================================================ PUB-1, PUB-2
def _join(doc: dict, rel: str, value: str) -> dict:
    r = next(r for r in doc["relationships"] if r["name"] == rel)
    r["nonportable_extensions"] = [{"vendor_name": "CEPHEI", "data": {"join_type": value}}]
    return doc


def _of(entry, key: str):
    return entry[key] if isinstance(entry, dict) else getattr(entry, key)


def test_inner_loads_with_a_blocker_that_names_the_link(fixture_alpha):
    """PUB-2 PLC-14."""
    report = _load(fixture_alpha, _join(_doc("alpha"), "events_to_sites", "inner"))
    assert [(b.code, b.name) for b in report.blockers] == [("join_type_inner_undecided", "events_to_sites")]


@pytest.mark.parametrize("data", [{"join_type": "outer"}, {"join_type": "left", "extra_key": 1}],
                         ids=["value", "unknown_key"])
def test_a_bad_entry_of_a_link_is_refused(fixture_alpha, data):
    """PLC-14."""
    doc = _join(_doc("alpha"), "events_to_sites", "left")
    doc["relationships"][1]["nonportable_extensions"][0]["data"] = data
    _refused(fixture_alpha, doc, "cephei_ext_invalid")


def test_publish_is_blocked_before_anything_is_written(fixture_alpha, app_conn, admin_conn):
    """PUB-1: all blockers are listed, nothing is written and the live version keeps serving."""
    tenant = f"t_items_{uuid.uuid4().hex[:10]}"

    def rows():
        return admin_conn.execute("SELECT version, manifest FROM phase_b.model_versions WHERE tenant_id = %s "
                                  "ORDER BY version", (tenant,)).fetchall()
    try:
        assert publish(app_conn, tenant, _load(fixture_alpha, _doc("alpha"))) == 1
        before = rows()
        doc = _join(_join(_doc("alpha"), "events_to_sites", "inner"), "events_to_segments", "inner")
        report = _load(fixture_alpha, doc)
        with pytest.raises(LoaderRefusal) as exc:
            publish(app_conn, tenant, report)
        assert exc.value.code == "publish_blocked"
        blockers = exc.value.detail["blockers"]
        assert {(_of(b, "code"), _of(b, "name")) for b in blockers} == {
            ("join_type_inner_undecided", "events_to_sites"),
            ("join_type_inner_undecided", "events_to_segments")}
        assert rows() == before and [r[0] for r in before] == [1]
    finally:
        admin_conn.execute("DELETE FROM phase_b.model_versions WHERE tenant_id = %s", (tenant,))


# ================================================================ GEN-1, PUB-2: nothing changes for old documents
# taken from the product before this change (no product code of the items): sha256 of the Cube model text
CUBE_SHA = {"alpha": "55caa728a737b6cd7c659d253048ae6e998ee09c4ce845b1d6acf4ea0d2f867c",
            "beta": "faa7d3d366401a07025d58b58238383604c4fa8334195c0c76e4d582a2f61fa2"}
def _lines(prefix: str, names: str) -> list[str]:
    return [f"{prefix}:{n}|ok" for n in names.split()]


def _wording(measures: str, others: str) -> list[str]:
    out = [f"wording:{code}:{m}|ok" for m in measures.split()
           for code in ("member_without_label", "measure_without_meaning")]
    return out + [f"wording:member_without_label:{m}|ok" for m in others.split()]


_A_DS = "events_a segments_a sites_a event_items_a"
_B_DS = "flows_b flow_lines_b ledger_b snap_b entities_b"
ITEMS: dict[str, list[str]] = {
    "alpha": [
        *_lines("members", _A_DS), *_lines("grain", _A_DS),
        *_lines("join", "events_to_segments events_to_sites events_to_items"),
        *_lines("measure", "events_a.measure_a events_a.measure_b events_a.ratio_a event_items_a.measure_c"),
        *_lines("default_kpis", "view_a"),
        *_wording("events_a.measure_a events_a.measure_b events_a.ratio_a event_items_a.measure_c",
                  "events_a.region_code segments_a.seg_name segments_a.tier sites_a.site_name sites_a.area "
                  "events_a.date_a")],
    "beta": [
        *_lines("members", _B_DS), *_lines("grain", _B_DS),
        *_lines("join", "flows_to_entities ledger_to_entities snap_to_entities flows_to_lines"),
        *_lines("measure", "flows_b.measure_d flows_b.measure_e flows_b.ratio_b flow_lines_b.measure_f "
                           "ledger_b.measure_g snap_b.measure_h"),
        *_lines("shared_dimension", "dim_shared"), *_lines("default_kpis", "view_b view_c view_d"),
        *_wording("flows_b.measure_d flows_b.measure_e flows_b.ratio_b flow_lines_b.measure_f",
                  "flows_b.entity_key flows_b.channel_b entities_b.entity_label entities_b.entity_kind "
                  "flows_b.date_b"),
        *_wording("ledger_b.measure_g", "ledger_b.entity_key ledger_b.zone_b ledger_b.date_c"),
        *_wording("snap_b.measure_h", "snap_b.entity_key snap_b.snap_date")],
}


def _sha(model: dict) -> str:
    return hashlib.sha256(translate.to_cube_model(model).encode()).hexdigest()


@pytest.mark.parametrize("fixture", ["alpha", "beta"])
def test_an_old_document_loads_as_before(request, fixture):
    """GEN-1 PUB-2: same load items, no blocker, same Cube model text; a published old version still serves."""
    doc = _doc(fixture)
    report = _load(request.getfixturevalue(f"fixture_{fixture}"), doc)
    assert [f"{i.name}|{i.status}" for i in report.items] == ITEMS[fixture]
    assert _sha(doc) == CUBE_SHA[fixture]
    assert policy.get_model({**report.model, "_load_report": []}).views
    assert report.blockers == []


@pytest.mark.parametrize("fixture", ["alpha", "beta"])
def test_join_type_left_gives_the_same_cube_model(request, fixture):
    """PUB-2 GEN-1."""
    dsn = request.getfixturevalue(f"fixture_{fixture}")
    plain = _load(dsn, _doc(fixture))
    doc = _doc(fixture)
    for rel in [r["name"] for r in doc["relationships"]]:
        _join(doc, rel, "left")
    left = _load(dsn, doc)
    assert translate.to_cube_model(left.model) == translate.to_cube_model(plain.model)
    assert left.blockers == [] and [i.name for i in left.items] == [i.name for i in plain.items]
