"""Helpers to read and mutate the synthetic model documents in tests."""
from __future__ import annotations

import copy
from pathlib import Path

import yaml

VENDOR = "CEPHEI"
FIXTURES_DIR = Path(__file__).parent


def read_doc(path: str | Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def clone(doc: dict) -> dict:
    return copy.deepcopy(doc)


def ext_data(entity: dict) -> dict:
    """The CEPHEI `data` object of a model / dataset / field / metric (created when missing)."""
    for e in entity.setdefault("nonportable_extensions", []):
        if e["vendor_name"] == VENDOR:
            return e["data"]
    entry = {"vendor_name": VENDOR, "data": {}}
    entity["nonportable_extensions"].append(entry)
    return entry["data"]


def dataset(doc: dict, name: str) -> dict:
    return next(d for d in doc["datasets"] if d["name"] == name)


def field(doc: dict, ds: str, name: str) -> dict:
    return next(f for f in dataset(doc, ds)["fields"] if f["name"] == name)


def metric(doc: dict, ds: str, name: str) -> dict:
    return next(m for m in dataset(doc, ds)["metrics"] if m["name"] == name)


def tenant(doc: dict) -> dict:
    return ext_data(doc)["tenant"]


def views(doc: dict) -> list[dict]:
    return ext_data(doc)["views"]


def dim_ext(doc: dict, ds: str, name: str) -> dict:
    return ext_data(field(doc, ds, name)).setdefault("dimension", {})
