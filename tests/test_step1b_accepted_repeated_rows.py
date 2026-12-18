"""Step 1b, spec 16 amendment 8: accepted repeated grain rows in the loader's grain check.

Fake-runner cases need no database. The last cases use the synthetic Postgres fixtures.
Synthetic fixture names only."""
from __future__ import annotations

import re

import pytest
import sqlglot
from pydantic import ValidationError

from phase_b.contracts.s1_ext import DatasetExt
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from phase_b.s1.runner import assert_single_select
from tests.fixtures import helpers as h
from tests.test_step1b_loader_tsql import FakeRunner, _doc, _refusal
from tests.test_step1_loader import _expected_duplicates, _runner, _scalar

DIALECTS = ["postgres", "tsql"]


def _grain_datasets(doc: dict) -> list[dict]:
    return [d for d in doc["datasets"] if h.ext_data(d).get("grain_keys")]


def _accept(doc: dict, n, only: str | None = None) -> dict:
    for d in _grain_datasets(doc):
        if only is None or d["name"] == only:
            h.ext_data(d)["accepted_repeated_grain_rows"] = n
    return doc


# ---------- the contract ----------
def test_contract_field_defaults_to_none_and_accepts_positive_ints():
    base = {"ident": {"parts": ["s", "t"]}}
    assert DatasetExt.model_validate(base).accepted_repeated_grain_rows is None
    assert DatasetExt.model_validate({**base, "accepted_repeated_grain_rows": 1}).accepted_repeated_grain_rows == 1


@pytest.mark.parametrize("bad", [0, -1, True, False, 1.5, 2.0, "2"])
def test_contract_rejects_bad_values(bad):
    with pytest.raises(ValidationError):
        DatasetExt.model_validate({"ident": {"parts": ["s", "t"]}, "accepted_repeated_grain_rows": bad})


@pytest.mark.parametrize("bad", [0, -1, True])
def test_loader_gives_cephei_ext_invalid_for_a_bad_value(bad):
    doc = _accept(_doc(), bad)
    e = _refusal(FakeRunner("postgres"), doc)
    assert e.code == "cephei_ext_invalid" and "accepted_repeated_grain_rows" in e.detail["fields"]


# ---------- loader, fake runner ----------
@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_matching_surplus_passes(dialect):
    runner = FakeRunner(dialect, dup=2)
    report = load(_accept(_doc(), 2), runner)
    accepted = {f"grain:{d['name']}" for d in _grain_datasets(_doc())}
    grain = [i for i in report.items if i.name in accepted]
    assert len(grain) == len(accepted) >= 1 and all(i.status == "ok" for i in grain)
    assert all("2 accepted repeated grain rows" in i.evidence and "full dataset" in i.evidence
               for i in grain)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_larger_surplus_than_declared_is_refused(dialect):
    e = _refusal(FakeRunner(dialect, dup=2), _accept(_doc(), 1))
    assert e.code == "accepted_repeated_rows_changed"
    assert e.detail["declared"] == 1 and e.detail["measured"] == 2
    assert e.detail["grain_keys"]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_duplicates_without_the_field_are_refused_as_before(dialect):
    e = _refusal(FakeRunner(dialect, dup=2))
    assert e.code == "grain_keys_not_unique" and e.detail["duplicates"] == 2


@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_declared_surplus_that_is_gone_is_refused(dialect):
    e = _refusal(FakeRunner(dialect, dup=0), _accept(_doc(), 3))
    assert e.code == "accepted_repeated_rows_changed"
    assert e.detail["declared"] == 3 and e.detail["measured"] == 0


@pytest.mark.parametrize("dialect", DIALECTS)
def test_null_grain_keys_are_still_refused_when_the_field_is_set(dialect):
    e = _refusal(FakeRunner(dialect, dup=2, nulls=2), _accept(_doc(), 2))
    assert e.code == "grain_key_null" and e.detail["null_rows"] == 2


def test_tsql_statements_parse_with_the_field_set():
    runner = FakeRunner("tsql", dup=2)
    load(_accept(_doc(), 2), runner)
    assert runner.sql
    for sql in runner.sql:
        assert sqlglot.parse(sql, read="tsql")
        assert_single_select(sql, dialect="tsql")


