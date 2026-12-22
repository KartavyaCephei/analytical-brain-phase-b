"""One shared list of supported measure shapes (owner, 19 Dec 2026), used by BOTH the S1 loader (an unsupported
measure is refused at publish with `measure_shape_not_supported`) and the Cube translator (every listed shape
compiles, in both dialects). Pure unit tests: no database, no warehouse, no Cube process. They run with
`--noconftest`, so they never take the shared test lock. Synthetic F-alpha / F-beta fixtures only (spec 0.1)."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from phase_b.engine.cube import translate as t
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from tests.fixtures import helpers as h

FIXTURES = Path(__file__).parent / "fixtures"
DIALECTS = ["postgres", "tsql"]


def _shapes():
    from phase_b.s1 import measure_shapes
    return measure_shapes


def doc(name: str) -> dict:
    return h.clone(h.read_doc(FIXTURES / name / "model.yaml"))


def with_metric(sql: str, additivity: str, rule: str | None = None) -> tuple[dict, str]:
    """F-alpha (or F-beta for a semi-additive measure) plus one metric `measure_x` listed in a view."""
    name, ds, view, d = ("beta", "snap_b", "view_d", doc("beta")) if additivity == "semi_additive" \
        else ("alpha", "events_a", "view_a", doc("alpha"))
    ext = {"unit": "unit_x", "additivity": additivity, **({"semi_additive_rule": rule} if rule else {})}
    h.dataset(d, ds)["metrics"].append({"name": "measure_x", "expression": {"sql": sql}, "datatype": "Decimal",
                                        "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": ext}]})
    next(v for v in h.views(d) if v["name"] == view)["measures"].append(f"{ds}.measure_x")
    return d, f"{ds}.measure_x"


# ---------------------------------------------------------------- the shared list
def test_the_list_names_each_supported_shape_with_a_description_and_examples():
    s = _shapes()
    assert set(s.SHAPES) == {"aggregate", "scaled_sum", "combined_sum", "composite", "semi_additive_sum",
                             "semi_additive_count"}
    assert all(isinstance(text, str) and text for text in s.SHAPES.values())
    assert {kind for kind, *_ in s.SUPPORTED_EXAMPLES} == set(s.SHAPES)
    assert s.REFUSAL_CODE == "measure_shape_not_supported"


def _supported():
    return [pytest.param(*e, id=f"{e[0]}:{e[1]}") for e in _shapes().SUPPORTED_EXAMPLES]


def _unsupported():
    return [pytest.param(*e, id=f"{e[3]}:{e[0]}") for e in _shapes().UNSUPPORTED_EXAMPLES]


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("kind,sql,additivity,rule", _supported())
def test_every_supported_example_is_classified_as_its_shape(dialect, kind, sql, additivity, rule):
    shape = _shapes().classify(sql, additivity, rule, dialect)
    assert shape.kind == kind and shape.reason is None


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("sql,additivity,rule,reason", _unsupported())
def test_every_unsupported_example_gives_its_reason(dialect, sql, additivity, rule, reason):
    shape = _shapes().classify(sql, additivity, rule, dialect)
    assert shape.kind is None and shape.reason == reason


def test_the_unsupported_list_covers_every_reason_code():
    s = _shapes()
    assert {e[3] for e in s.UNSUPPORTED_EXAMPLES} == set(s.REASONS)


# ---------------------------------------------------------------- the translator compiles every listed shape
@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("kind,sql,additivity,rule", _supported())
def test_the_translator_compiles_every_supported_shape(dialect, kind, sql, additivity, rule):
    d, mid = with_metric(sql, additivity, rule)
    assert mid not in dict(t.model_skipped(d, dialect))
    view = "view_d" if additivity == "semi_additive" else "view_a"
    assert mid in t.available_members(d, dialect)[view]
    model = yaml.safe_load(t.to_cube_model(d, dialect))
    cube = next(c for c in model["cubes"] if c["name"] == mid.split(".")[0])
    assert any(m["name"] == "measure_x" for m in cube["measures"])


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("sql,additivity,rule,reason", [        # the contract itself refuses an unknown rule
    p for p in _unsupported() if p.values[3] != "semi_additive_rule_not_supported"])
def test_the_translator_skips_exactly_the_refused_shapes_with_the_same_reason(dialect, sql, additivity, rule,
                                                                             reason):
    d, mid = with_metric(sql, additivity, rule)
    assert dict(t.model_skipped(d, dialect)).get(mid) == reason


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("name", ["alpha", "beta"])
def test_every_fixture_measure_is_a_listed_shape_and_nothing_is_skipped(dialect, name):
    d = doc(name)
    assert t.model_skipped(d, dialect) == []
    s = _shapes()
    for ds in d["datasets"]:
        for met in ds.get("metrics", []):
            ext = h.ext_data(met)
            shape = s.classify(met["expression"]["sql"], ext["additivity"], ext.get("semi_additive_rule"), dialect)
            assert shape.kind in s.SHAPES, (met["name"], shape.reason)


# ---------------------------------------------------------------- the loader refuses at publish
class NoWarehouse(Exception):
    """Raised when the loader reaches its first warehouse statement."""


class NoWarehouseRunner:
    def __init__(self, dialect: str):
        self.dialect = dialect
        self.calls = 0

    def __getattr__(self, name):
        def refuse(*a, **k):
            self.calls += 1
            raise NoWarehouse(name)
        return refuse

    def close(self):
        pass


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("sql,additivity,rule,reason", [
    p for p in _unsupported() if p.values[3] != "semi_additive_rule_not_supported"])
def test_the_loader_refuses_an_unsupported_measure_before_any_warehouse_statement(dialect, sql, additivity, rule,
                                                                                  reason):
    d, mid = with_metric(sql, additivity, rule)
    runner = NoWarehouseRunner(dialect)
    with pytest.raises(LoaderRefusal) as e:
        load(d, runner)
    assert e.value.code == "measure_shape_not_supported"
    assert e.value.detail["member"] == mid and e.value.detail["reason"] == reason
    assert set(_shapes().SHAPES) <= set(e.value.detail["supported"])
    assert runner.calls == 0


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("kind,sql,additivity,rule", _supported())
def test_the_loader_lets_every_supported_shape_through_to_the_warehouse_checks(dialect, kind, sql, additivity,
                                                                               rule):
    d, _ = with_metric(sql, additivity, rule)
    with pytest.raises(NoWarehouse):            # past every no-warehouse refusal: the checks need the warehouse
        load(d, NoWarehouseRunner(dialect))
