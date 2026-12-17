"""Ossie validation (spec 4.1) and the mapping of CEPHEI data into an Ossie document.

The vendored schema (`vendor/ossie-schema.json`, commit 58d5494, version 0.3.0.dev0) has
`additionalProperties: false` everywhere, so nothing CEPHEI-specific can sit beside Ossie keys.

Mapping (a tenant model file is ONE Ossie document):
- Ossie holds: `version`, `name`, `datasets[]` (name, `source: {kind: table, identifier: [...]}`,
  `fields[]`, dataset-scoped `metrics[]`), `relationships[]` (from/to/from_columns/to_columns/
  cardinality), and the generic `nonportable_extensions: [{vendor_name, data}]` (data = any object).
- All CEPHEI data lives ONLY in `nonportable_extensions` entries with `vendor_name: CEPHEI`.
- Model level: `data = {"tenant": TenantExt, "views": [ViewSpec]}`. Ossie has no views, so a
  ViewSpec = name + member lists ("<dataset>.<name>" ids: datasets, measures, dimensions,
  time_dimensions) + `ext: ViewExt`.
- Dataset level: `data = DatasetExt` (incl. `ident`, `grain_keys`).
- Field level: `data = {"field": FieldExt, "dimension": DimensionExt, "time_dimension": TimeDimExt}`
  (each key optional). A dimension is an Ossie field with a `dimension` object; a time dimension
  also has `dimension.is_time: true`.
- Metric level (a measure = an Ossie dataset-scoped metric): `data = MeasureExt`.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

OSSIE_VERSION = "0.3.0.dev0"
SCHEMA_PATH = Path(__file__).parent / "vendor" / "ossie-schema.json"
VENDOR_NAME = "CEPHEI"


class OssieInvalid(Exception):
    """Code: `ossie_version_mismatch` or `ossie_schema_invalid`."""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


@lru_cache(maxsize=1)
def load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def validate_ossie(doc: dict) -> None:
    """Raise OssieInvalid when `doc` is not a valid Ossie 0.3.0.dev0 document."""
    if not isinstance(doc, dict):
        raise OssieInvalid("ossie_schema_invalid", "the document is not a mapping")
    if "version" in doc and doc["version"] != OSSIE_VERSION:
        raise OssieInvalid("ossie_version_mismatch",
                           f"expected {OSSIE_VERSION!r}, got {doc['version']!r}")
    errors = sorted(Draft202012Validator(load_schema()).iter_errors(doc),
                    key=lambda e: [str(p) for p in e.path])
    if errors:
        e = errors[0]
        where = "/".join(str(p) for p in e.absolute_path) or "(root)"
        raise OssieInvalid("ossie_schema_invalid", f"{where}: {e.message[:200]}")
