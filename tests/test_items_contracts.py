"""Onboarding items, block A step 1: contracts, benchmark kinds, records beside the model, the inventory of Phase A.
No database, no warehouse, no LLM. Synthetic names only."""
from __future__ import annotations

import importlib
import importlib.util
import json
from decimal import Decimal

import pytest
import yaml
from pydantic import ValidationError

from phase_b.contracts import s1_ext as s1
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import _Model
from tests.fixtures import helpers as h

PHASE_A = h.FIXTURES_DIR / "phase_a"
OSSIE = h.FIXTURES_DIR.parents[1] / "phase_b" / "s1" / "vendor" / "ossie-schema.json"

IDENT = {"ident": {"parts": ["s", "t"]}}
VIEW = {"default_time_dim": "a.d"}
MEASURE = {"additivity": "additive"}
TERM = {"term": "word_a", "meaning": "a meaning", "kind": "concept", "other_words": ["word_b"], "linked": ["a.m"]}
LEVELS = {"name": "list_a", "kind": "geography", "members": ["a.x", "a.y"]}
RULE = {"name": "active accounts", "other_words": [], "description": "d", "kind": "classification",
        "entity": "a.x", "measure": "a.m", "op": "gte", "value": 1, "per": "month"}


def _bad(cls, good: dict, **over) -> None:
    """The good value is accepted first, so that the refusal of the bad one is not the refusal of the whole field."""
    cls.model_validate(good)
    with pytest.raises(ValidationError):
        cls.model_validate({**good, **over})


# ================================================================ places in s1_ext
@pytest.mark.parametrize("cls, base, field, value", [
    pytest.param("ViewExt", VIEW, "label", "Area A", id="PLC-1-label"),
    pytest.param("ViewExt", VIEW, "description", "What area A holds", id="PLC-1-description"),
    pytest.param("DatasetExt", IDENT, "label", "Table A", id="PLC-2-label"),
    pytest.param("DatasetExt", IDENT, "when_to_use", "When to use: counts", id="PLC-2-when_to_use"),
    pytest.param("DatasetExt", IDENT, "row_meaning", "One row per record", id="PLC-2-row_meaning"),
    pytest.param("MeasureExt", MEASURE, "rules", ["test rows are left out"], id="PLC-4-rules"),
    pytest.param("MeasureExt", MEASURE, "desired_direction", "decrease", id="PLC-7-direction"),
    pytest.param("MeasureExt", MEASURE, "display_scale", "lakh", id="PLC-9-scale"),
    pytest.param("MeasureExt", MEASURE, "date", "a.d", id="PLC-11-date"),
    pytest.param("DimensionExt", {}, "pii", "allow_aggregate_only", id="PLC-12-pii"),
    pytest.param("DimensionExt", {}, "person_key", "key_a", id="PLC-12-person_key"),
])
def test_a_new_place_is_accepted(cls, base, field, value):
    """PLC-1 PLC-2 PLC-4 PLC-7 PLC-9 PLC-11 PLC-12."""
    assert getattr(getattr(s1, cls).model_validate({**base, field: value}), field) == value


@pytest.mark.parametrize("cls, base, field, value", [
    pytest.param("DatasetExt", IDENT, "label", "two\nlines", id="PLC-2-label"),
    pytest.param("DatasetExt", IDENT, "when_to_use", "two\nlines", id="PLC-2-when_to_use"),
    pytest.param("DatasetExt", IDENT, "row_meaning", "two\nlines", id="PLC-2-row_meaning"),
    pytest.param("MeasureExt", MEASURE, "desired_direction", "higher_is_better", id="PLC-7"),
    pytest.param("MeasureExt", MEASURE, "display_scale", "dozen", id="PLC-9"),
])
def test_a_bad_value_of_a_new_place_is_refused(cls, base, field, value):
    """PLC-2 PLC-7 PLC-9."""
    model = getattr(s1, cls)
    model.model_validate({**base, field: "neutral" if field == "desired_direction" else
                          "million" if field == "display_scale" else "one line"})
    with pytest.raises(ValidationError):
        model.model_validate({**base, field: value})


def test_higher_is_better_still_loads_beside_the_new_direction():
    """PLC-7."""
    ext = s1.MeasureExt.model_validate({**MEASURE, "higher_is_better": True, "desired_direction": "increase"})
    assert (ext.higher_is_better, ext.desired_direction) == (True, "increase")


