"""Step 4b B7 test world: model variants and a LoadedContext built straight from a (mutated)
fixture model document. No warehouse and no publish: B7 reads only the model document and the
user, and some variants (deferred features) are ones the S1 loader would refuse at publish, so
B7's own defence is tested here. Synthetic names only (spec 0.1)."""
from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace

from phase_b.contracts.ir import IRv1
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.contracts.user import UserContext
from phase_b.flow.b1_load import LoadedContext, _explicit_settings
from phase_b.index import policy
from tests.fixtures import helpers as h
from tests.fixtures.meta import META

FIXTURES = Path(__file__).parent

# per fixture: synthetic member ids used by the B7 tests
W = {
    "alpha": SimpleNamespace(
        view="view_a", fact="events_a", time_field="date_a",
        measure="events_a.measure_a", measure_2="events_a.measure_b",
        non_additive="events_a.ratio_a",
        dim="events_a.region_code",            # a dimension of the fact dataset
        other_dim="segments_a.tier",           # another dimension (no shared id)
        num_filterable="events_a.amount_a",    # numeric fact field, row_filterable: true
        num_plain="events_a.qty_a",            # numeric fact field, not row_filterable
        all_rows_role="role_all",
        yaml_pii=("sites_a", "site_name"),     # pii: hide in the model YAML (owner Q6)
    ),
    "beta": SimpleNamespace(
        view="view_b", fact="flows_b", time_field="date_b",
        measure="flows_b.measure_d", measure_2="flows_b.measure_e",
        non_additive="flows_b.ratio_b",
        dim="flows_b.channel_b",
        other_dim="entities_b.entity_kind",
        num_filterable="flows_b.amount_b",
        num_plain="flows_b.units_b",
        all_rows_role="role_b2",
        yaml_pii=None,                         # F-beta YAML has no hide dimension
    ),
}

ROLE_BLK = "role_blk4b"        # all_rows, column block on the fact text dimension
ROLE_ONE = "role_one4b"        # all_rows, allowed_views = [first view] only
SECOND = "_v2"                 # suffix of the cloned second view
MONTHLY = "_m"                 # suffix of the monthly time field / view


def doc_of(name: str) -> dict:
    return h.clone(h.read_doc(FIXTURES / name / "model.yaml"))


def _view(doc: dict, name: str) -> dict:
    return next(v for v in h.views(doc) if v["name"] == name)


# ---------- mutations: each takes (doc, name) ----------
def v_second_view(doc: dict, name: str, *, timezone: str | None = None) -> str:
    """Clone the first view as '<view>_v2' (same datasets and members). Returns the new name."""
    w = W[name]
    v = h.clone(_view(doc, w.view))
    v["name"] = w.view + SECOND
    if timezone is not None:
        v["ext"]["timezone"] = timezone
    h.views(doc).append(v)
    return v["name"]


def v_monthly_view(doc: dict, name: str) -> str:
    """Add a month-grain time field to the fact dataset and a view '<view>_m' whose only time
    dimension is that field (a coarser-grain view). Returns the new view name."""
    w = W[name]
    ds = h.dataset(doc, w.fact)
    base = h.field(doc, w.fact, w.time_field)
    f = h.clone(base)
    f["name"] = w.time_field + MONTHLY
    h.ext_data(f)["time_dimension"] = {"grain": "month"}
    ds["fields"].append(f)
    v = h.clone(_view(doc, w.view))
    v["name"] = w.view + MONTHLY
    tid = f"{w.fact}.{f['name']}"
    v["time_dimensions"] = [tid]
    v["ext"]["default_time_dim"] = tid
    v["ext"].pop("default_time_range", None)
    h.views(doc).append(v)
    return v["name"]


def v_unit(doc: dict, name: str, member: str, unit: str) -> None:
    ds, met = member.split(".", 1)
    h.ext_data(h.metric(doc, ds, met))["unit"] = unit


def v_currency_column(doc: dict, member: str, column: str) -> None:
    ds, met = member.split(".", 1)
    h.ext_data(h.metric(doc, ds, met))["currency_column"] = column


def v_semi_additive(doc: dict, member: str, rule: str) -> None:
    ds, met = member.split(".", 1)
    e = h.ext_data(h.metric(doc, ds, met))
    e["additivity"] = "semi_additive"
    e["semi_additive_rule"] = rule


def v_pii(doc: dict, ds: str, field: str, value: str) -> None:
    h.dim_ext(doc, ds, field)["pii"] = value


def v_role_blk(doc: dict, name: str) -> None:
    h.tenant(doc)["roles"].append({"name": ROLE_BLK, "access_scope": "all_rows",
                                   "column_blocks": [W[name].dim]})


def v_role_one_view(doc: dict, name: str) -> None:
    h.tenant(doc)["roles"].append({"name": ROLE_ONE, "access_scope": "all_rows",
                                   "allowed_views": [W[name].view]})


def pii_dim(doc: dict, name: str) -> str:
    """The pii: hide dimension of the fixture: the YAML one on F-alpha; on F-beta the
    meta pii_dim made PII by mutation (owner Q6). Returns its member id."""
    w = W[name]
    if w.yaml_pii is not None:
        ds, f = w.yaml_pii
        assert h.dim_ext(doc, ds, f).get("pii") == "hide"
    else:
        ds, f = META[name]["pii_dim"]
        v_pii(doc, ds, f, "hide")
    return f"{ds}.{f}"


# ---------- context ----------
def ctx_of(doc: dict, *roles: str, user_tz: str | None = None) -> LoadedContext:
    tenant = f"t4b7_{uuid.uuid4().hex[:10]}"
    user = UserContext(tenant_id=tenant, user_id="user_1", roles=list(roles), timezone=user_tz)
    return LoadedContext(user=user, tenant_id=tenant, model_version=1, manifest=doc,
                         settings=_explicit_settings(doc),
                         allowed_views=policy.allowed_views(doc, user), session_turns=[])


# ---------- plan builders ----------
def ir(view: str, measures: list[str], **kw) -> IRv1:
    return IRv1(view=view, measures=measures, **kw)


def card(route: str = "data", plans: list[IRv1] | None = None, purposes=None,
         **kw) -> PlannedSubQuestion:
    plans = plans or []
    if purposes is None:
        purposes = ["headline_kpi"] * len(plans)
    return PlannedSubQuestion(sub_question_id="sq_1", question_span="span_placeholder",
                              route=route, query_plans=plans, purposes=purposes, **kw)
