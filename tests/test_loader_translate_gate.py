"""The integration review's class of model defects (owner, 19 Dec 2026): the loader refuses at publish every form the
translator would skip or crash on, and a load-time translate gate refuses the load if the translator skips or raises
on anything. Pure unit tests: no database, no warehouse, no Cube process; run with `--noconftest` (no test lock).
Synthetic F-alpha fixture only (spec 0.1)."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from phase_b.engine.cube import translate as t
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from tests.fixtures import helpers as h

FIXTURES = Path(__file__).parent / "fixtures"
DIALECTS = ["postgres", "tsql"]


def doc(name: str = "alpha") -> dict:
    return h.clone(h.read_doc(FIXTURES / name / "model.yaml"))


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


def refused(d: dict, dialect: str) -> LoaderRefusal:
    runner = NoWarehouseRunner(dialect)
    with pytest.raises(LoaderRefusal) as e:
        load(d, runner)
    assert runner.calls == 0, "refused before any warehouse statement"
    return e.value


def passes_no_warehouse_checks(d: dict, dialect: str) -> None:
    with pytest.raises(NoWarehouse):
        load(d, NoWarehouseRunner(dialect))


# ---------------------------------------------------------------- qualified columns (the translator raised)
@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_qualified_column_in_a_measure_is_refused(dialect):
    d = doc()
    h.metric(d, "events_a", "measure_a")["expression"]["sql"] = "SUM(events_a.amount_a)"
    err = refused(d, dialect)
    assert err.code == "qualified_column_in_expression"
    assert err.detail["member"] == "events_a.measure_a" and err.detail["column"] == "events_a.amount_a"


@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_qualified_column_in_a_field_is_refused(dialect):
    d = doc()
    h.field(d, "events_a", "region_code")["expression"]["sql"] = "events_a.region_code"
    err = refused(d, dialect)
    assert err.code == "qualified_column_in_expression" and err.detail["member"] == "events_a.region_code"


# ---------------------------------------------------------------- view datasets not reachable from datasets[0]
@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_view_dataset_not_reachable_from_its_first_dataset_is_refused(dialect):
    d = doc()
    views = h.views(d)
    v = copy.deepcopy(next(x for x in views if x["name"] == "view_a"))
    v["name"] = "view_x"
    v["datasets"] = ["segments_a", "events_a"]        # relationships go events_a -> segments_a, not back
    v["measures"] = ["events_a.measure_a"]
    v["dimensions"] = ["segments_a.seg_name"]
    views.append(v)
    err = refused(d, dialect)
    assert err.code == "view_dataset_not_reachable"
    assert err.detail == {"view": "view_x", "dataset": "events_a", "root": "segments_a"}


# ---------------------------------------------------------------- relationship without cardinality (OSSIE: ManyToOne)
@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_relationship_without_cardinality_is_many_to_one_in_the_translator_too(dialect):
    d = doc()
    rel = next(r for r in d["relationships"] if r["name"] == "events_to_segments")
    del rel["cardinality"]
    model = yaml.safe_load(t.to_cube_model(d, dialect))       # raised KeyError before
    ev = next(c for c in model["cubes"] if c["name"] == "events_a")
    assert next(j for j in ev["joins"] if j["name"] == "segments_a")["relationship"] == "many_to_one"
    passes_no_warehouse_checks(d, dialect)


# ---------------------------------------------------------------- the translate gate
@pytest.mark.parametrize("dialect", DIALECTS)
def test_the_fixture_passes_the_translate_gate(dialect):
    passes_no_warehouse_checks(doc(), dialect)
    passes_no_warehouse_checks(doc("beta"), dialect)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_the_gate_refuses_a_load_the_translator_skips_anything_of(dialect, monkeypatch):
    seen = []

    def skipped(manifest, dialect_):
        seen.append(dialect_)
        return [("events_a.measure_a", "some_reason")]

    monkeypatch.setattr(t, "model_skipped", skipped)
    err = refused(doc(), dialect)
    assert err.code == "translate_gate_failed"
    assert err.detail["skipped"] == [{"member": "events_a.measure_a", "reason": "some_reason"}]
    assert seen == [dialect]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_the_gate_refuses_a_load_the_translator_raises_on(dialect, monkeypatch):
    def boom(manifest, dialect_):
        raise t.TranslateError("some_code", "events_a.measure_a")

    monkeypatch.setattr(t, "model_skipped", boom)
    err = refused(doc(), dialect)
    assert err.code == "translate_gate_failed"
    assert err.detail["error_class"] == "TranslateError" and err.detail["error_code"] == "some_code"