def test_glossary_term():
    """PLC-3."""
    assert s1.GlossaryTerm.model_validate(TERM).model_dump() == TERM
    short = s1.GlossaryTerm.model_validate({"term": "word_a", "meaning": "m"})
    assert (short.kind, short.other_words, short.linked) == (None, [], [])
    _bad(s1.GlossaryTerm, TERM, kind="person")
    _bad(s1.GlossaryTerm, TERM, extra_key=1)


def test_level_list():
    """PLC-5."""
    assert s1.LevelList.model_validate(LEVELS).model_dump() == LEVELS
    assert s1.LevelList.model_validate({"name": "l", "members": ["a.x", "a.y"]}).kind is None
    _bad(s1.LevelList, LEVELS, members=["a.x"])
    _bad(s1.LevelList, LEVELS, kind="colour")


def test_dirty_value_map_is_business_word_to_stored_values():
    """PLC-6 (the field exists today)."""
    assert s1.DimensionExt(dirty_value_map={"north": ["n", "nth"]}).dirty_value_map == {"north": ["n", "nth"]}


@pytest.mark.parametrize("over", [
    {"usual_change": -0.1}, {"high_months": [13]}, {"low_months": [0]}, {"high_months": [3], "low_months": [3]},
    {"usual_change_source": None},
], ids=["negative", "month_13", "month_0", "month_in_both", "no_source"])
def test_usual_change(over):
    """PLC-10."""
    good = {**MEASURE, "usual_change": 0.0, "usual_change_source": "owner", "high_months": [1, 12],
            "low_months": [6]}
    _bad(s1.MeasureExt, good, **over)


@pytest.mark.parametrize("kind", ["classification", "threshold", "band", "mapping", "calculation"])
def test_calculated_rule_kinds_are_in_the_contract(kind):
    """PLC-13 (kinds that are not built are refused by the loader, CHK-18)."""
    assert s1.CalculatedRule.model_validate({**RULE, "kind": kind}).kind == kind


def test_calculated_rule_values():
    """PLC-13."""
    rule = s1.CalculatedRule.model_validate({**RULE, "labels": ["active accounts", "lapsed accounts"]})
    assert rule.entity == "a.x" and rule.measure == "a.m" and rule.labels
    for per in ("month", "quarter", "year", "none"):
        s1.CalculatedRule.model_validate({**RULE, "per": per})
    for over in ({"op": "eq"}, {"per": "day"}, {"kind": "group"}, {"extra_key": 1}):
        _bad(s1.CalculatedRule, RULE, **over)


@pytest.mark.parametrize("labels", [["only one"], ["a", "b", "c"]], ids=["one", "three"])
def test_labels_are_exactly_two_texts(labels):
    """PLC-13."""
    _bad(s1.CalculatedRule, {**RULE, "labels": ["yes text", "no text"]}, labels=labels)


def test_join_type_of_a_relationship():
    """PLC-14."""
    assert s1.RelationshipExt().join_type in (None, "left")
    assert s1.RelationshipExt(join_type="inner").join_type == "inner"
    _bad(s1.RelationshipExt, {"join_type": "left"}, join_type="outer")
    _bad(s1.RelationshipExt, {"join_type": "left"}, extra_key=1)


# ================================================================ benchmarks (3.2)
BM = {"name": "figure a", "source": "owner"}
BENCHMARKS = {
    "historical_baseline": {"offset_months": 1},
    "threshold": {"warn": 10, "bad": 5, "per": "month"},
    "target": {"measure": "a.t", "per": "month", "filters": [], "rule": "active accounts", "splits": ["a.x"]},
    "seasonal_baseline": {"years": 2},
    "peer": {"by": "a.x"},
}


@pytest.mark.parametrize("kind", BENCHMARKS)
def test_benchmark_of_each_kind(kind):
    """PLC-8: each kind is accepted with its details and refused with a detail of another kind."""
    good = {**BM, "kind": kind, **BENCHMARKS[kind]}
    other = {"historical_baseline": {"years": 2}, "threshold": {"measure": "a.t"}, "target": {"by": "a.x"},
             "seasonal_baseline": {"offset_months": 1}, "peer": {"warn": 1}}[kind]
    assert s1.Benchmark.model_validate(good).kind == kind
    _bad(s1.Benchmark, good, **other)