class _PerTable(FakeRunner):
    """Surplus of 2 only in the statements that read the `events_a` table."""

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        self.dup = 2 if "events_a" in sql else 0
        return super().run(sql, params, budget=budget, timeout_seconds=timeout_seconds)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_the_surplus_is_measured_on_the_full_dataset_even_with_sampling(dialect):
    doc = _accept(_doc(), 2, only="events_a")
    h.tenant(doc)["warehouse_policy"]["loader_sampling"] = True
    runner = _PerTable(dialect)
    report = load(doc, runner)
    capped = r"\bTOP \d+\b|\bLIMIT \d+\b"
    groups = [s for s in runner.sql if "GROUP BY" in s and "IS NOT NULL" not in s]
    mine = [s for s in groups if "events_a" in s]
    others = [s for s in groups if "events_a" not in s]
    assert mine and others
    assert all(not re.search(capped, s) for s in mine)
    assert all(re.search(capped, s) for s in others)
    by_name = {i.name: i for i in report.items}
    assert by_name["grain:events_a"].status == "skipped_unverified"


# ---------- loader, real synthetic database ----------
# Key: the date column of the fixture's composite dataset. It repeats and holds no NULL, so the
# surplus check is under test and the NULL check passes (a NULL key is still refused: test f).
def _key(fx):
    ds, cols = fx.meta["composite"]
    return ds, [cols[-1]]


def _surplus(fx) -> int:
    _, cols = _key(fx)
    expected = int(_expected_duplicates(fx, fx.meta["composite_table"], cols))  # SUM() is a Decimal
    nulls = _scalar(fx, f"SELECT count(*) FROM {fx.meta['composite_table']} WHERE {cols[0]} IS NULL")
    assert expected > 0 and nulls == 0
    return expected


def _fx_doc(fx, declared: int):
    name, cols = _key(fx)
    doc = h.clone(h.read_doc(fx.model))
    ds = h.dataset(doc, name)
    ds.pop("primary_key", None)                # so that only the surplus check is under test
    h.ext_data(ds)["grain_keys"] = cols
    h.ext_data(ds)["accepted_repeated_grain_rows"] = declared
    return doc


def test_database_matching_declared_surplus_passes(fx):
    report = load(_fx_doc(fx, _surplus(fx)), _runner(fx))
    item = next(i for i in report.items if i.name == f"grain:{_key(fx)[0]}")
    assert item.status == "ok"


def test_database_one_more_than_the_surplus_is_refused(fx):
    expected = _surplus(fx)
    with pytest.raises(LoaderRefusal) as exc:
        load(_fx_doc(fx, expected + 1), _runner(fx))
    assert exc.value.code == "accepted_repeated_rows_changed"
    assert exc.value.detail["declared"] == expected + 1
    assert exc.value.detail["measured"] == expected


# ---------- no grain key: loud refusal, before any warehouse statement ----------
def _no_grain_doc(doc: dict, declared: int = 2) -> tuple[dict, str]:
    """A dataset without measures (so `grain_keys_required` does not fire first) gets the field
    and an empty grain key list."""
    ds = next(d for d in doc["datasets"] if not d.get("metrics"))
    h.ext_data(ds)["grain_keys"] = []
    h.ext_data(ds)["accepted_repeated_grain_rows"] = declared
    return doc, ds["name"]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_field_without_grain_keys_is_refused_before_any_statement(dialect):
    doc, name = _no_grain_doc(_doc())
    runner = FakeRunner(dialect)
    e = _refusal(runner, doc)
    assert e.code == "accepted_rows_without_grain_key"
    assert e.detail["dataset"] == name and e.detail["declared"] == 2
    assert runner.sql == []


def test_database_field_without_grain_keys_is_refused(fx):
    doc, name = _no_grain_doc(h.clone(h.read_doc(fx.model)))
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, _runner(fx))
    assert exc.value.code == "accepted_rows_without_grain_key"
    assert exc.value.detail["dataset"] == name and exc.value.detail["declared"] == 2
