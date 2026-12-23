"""The data problems of a client (HON-02, HON-03): read the YAML file, check every record against the served model
and replace the whole list in one transaction. A message holds codes, field names and record numbers, never a
value of the file."""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from phase_b.contracts.beside import DataProblem
from phase_b.db import connect
from phase_b.flow import b1_load
from phase_b.s1 import beside
from phase_b.s1.errors import LoaderRefusal

KEY = "DataProblem"


class Refused(Exception):
    """str(): safe to print."""


def read_file(path: str) -> list[DataProblem]:
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError, ValueError) as e:       # the message could quote the file
        raise Refused(f"the file cannot be read ({type(e).__name__})") from None
    rows = doc.get(KEY) if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise Refused(f"the file needs a list under the key {KEY}")
    out = []
    for i, row in enumerate(rows):
        try:
            out.append(DataProblem.model_validate(row))
        except ValidationError as e:
            fields = sorted({str(err["loc"][0]) if err["loc"] and err["loc"][0] in DataProblem.model_fields
                             else "unknown_field" for err in e.errors()})
            raise Refused(f"record_invalid, record {i + 1}, field {', '.join(fields)}") from None
    return out


def replace(conn, tenant_id: str, records: list[DataProblem]) -> int:
    with connect.tenant_scope(conn, tenant_id):
        version = b1_load.served_version(conn, tenant_id)
        if version is None:
            raise Refused("no_published_model")
        manifest = conn.execute("SELECT manifest FROM phase_b.model_versions WHERE tenant_id = %s AND version = %s",
                                (tenant_id, version)).fetchone()[0]
        try:
            beside.check({k: v for k, v in manifest.items() if not k.startswith("_")}, records)
        except LoaderRefusal as e:
            detail = e.detail or {}
            raise Refused(f"{e.code}, record {detail.get('index', 0) + 1}, field {detail.get('field')}") from None
        conn.execute("DELETE FROM phase_b.data_problems WHERE tenant_id = %s", (tenant_id,))
        columns = list(DataProblem.model_fields)
        for r in records:
            conn.execute(
                f"INSERT INTO phase_b.data_problems (tenant_id, {', '.join(columns)}) "
                f"VALUES ({', '.join(['%s'] * (len(columns) + 1))})",
                (tenant_id, *(getattr(r, c) for c in columns)))
    return len(records)