@pytest.mark.parametrize("kind, over", [
    ("historical_baseline", {"offset_months": 0}), ("threshold", {"warn": None, "bad": None}),
    ("threshold", {"per": "day"}), ("target", {"measure": None}), ("target", {"per": None}),
    ("seasonal_baseline", {"years": 1}), ("peer", {"by": None}), ("peer", {"source": None}),
    ("peer", {"kind": "average"}),
])
def test_benchmark_with_missing_or_bad_details_is_refused(kind, over):
    """PLC-8."""
    _bad(s1.Benchmark, {**BM, "kind": kind, **BENCHMARKS[kind]}, **over)


@pytest.mark.parametrize("one", ["warn", "bad"])
def test_threshold_needs_only_one_limit(one):
    """PLC-8."""
    s1.Benchmark.model_validate({**BM, "kind": "threshold", one: 1, "per": "year"})


def test_benchmarks_of_a_measure_keep_text_entries_and_their_order():
    """PLC-8."""
    typed = {**BM, "kind": "peer", "by": "a.x"}
    ext = s1.MeasureExt.model_validate({**MEASURE, "benchmarks": ["a.t", typed, "a.u"]})
    assert ext.benchmarks[0] == "a.t" and ext.benchmarks[1].name == "figure a" and ext.benchmarks[2] == "a.u"


# ================================================================ records beside the model
RECORDS = {
    "ConfirmedNumber": {"measure": "a.m", "start": "2025-01-01", "end": "2025-02-01", "filters": [],
                        "value": 12.5, "tolerance_pct": 0, "data_cutoff": "2025-03-01", "source": "s",
                        "confirmed_by": "owner"},
    "DataProblem": {"target": "a.x", "kind": "gap", "severity": "warning", "text": "t",
                    "affected_start": "2025-01-01", "affected_end": "2025-02-01", "state": "open",
                    "repaired": False, "source": "s", "as_of": "2025-02-02"},
    "Event": {"name": "n", "kind": "festival", "start": "2025-01-01", "end": "2025-01-01",
              "place": {"member": "a.x", "value": "v"}, "expected_effect": "either", "source": "s",
              "approved": True},
}


def _record(name: str):
    return getattr(importlib.import_module("phase_b.contracts.beside"), name)


@pytest.mark.parametrize("name, req", [("ConfirmedNumber", "PLC-15"), ("DataProblem", "PLC-16"), ("Event", "PLC-17")])
def test_a_record_beside_the_model(name, req):
    """PLC-15 PLC-16 PLC-17: the record is accepted; an unknown key is refused."""
    cls = _record(name)
    assert set(RECORDS[name]) == set(cls.model_fields), req
    _bad(cls, RECORDS[name], extra_key=1)


@pytest.mark.parametrize("name, over", [
    pytest.param("ConfirmedNumber", {"tolerance_pct": -1}, id="PLC-15-tolerance"),
    pytest.param("DataProblem", {"severity": "high"}, id="PLC-16-severity"),
    pytest.param("DataProblem", {"state": "closed"}, id="PLC-16-state"),
    pytest.param("Event", {"kind": "holiday"}, id="PLC-17-kind"),
    pytest.param("Event", {"expected_effect": "up"}, id="PLC-17-effect"),
])
def test_a_bad_record_is_refused(name, over):
    """PLC-15 PLC-16 PLC-17."""
    _bad(_record(name), RECORDS[name], **over)


@pytest.mark.parametrize("name, optional", [("DataProblem", ("affected_start", "affected_end")),
                                            ("Event", ("place", "expected_effect"))])
def test_optional_keys_of_a_record(name, optional):
    """PLC-16 PLC-17."""
    _record(name).model_validate({k: v for k, v in RECORDS[name].items() if k not in optional})


@pytest.mark.parametrize("name, over, code, field", [
    pytest.param("ConfirmedNumber", {}, None, None, id="closed"),
    pytest.param("ConfirmedNumber", {"end": "2025-01-01"}, "period_invalid", "end", id="empty"),
    pytest.param("ConfirmedNumber", {"data_cutoff": "2025-01-30"}, "period_not_closed", "data_cutoff", id="open"),
    pytest.param("DataProblem", {"affected_start": "2025-02-01", "affected_end": "2025-02-01"},
                 "period_invalid", "affected_end", id="problem"),
    pytest.param("Event", {"end": "2024-12-31"}, "period_invalid", "end", id="event"),
])
def test_the_period_of_one_record_is_checked_without_a_model(name, over, code, field):
    """CHK-21."""
    check_period = importlib.import_module("phase_b.s1.beside").check_period
    record = _record(name).model_validate({**RECORDS[name], **over})
    if code is None:
        check_period(record)
        return
    with pytest.raises(LoaderRefusal) as exc:
        check_period(record)
    assert (exc.value.code, exc.value.detail) == (code, {"record": name, "field": field})


