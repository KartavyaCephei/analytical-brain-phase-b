"""Step 4b test helpers for the utility routes: model variants (a second, smaller view with its own
role; a PII dimension) and a recording fake for the DistinctValuesSource protocol.
Synthetic names only. Variants are clones; the fixture model files are never edited."""
from __future__ import annotations

from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4

ROLE_V2 = "role_v2"        # all_rows role limited to the second view
VIEW_X = "view_x"          # second view: one measure, one dimension (the text dimension)

# PII truth (owner Q6): F-alpha marks sites_a.site_name as `hide` in its YAML; F-beta has no PII
# dimension in its YAML, so the test makes meta["pii_dim"] PII by mutation.
YAML_PII = {"alpha": "sites_a.site_name"}


def first_view(doc: dict) -> dict:
    return h.views(doc)[0]


def m_second_view(doc: dict, fx) -> None:
    base = first_view(doc)
    ext = h.clone(base["ext"])
    ext["default_kpis"] = [w4.measure_id(fx)]
    h.views(doc).append({
        "name": VIEW_X, "datasets": [fx.meta["fact"]],
        "measures": [w4.measure_id(fx)], "dimensions": [w4.text_dim_id(fx)],
        "time_dimensions": list(base["time_dimensions"]), "ext": ext})
    h.tenant(doc)["roles"].append({"name": ROLE_V2, "access_scope": "all_rows",
                                   "allowed_views": [VIEW_X]})


def m_pii(doc: dict, fx) -> None:
    h.dim_ext(doc, *fx.meta["pii_dim"])["pii"] = "hide"


def pii_dim_id(fx) -> str:
    return YAML_PII.get(fx.name) or ".".join(fx.meta["pii_dim"])


def other_dim_ids(fx, doc: dict) -> list[str]:
    """Dimensions of the first view that are not the text dimension (not in VIEW_X)."""
    return [d for d in first_view(doc)["dimensions"] if d != w4.text_dim_id(fx)]


class RecordingSource:
    """Fake DistinctValuesSource: records every call, returns `values` (any length)."""

    def __init__(self, values: list | None = None):
        self.values = list(values) if values is not None else []
        self.calls: list[dict] = []

    def fetch(self, *, user, view, dimension, filters, predicates, limit):
        self.calls.append({"user": user, "view": view, "dimension": dimension,
                           "filters": filters, "predicates": predicates, "limit": limit})
        return list(self.values)
