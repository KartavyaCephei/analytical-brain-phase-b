"""Synthetic task 4 catalogs. No warehouse queries and no lab search implementation."""
from copy import deepcopy
from pathlib import Path
import json

from phase_b.contracts.user import UserContext
from phase_b.flow.b1_load import LoadedContext
from phase_b.index import policy
from tests.fixtures import helpers as h

ROOT = Path(__file__).parent / "items4_retrieval"
PREFIX = "Represent this sentence for searching relevant passages: "


def corpus(name):
    folder = ROOT / name
    return (json.loads((folder / "catalog.json").read_text(encoding="utf-8")),
            json.loads((folder / "questions.json").read_text(encoding="utf-8")))


def model_of(catalog):
    template = h.read_doc(Path(__file__).parent / "alpha/model.yaml")
    doc = deepcopy(template)
    doc["name"] = "synthetic_search"
    doc["relationships"] = []
    data = h.ext_data(doc)
    data["tenant"]["roles"] = [
        {"name": "all", "access_scope": "all_rows"},
        {"name": "limited", "access_scope": "all_rows", "allowed_views": ["area_00"]}]
    data["tenant"]["row_grants"] = []
    data["tenant"]["default_view"] = None
    ds_by_name, areas = {}, {}
    for item in catalog:
        ds, name = item["id"].split(".", 1)
        if ds not in ds_by_name:
            dataset = deepcopy(template["datasets"][0])
            dataset.update(name=ds, metrics=[], fields=deepcopy(template["datasets"][0]["fields"][:2]))
            dataset["source"]["identifier"] = ["synthetic", ds]
            h.ext_data(dataset)["ident"]["parts"] = ["synthetic", ds]
            ds_by_name[ds] = dataset
        ent = {"name": name, "datatype": "Decimal",
               "expression": {"sql": f"SUM(value_{name})"},
               "label": item.get("label"), "description": item.get("description", ""),
               "ai_context": {"synonyms": item.get("synonyms", [])}}
        if item["kind"] == "measure":
            ent["nonportable_extensions"] = [{"vendor_name": "CEPHEI",
                                              "data": {"additivity": "additive"}}]
            ds_by_name[ds]["metrics"].append(ent)
        else:
            ent.update(datatype="String", expression={"sql": name}, dimension={},
                       nonportable_extensions=[{"vendor_name": "CEPHEI", "data": {"dimension": {}}}])
            ds_by_name[ds]["fields"].append(ent)
        for area in item.get("areas") or [ds]:
            view = areas.setdefault(area, {"name": area, "datasets": [], "measures": [],
                                          "dimensions": [], "time_dimensions": [],
                                          "ext": {"default_time_dim": f"{ds}.date_a"}})
            if ds not in view["datasets"]:
                view["datasets"].append(ds)
            td = f"{ds}.date_a"
            if td not in view["time_dimensions"]:
                view["time_dimensions"].append(td)
            view["measures" if item["kind"] == "measure" else "dimensions"].append(item["id"])
    doc["datasets"] = list(ds_by_name.values())
    data["views"] = list(areas.values())
    return doc


def catalog_of(areas=15, per_area=8):
    return [{"id": f"area_{a:02d}.metric_{m:02d}", "kind": "measure",
             "label": f"Metric {m:02d} of area {a:02d}", "synonyms": [f"alias {a:02d} {m:02d}"],
             "description": f"Synthetic aggregate {a:02d} {m:02d}"}
            for a in range(areas) for m in range(per_area)]


def context(doc=None, role="all", tenant="items4"):
    doc = doc or model_of(catalog_of())
    user = UserContext(tenant_id=tenant, user_id="reader", roles=[role])
    info = policy.get_model(doc)
    return LoadedContext(user=user, tenant_id=tenant, model_version=1, manifest=doc,
                         settings={"calendar": info.tenant.calendar.model_dump(),
                                   "timezone": "UTC", "locale": {}},
                         allowed_views=policy.allowed_views(info, user), session_turns=[])