# ================================================================ GEN-1 and the deferred items
def _old_exts(doc: dict):
    """(parsed contract, CEPHEI data of the document) of every entity."""
    m = _Model(doc)
    for name, d in m.ds.items():
        yield m.ds_ext[name], h.ext_data(d)
        for met in d.get("metrics", []):
            yield m.metric_ext[f"{name}.{met['name']}"], h.ext_data(met)
    for mid, ext in m.field_ext.items():
        if ext["dimension"] is not None:
            yield ext["dimension"], h.ext_data(m.fields[mid])["dimension"]
    for view, raw in zip(m.views, h.views(doc)):
        yield view.ext, raw["ext"]


NEW = {"DatasetExt": ("label", "when_to_use", "row_meaning"), "ViewExt": ("label", "description"),
       "DimensionExt": ("person_key",),
       "MeasureExt": ("rules", "desired_direction", "display_scale", "date", "usual_change",
                      "usual_change_source", "high_months", "low_months")}


@pytest.mark.parametrize("fixture", ["alpha", "beta"])
def test_a_document_without_new_fields_parses_to_equal_contracts(fixture):
    """GEN-1."""
    doc = h.read_doc(h.FIXTURES_DIR / fixture / "model.yaml")
    for parsed, raw in _old_exts(h.clone(doc)):
        dumped = parsed.model_dump(mode="json", exclude_unset=True)
        assert set(dumped) == set(raw)
        assert type(parsed).model_validate(raw) == parsed
        for new in NEW[type(parsed).__name__]:
            assert getattr(parsed, new) in (None, []), new


def _model_with(mutate) -> None:
    doc = h.read_doc(h.FIXTURES_DIR / "alpha" / "model.yaml")
    mutate(doc)
    _Model(doc)


def _measure(doc):
    return h.ext_data(h.metric(doc, "events_a", "measure_a"))


@pytest.mark.parametrize("mutate", [
    pytest.param(lambda d: _measure(d).update(drivers=[{"name": "events_a.measure_b", "driver_type": "leading"}]),
                 id="item12-typed_drivers"),
    pytest.param(lambda d: _measure(d).update(useful_splits=[]), id="item13-useful_splits"),
    pytest.param(lambda d: _measure(d).update(blocked_splits=[]), id="item13-blocked_splits"),
    pytest.param(lambda d: _measure(d).update(about="events_a.seg_id"), id="item16-about"),
    pytest.param(lambda d: h.ext_data(d).update(external_series=[]), id="item20-external_series"),
])
def test_a_deferred_item_is_an_unknown_key(mutate):
    """Spec section 1: items 12, 13, 16 and 20 have no contract."""
    with pytest.raises(LoaderRefusal) as exc:
        _model_with(mutate)
    assert exc.value.code == "cephei_ext_invalid"


@pytest.mark.parametrize("key, value", [("glossary", [TERM]), ("levels", [LEVELS]), ("calculated_rules", [RULE])],
                         ids=["PLC-3", "PLC-5", "PLC-13"])
def test_a_new_model_key_is_parsed_and_its_unknown_keys_are_refused(key, value):
    """PLC-3 PLC-5 PLC-13."""
    _model_with(lambda d: h.ext_data(d).update({key: value}))
    with pytest.raises(LoaderRefusal) as exc:
        _model_with(lambda d: h.ext_data(d).update({key: [{**value[0], "extra_key": 1}]}))
    assert exc.value.code == "cephei_ext_invalid"


# ================================================================ inventory (3.6)
def _json(name: str) -> dict:
    return json.loads((PHASE_A / name).read_text(encoding="utf-8"))


def _place_exists(place: str) -> bool:
    if place.startswith("ossie:"):
        cls, _, prop = place.removeprefix("ossie:").partition(".")
        defs = json.loads(OSSIE.read_text(encoding="utf-8"))["$defs"]
        return prop in defs.get(cls, {}).get("properties", {})
    cls, _, field = place.partition(".")
    for module in ("phase_b.contracts.s1_ext", "phase_b.contracts.beside"):
        try:
            found = getattr(importlib.import_module(module), cls, None)
        except ModuleNotFoundError:
            continue
        if found is not None:
            return field in found.model_fields
    return False


