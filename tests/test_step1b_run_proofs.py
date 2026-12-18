"""Step 1b: the generic proof runner (scripts/run_proofs.py). Synthetic; no network.

The last test checks any proof files under `tenants/*/proofs/`; it is skipped on any
machine without them, so the repo stays client-neutral."""
from __future__ import annotations

import datetime
import decimal
import json
import re
from pathlib import Path

import pytest
import sqlglot

from phase_b.config import LIMITS
from phase_b.s1.errors import ReadOnlyViolation
from phase_b.s1.runner import LoaderBudgetExceeded, assert_single_select
from scripts import run_proofs
from scripts.run_proofs import Block, check_out_path, parse_blocks, run_blocks

ROOT = Path(run_proofs.__file__).resolve().parent.parent
SENTINEL = "SENTINEL_ROW_VALUE_zz91"

TEXT = """\
-- id: A-01
-- claim: rows exist
-- items: S1-01, C-02
SELECT COUNT(*) AS n
FROM dbo.t1;

-- comment between blocks is ignored when not a header
-- id: A-02
-- claim: two lines of sql
-- items: X-9
-- a note inside the block
SELECT TOP 200 a,
       COUNT(*) AS n
FROM dbo.t2
GROUP BY a
ORDER BY n DESC;
"""


# ---------- parsing ----------
def test_parse_blocks_ids_claims_items_sql():
    blocks = parse_blocks(TEXT)
    assert [b.id for b in blocks] == ["A-01", "A-02"]
    assert blocks[0].claim == "rows exist"
    assert blocks[0].items == ["S1-01", "C-02"]
    assert blocks[0].sql == "SELECT COUNT(*) AS n\nFROM dbo.t1"
    assert blocks[1].items == ["X-9"]
    assert "a note inside" not in blocks[1].sql
    assert blocks[1].sql.startswith("SELECT TOP 200 a,") and "ORDER BY n DESC" in blocks[1].sql
    assert not blocks[1].sql.rstrip().endswith(";")


def test_parse_blocks_duplicate_id_refused():
    with pytest.raises(ValueError, match="duplicate"):
        parse_blocks("-- id: A\nSELECT 1\n-- id: A\nSELECT 2\n")


def test_parse_blocks_text_before_first_header_is_not_a_block():
    assert parse_blocks("SELECT 1;\n") == []


# ---------- the run ----------
class FakeRunner:
    def __init__(self, rows=None, fail_on=(), budget=None):
        self.rows, self.fail_on, self.budget = rows, set(fail_on), budget
        self.sql_seen: list[str] = []
        self.timeouts: list[int | None] = []
        self.closed = False

    def run_described(self, sql, params=None, *, budget=None, timeout_seconds=None):
        if self.budget is not None and len(self.sql_seen) >= self.budget:
            raise LoaderBudgetExceeded({"budget": self.budget})
        self.sql_seen.append(sql)
        self.timeouts.append(timeout_seconds)
        if any(tag in sql for tag in self.fail_on):
            raise ReadOnlyViolation("statement_timeout", {"seconds": 1, "sqlstate": "HYT00"})
        return (self.rows if self.rows is not None else [(1,)]), ["c"]

    def close(self):
        self.closed = True


def _b(i, sql, claim="c", items=("i",)):
    return Block(id=i, claim=claim, items=list(items), sql=sql)


def test_non_select_block_is_refused_not_run_and_recorded():
    r = FakeRunner()
    out = run_blocks([_b("W-1", "DELETE FROM dbo.t"), _b("W-2", "SELECT 1 AS x; SELECT 2 AS y"),
                      _b("OK", "SELECT 1 AS x")], r, timeout_seconds=7)
    assert [o["ok"] for o in out] == [False, False, True]
    assert out[0]["error_code"] == "not_read_only" and out[1]["error_code"] == "not_read_only"
    assert r.sql_seen == ["SELECT 1 AS x"]          # only the SELECT reached the runner


def test_failing_block_does_not_stop_the_run():
    r = FakeRunner(fail_on=("BOOM",))
    out = run_blocks([_b("1", "SELECT 1 AS BOOM"), _b("2", "SELECT 2 AS x")], r, timeout_seconds=7)
    assert out[0]["ok"] is False and out[0]["error_code"] == "statement_timeout"
    assert out[0]["error_sqlstate"] == "HYT00" and out[0]["rows"] == []
    assert out[1]["ok"] is True and out[1]["rows"] == [[1]]


