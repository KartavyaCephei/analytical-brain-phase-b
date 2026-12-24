"""An area may not have the name of a dataset: the engine gives each of them one name in one namespace, and then it
can compile no query of the whole model. Synthetic names of fixture alpha only."""
from __future__ import annotations

import pytest

from phase_b.s1 import loader
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.runner import ReadOnlyRunner
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h


def _with_second_area(name: str) -> dict:
    doc = h.clone(h.read_doc(FIXTURES / "alpha" / "model.yaml"))
    first = h.views(doc)[0]
    h.views(doc).append({"name": name, "datasets": ["events_a"], "measures": ["events_a.measure_a"],
                         "dimensions": ["events_a.region_code"], "time_dimensions": list(first["time_dimensions"]),
                         "ext": {"default_time_dim": "events_a.date_a"}})
    return doc


def _load(doc, dsn):
    return loader.load(doc, ReadOnlyRunner(dsn, budget=500))


@pytest.mark.parametrize("name", ["events_a", "segments_a"])       # its own dataset, and another one
def test_an_area_named_like_a_dataset_is_refused(fixture_alpha, name):
    with pytest.raises(LoaderRefusal) as exc:
        _load(_with_second_area(name), fixture_alpha)
    assert (exc.value.code, exc.value.detail) == ("area_named_like_dataset", {"view": name})


def test_an_area_with_a_name_of_its_own_loads(fixture_alpha):      # control
    assert _load(_with_second_area("view_s"), fixture_alpha) is not None