def _problems(fields: dict, inventory: dict) -> set[tuple[str, str]]:
    have = {f"{t}.{c}" for t, cols in fields["tables"].items() for c in cols}
    decided = {f"{t}.{c}": d for t, cols in inventory["tables"].items() for c, d in cols.items()}
    out = {("no_decision", c) for c in have - set(decided)}
    out |= {("unknown_column", c) for c in set(decided) - have}
    out |= {("bad_place", d["place"]) for d in decided.values()
            if d["decision"] == "used" and not _place_exists(d["place"])}
    return out


def test_the_field_list_is_made_from_a_named_commit(tmp_path):
    """INV-1: the list has its commit, and the script reads migrations."""
    fields = _json("fields.json")
    assert fields["commit"] and fields["commit"] == _json("inventory.json")["commit"]
    assert fields["tables"] and all(fields["tables"].values())
    script = h.FIXTURES_DIR.parents[1] / "scripts" / "phase_a_manifest.py"
    spec = importlib.util.spec_from_file_location("phase_a_manifest", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "0001.sql").write_text(
        "CREATE TABLE s.t_a (id int PRIMARY KEY, note text DEFAULT 'a,b', UNIQUE (id));\n"
        "ALTER TABLE s.t_a ADD COLUMN extra int;\n", encoding="utf-8")
    assert module.read(tmp_path) == {"t_a": ["id", "note", "extra"]}


def test_every_decision_is_complete():
    """INV-2."""
    for table, cols in _json("inventory.json")["tables"].items():
        for col, d in cols.items():
            assert d["decision"] in ("used", "deferred", "excluded"), (table, col)
            assert isinstance(d["published"], bool), (table, col)
            assert d.get("place") if d["decision"] == "used" else d.get("reason"), (table, col)


def test_the_inventory_matches_the_field_list_and_our_contracts():
    """INV-3."""
    assert _problems(_json("fields.json"), _json("inventory.json")) == set()


@pytest.mark.parametrize("corrupt, want", [
    (lambda t: t["glossary_terms"].pop("term"), ("no_decision", "glossary_terms.term")),
    (lambda t: t["glossary_terms"].update(colour={"decision": "excluded", "reason": "r", "published": False}),
     ("unknown_column", "glossary_terms.colour")),
    (lambda t: t["datasets"]["name"].update(place="DatasetExt.colour"), ("bad_place", "DatasetExt.colour")),
], ids=["no_decision", "unknown_column", "bad_place"])
def test_the_inventory_check_finds_each_fault(corrupt, want):
    """INV-3."""
    inventory = _json("inventory.json")
    corrupt(inventory["tables"])
    assert want in _problems(_json("fields.json"), inventory)


# ---- INV-4: where each published column shows in the form of generate_ossie_yaml
def _export() -> dict:
    return yaml.safe_load((PHASE_A / "export.yaml").read_text(encoding="utf-8"))