def test_unexpected_exception_is_recorded_without_message():
    class Boom(FakeRunner):
        def run_described(self, *a, **k):
            raise RuntimeError("password=hunter2 host=secret.example")
    out = run_blocks([_b("1", "SELECT 1 AS x")], Boom(), timeout_seconds=7)
    blob = json.dumps(out)
    assert out[0]["ok"] is False and "hunter2" not in blob and "secret.example" not in blob
    assert out[0]["error_code"] == "RuntimeError"


def test_result_record_shape_and_json_safe_values():
    rows = [(decimal.Decimal("12"), decimal.Decimal("1.50"), datetime.date(2026, 4, 1),
             datetime.datetime(2026, 4, 1, 5, 6), None, b"\x01", float("nan"), "x")]
    out = run_blocks([_b("S", "SELECT 1 AS x", claim="cl", items=("a", "b"))],
                     FakeRunner(rows=rows), timeout_seconds=7)
    rec = out[0]
    assert set(rec) == {"id", "claim", "items", "ok", "rows", "columns", "error_code",
                        "error_sqlstate", "ms"}
    assert rec["columns"] == ["c"] and rec["items"] == ["a", "b"] and rec["ms"] >= 0
    json.dumps(rec, allow_nan=False)                # must not raise
    assert rec["rows"][0][:3] == [12, 1.5, "2026-04-01"]


def test_the_per_query_timeout_is_passed_on():
    r = FakeRunner()
    run_blocks([_b("1", "SELECT 1 AS x")], r, timeout_seconds=41)
    assert r.timeouts == [41]


def test_budget_exhausted_is_recorded_and_run_continues():
    r = FakeRunner(budget=2)
    out = run_blocks([_b(str(i), "SELECT 1 AS x") for i in range(4)], r, timeout_seconds=7)
    assert [o["ok"] for o in out] == [True, True, False, False]
    assert out[2]["error_code"] == "loader_budget_exceeded"


# ---------- --out refusal ----------
@pytest.mark.parametrize("rel", ["tenants/t1/out/a.jsonl", "logs/a.jsonl", "exports/x/a.jsonl"])
def test_out_path_under_ignored_folders_is_accepted(rel):
    assert check_out_path(ROOT / rel, root=ROOT) == (ROOT / rel).resolve()


@pytest.mark.parametrize("rel", ["a.jsonl", "docs/a.jsonl", "scripts/a.jsonl", "tests/a.jsonl",
                                 "tenants/../a.jsonl", "tenants_x/a.jsonl", "../a.jsonl"])
def test_out_path_elsewhere_is_refused(rel):
    with pytest.raises(ValueError, match="git-ignored"):
        check_out_path(ROOT / rel, root=ROOT)


def test_out_path_absolute_outside_repo_is_refused(tmp_path):
    with pytest.raises(ValueError, match="git-ignored"):
        check_out_path(tmp_path / "a.jsonl", root=ROOT)


# ---------- main ----------
ENV = {"TST_FABRIC_HOST": "warehouse.example.test", "TST_FABRIC_DATABASE": "db1",
       "TST_FABRIC_USER": "reader@example.test", "TST_FABRIC_PASSWORD": "pw-VALUE-1"}


def _sql_file(tmp_path, text=TEXT):
    p = tmp_path / "q.sql"
    p.write_text(text, encoding="utf-8")
    return p


def test_main_refuses_bad_out_before_building_a_runner(tmp_path, capsys):
    called = []
    code = run_proofs.main(["--prefix", "TST", "--sql", str(_sql_file(tmp_path)),
                            "--out", str(tmp_path / "o.jsonl")], env=ENV,
                           runner_factory=lambda *a, **k: called.append(1))
    assert code == 2 and not called and not (tmp_path / "o.jsonl").exists()
    assert "git-ignored" in capsys.readouterr().err


