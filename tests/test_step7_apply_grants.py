"""Step 7 prep: apply_grant_values fills placeholder grant values from one values file (synthetic model)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from scripts import apply_grant_values as ag


def _grant(role, token):
    return {"role": role, "dataset": {"parts": ["s", "t"]}, "column": "c", "op": "in",
            "value_source": "literal", "values": [token]}


def _model(tmp_path: Path, deny_token="TODO_C") -> Path:
    base = yaml.safe_load((Path(__file__).parent / "fixtures" / "alpha" / "model.yaml").read_text(encoding="utf-8"))
    base["nonportable_extensions"] = [{"vendor_name": "X", "data": {"tenant": {
        "roles": [{"name": "r1", "access_scope": "grants",
                   "deny_rules": [_grant("r1", deny_token)]}],
        "row_grants": [_grant("r1", "TODO_A"), _grant("r1", "TODO_A"), _grant("r2", "TODO_B")]}}}]
    d = tmp_path / "tenants" / "syn"
    d.mkdir(parents=True)
    p = d / "model.yaml"
    p.write_text(yaml.safe_dump(base), encoding="utf-8")
    return p


def _values(tmp_path, **kw):
    p = tmp_path / "values.yaml"
    p.write_text(yaml.safe_dump(kw), encoding="utf-8")
    return p


def _tenant(path):
    m = yaml.safe_load(path.read_text(encoding="utf-8"))
    return m["nonportable_extensions"][0]["data"]["tenant"]


def test_replaces_row_grants_and_deny_rules(tmp_path):
    m = _model(tmp_path)
    v = _values(tmp_path, TODO_A=["a1", "a2"], TODO_B=["b1"], TODO_C=["c1"])
    counts = ag.apply(m, v, allow_test_path=True)
    t = _tenant(m)
    assert [g["values"] for g in t["row_grants"]] == [["a1", "a2"], ["a1", "a2"], ["b1"]]
    assert t["roles"][0]["deny_rules"][0]["values"] == ["c1"]
    assert counts == {"placeholders": 3, "grants_updated": 4}


def test_unknown_placeholder_refused_and_nothing_written(tmp_path):
    m = _model(tmp_path)
    before = m.read_text(encoding="utf-8")
    v = _values(tmp_path, TODO_A=["a"], TODO_B=["b"], TODO_C=["c"], TODO_NOPE=["x"])
    with pytest.raises(ag.GrantValuesError, match="unused"):
        ag.apply(m, v, allow_test_path=True)
    assert m.read_text(encoding="utf-8") == before


def test_leftover_placeholder_refused(tmp_path):
    m = _model(tmp_path)
    v = _values(tmp_path, TODO_A=["a"], TODO_B=["b"])
    with pytest.raises(ag.GrantValuesError, match="left over"):
        ag.apply(m, v, allow_test_path=True)


def test_empty_list_refused(tmp_path):
    m = _model(tmp_path)
    v = _values(tmp_path, TODO_A=[], TODO_B=["b"], TODO_C=["c"])
    with pytest.raises(ag.GrantValuesError, match="empty"):
        ag.apply(m, v, allow_test_path=True)


def test_refuses_path_outside_tenants(tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    m = other / "model.yaml"
    shutil.copy(_model(tmp_path), m)
    v = _values(tmp_path, TODO_A=["a"], TODO_B=["b"], TODO_C=["c"])
    with pytest.raises(ag.GrantValuesError, match="tenants"):
        ag.apply(m, v)


def test_cli_prints_only_counts(tmp_path, capsys):
    m = _model(tmp_path)
    v = _values(tmp_path, TODO_A=["secret_a"], TODO_B=["b"], TODO_C=["c"])
    rc = ag.main(["--model", str(m), "--values", str(v), "--allow-test-path"])
    out = capsys.readouterr().out
    assert rc == 0 and "secret_a" not in out and "3" in out


_TEXT = """# top comment
version: 1
nonportable_extensions:
- vendor_name: X   # keep me
  data:
    tenant:
      zeta: 1
      alpha: 2
      roles:
      - name: r1
        deny_rules:
        - role: r1
          dataset: {parts: [s, t]}
          column: c
          op: in
          value_source: literal
          values:
          - TODO_C   # placeholder
      row_grants:
      - role: r1
        dataset:
          parts:
          - s
          - t
        column: c
        op: in
        value_source: literal
        values:
        - TODO_A
      # between comment
      - role: r2
        dataset:
          parts:
          - s
          - t
        column: d
        op: in
        value_source: literal
        values:
        - "TODO_B"
"""


def test_text_outside_replaced_values_is_byte_identical(tmp_path):
    d = tmp_path / "tenants" / "syn"
    d.mkdir(parents=True)
    m = d / "model.yaml"
    m.write_text(_TEXT, encoding="utf-8", newline="")
    v = _values(tmp_path, TODO_A=["a1", "a2"], TODO_B=["b1"], TODO_C=["c1"])
    ag.apply(m, v, allow_test_path=True)
    expected = (_TEXT.replace("- TODO_C   # placeholder", '- "c1"   # placeholder')
                .replace("- TODO_A\n", '- "a1"\n        - "a2"\n')
                .replace('- "TODO_B"', '- "b1"'))
    assert m.read_text(encoding="utf-8") == expected
    t = _tenant(m)
    assert t["row_grants"][0]["values"] == ["a1", "a2"] and t["roles"][0]["deny_rules"][0]["values"] == ["c1"]