_M = "semantic_model.*"
_D, _F = _M + ".datasets.*", _M + ".datasets.*.fields.*"
_N, _R = _M + ".metrics.*", _M + ".relationships.*"
_H = _M + ".custom_extensions.*.data.hierarchies.*"
_DX, _FX, _NX = _D + ".custom_extensions.*.data", _F + ".custom_extensions.*.data", _N + ".custom_extensions.*.data"
EXPR = ".expression.dialects.*.expression"
NOTE = ".ai_context.instructions"
# published column -> (path, text that the value holds or None). A column that only links or filters points to the
# item that it shapes.
EXPORT_KEYS = {
    "benchmarks.metric_id": (_NX + ".benchmarks", None),
    "benchmarks.benchmark_type": (_NX + ".benchmarks.*", "target"),
    "business_rules.name": (_NX + ".rules.*", None),
    "business_rules.condition_ast": (_N + EXPR, "CASE WHEN NOT COALESCE("),
    "data_issues.physical_table_id": (_D + NOTE, "Data note:"),
    "data_issues.physical_column_id": (_F + NOTE, "Data note:"),
    "data_issues.check_type": (_F + NOTE, "had extra spaces"),
    "data_issues.measurement": (_F + NOTE, "12 values"),
    "data_issues.impact_text": (_D + NOTE, "Late rows are missing."),
    "data_issues.proposed_handling": (_F + EXPR, "TRIM("),
    "data_issues.handling_expression": (_F + EXPR, "TRIM("),
    "datasets.physical_table_id": (_D + ".source", "FROM "),
    "datasets.name": (_D + ".name", None),
    "datasets.description": (_D + ".description", None),
    "datasets.grain": (_DX + ".grain", None),
    "datasets.primary_key": (_D + ".primary_key", None),
    "datasets.ai_context": (_D + ".ai_context.examples", None),
    "datasets.when_to_use": (_D + NOTE, "When to use: "),
    "drivers.driver_type": (_NX + ".drivers.*", None),
    "fields.dataset_id": (_D + ".fields", None),
    "fields.physical_column_id": (_F + EXPR, None),
    "fields.name": (_F + ".name", None),
    "fields.description": (_F + ".description", None),
    "fields.expression": (_F + EXPR, None),
    "fields.is_time": (_F + ".dimension.is_time", None),
    "fields.default_aggregation": (_FX + ".aggregation", None),
    "fields.additivity": (_FX + ".additivity", None),
    "fields.unit": (_FX + ".unit", None),
    "fields.format": (_FX + ".format", None),
    "fields.ai_context": (_F + ".ai_context.examples", None),
    "hierarchies.name": (_H + ".name", None),
    "hierarchies.kind": (_H + ".kind", None),
    "hierarchy_levels.hierarchy_id": (_H + ".levels", None),
    "hierarchy_levels.level_no": (_H + ".levels.*", None),
    "hierarchy_levels.name": (_H + ".levels.*.name", None),
    "hierarchy_levels.field_id": (_H + ".levels.*.field", None),
    "metrics.name": (_N + ".name", None),
    "metrics.description": (_N + ".description", None),
    "metrics.expression": (_N + EXPR, None),
    "metrics.rule_ids": (_NX + ".rules", None),
    "metrics.unit": (_NX + ".unit", None),
    "metrics.currency": (_NX + ".currency", None),
    "metrics.scale": (_NX + ".scale", None),
    "metrics.format": (_NX + ".format", None),
    "metrics.additivity": (_NX + ".additivity", None),
    "metrics.ai_context": (_N + ".ai_context.examples", None),
    "physical_columns.column_name": (_D + ".source", "SELECT "),
    "physical_tables.schema_name": (_D + ".source", '"sales_x".'),
    "physical_tables.table_name": (_D + ".source", '"orders_x"'),
    "pii_classifications.physical_column_id": (_FX + ".masked", None),
    "pii_classifications.action": (_FX + ".count_only", None),
    "relationships.name": (_R + ".name", None),
    "relationships.from_dataset_id": (_R + ".from", None),
    "relationships.to_dataset_id": (_R + ".to", None),
    "relationships.from_columns": (_R + ".from_columns", None),
    "relationships.to_columns": (_R + ".to_columns", None),
    "relationships.cardinality": (_R + ".custom_extensions.*.data.cardinality", None),
    "synonyms.synonym": (_F + ".ai_context.synonyms", None),
}


def _values(node, path: list[str]) -> list:
    """The values at `path`; "*" is every entry of a list, and `data` of an extension is JSON text."""
    if not path:
        return [node] if node not in (None, "", [], {}) else []
    if path[0] == "*":
        return [v for x in node for v in _values(x, path[1:])] if isinstance(node, list) else []
    if not isinstance(node, dict) or path[0] not in node:
        return []
    child = node[path[0]]
    if path[0] == "data" and isinstance(child, str):
        child = json.loads(child)
    return _values(child, path[1:])


def test_every_published_column_is_in_the_made_up_export():
    """INV-4: the columns marked published and the columns followed here are the same set."""
    export = _export()
    published = {f"{t}.{c}" for t, cols in _json("inventory.json")["tables"].items() for c, d in cols.items()
                 if d["published"]}
    assert published == set(EXPORT_KEYS)
    for column, (path, text) in EXPORT_KEYS.items():
        found = _values(export, path.split("."))
        assert found, column
        assert text is None or any(text in str(v) for v in found), column
    assert export["version"] == "0.1.1" and isinstance(export["semantic_model"], list)


# ================================================================ the exact value of a confirmed number
@pytest.mark.parametrize("raw", ['"12.10"', "12.10"], ids=["json_text", "json_number"])
def test_a_confirmed_value_is_exact(raw):
    """PLC-15."""
    body = json.dumps({**RECORDS["ConfirmedNumber"], "value": "@"}).replace('"@"', raw)
    value = _record("ConfirmedNumber").model_validate_json(body).value
    assert isinstance(value, Decimal) and value == Decimal("12.10")


@pytest.mark.parametrize("value", ["NaN", "Infinity", float("nan"), float("-inf")])
def test_a_confirmed_value_is_finite(value):
    """PLC-15."""
    _bad(_record("ConfirmedNumber"), RECORDS["ConfirmedNumber"], value=value)