def test_main_missing_settings_names_only_names(tmp_path, capsys):
    out = ROOT / "logs" / "_t_run_proofs_missing.jsonl"
    code = run_proofs.main(["--prefix", "TST", "--sql", str(_sql_file(tmp_path)),
                            "--out", str(out)], env={},
                           runner_factory=lambda *a, **k: pytest.fail("no runner expected"))
    err = capsys.readouterr().err
    assert code == 1 and "TST_FABRIC_HOST" in err and not out.exists()


def test_main_stdout_has_summary_but_never_row_values(tmp_path, capsys):
    out = ROOT / "logs" / "_t_run_proofs_out.jsonl"
    seen = {}

    def factory(settings, budget, timeout_seconds):
        seen.update(budget=budget, timeout=timeout_seconds)
        return FakeRunner(rows=[(SENTINEL, 5)], fail_on=("t2",))
    try:
        code = run_proofs.main(["--prefix", "TST", "--sql", str(_sql_file(tmp_path)),
                                "--out", str(out)], env=ENV, runner_factory=factory)
        shown = capsys.readouterr()
        assert code == 0
        assert SENTINEL not in shown.out and SENTINEL not in shown.err
        assert "pw-VALUE-1" not in shown.out + shown.err
        assert "A-01" in shown.out and "A-02" in shown.out and "statement_timeout" in shown.out
        lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
        assert [x["id"] for x in lines] == ["A-01", "A-02"]
        assert lines[0]["rows"] == [[SENTINEL, 5]]          # values only in the file
        assert lines[1]["ok"] is False
        # the budget and the timeout come from phase_b/config.py
        assert seen == {"budget": LIMITS.proof_total_statements,
                        "timeout": LIMITS.proof_query_timeout_seconds}
    finally:
        out.unlink(missing_ok=True)


def test_main_closes_the_runner(tmp_path):
    out = ROOT / "logs" / "_t_run_proofs_close.jsonl"
    r = FakeRunner()
    try:
        run_proofs.main(["--prefix", "TST", "--sql", str(_sql_file(tmp_path)),
                         "--out", str(out)], env=ENV, runner_factory=lambda *a, **k: r)
    finally:
        out.unlink(missing_ok=True)
    assert r.closed


def test_no_magic_numbers_in_the_script():
    src = Path(run_proofs.__file__).read_text(encoding="utf-8")
    assert not re.search(r"timeout\w*\s*=\s*\d", src)


# ---------- the real runner gives columns ----------
def test_fabric_runner_run_described_returns_rows_and_columns(monkeypatch):
    from phase_b.s1 import fabric_runner
    from phase_b.s1.fabric_runner import FabricReadOnlyRunner, fabric_settings

    class Cur:
        description = (("n", int, None, None, None, None, None), ("d", str, None, None, None, None, None))
        def execute(self, sql, *p): pass
        def fetchall(self): return [(1, "a")]
        def close(self): pass

    class Conn:
        timeout = 0
        def cursor(self): return Cur()
        def close(self): pass

    monkeypatch.setattr(fabric_runner.pyodbc, "connect", lambda *a, **k: Conn())
    r = FabricReadOnlyRunner(fabric_settings("TST", env=ENV), budget=2)
    assert r.run_described("SELECT 1 AS n, 'a' AS d") == ([(1, "a")], ["n", "d"])
    with pytest.raises(ReadOnlyViolation):
        r.run_described("DELETE FROM dbo.t")


# ---------- tenant proof files (skipped when none exist) ----------
PROOF_FILES = sorted(ROOT.glob("tenants/*/proofs/*.sql"))
PERSONAL = re.compile(r"(?i)\b(e-?mail|phone|mobile|address|username|first_?name|last_?name)\b")


@pytest.mark.skipif(not PROOF_FILES, reason="no tenant proof files here")
def test_client_proof_files_are_single_selects_in_tsql():
    for f in PROOF_FILES:
        blocks = parse_blocks(f.read_text(encoding="utf-8"))
        assert blocks, f.name
        for b in blocks:
            where = f"{f.name}:{b.id}"
            assert b.claim and b.items, where
            assert_single_select(b.sql, dialect="tsql")
            assert len([t for t in sqlglot.parse(b.sql, read="tsql") if t is not None]) == 1, where
            assert not re.search(r"(?i)select\s+(top\s+\d+\s+)?\*", b.sql), where
            assert not re.search(r"(?i)\blimit\s+\d", b.sql), where
            assert not PERSONAL.search(b.sql), where
