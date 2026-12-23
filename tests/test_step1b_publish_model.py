"""Step 1b: scripts/publish_model.py (load, then publish; client-neutral).

Synthetic fixtures only. The warehouse is a fixture Postgres database (via an injected runner
factory) and no remote warehouse is ever contacted. Publishing goes to the throw-away test
database (`pb_db`)."""
from __future__ import annotations

import json
import shutil
import uuid

import pytest
import yaml

from phase_b import config
from phase_b.db import connect, migrate
from phase_b.s1.runner import ReadOnlyRunner
from scripts import publish_model
from scripts.run_proofs import ROOT

TENANT = "tenant_pm"


# ---------- helpers ----------
class SpyRunner(ReadOnlyRunner):
    """ReadOnlyRunner that remembers the timeout of every call."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.call_timeouts: list[int | None] = []

    def run(self, sql, params=None, *, budget=None, timeout_seconds=None):
        self.call_timeouts.append(timeout_seconds)
        return super().run(sql, params, budget=budget, timeout_seconds=timeout_seconds)


@pytest.fixture
def out_dir():
    d = ROOT / "logs" / f"_t_publish_model_{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def alpha(fixture_alpha):
    from tests.conftest import FIXTURES
    return fixture_alpha, FIXTURES / "alpha" / "model.yaml"


@pytest.fixture
def clean_tenant(admin_conn):
    admin_conn.execute("DELETE FROM phase_b.model_versions WHERE tenant_id = %s", (TENANT,))
    yield TENANT
    admin_conn.execute("DELETE FROM phase_b.model_versions WHERE tenant_id = %s", (TENANT,))


def _count(admin_conn) -> int:
    return admin_conn.execute("SELECT count(*) FROM phase_b.model_versions WHERE tenant_id = %s",
                              (TENANT,)).fetchone()[0]


def _args(model, out, dbname, *, budget=500, timeout=30, sampling="off", extra=()):
    return ["--model", str(model), "--tenant", TENANT, "--prefix", "XX", "--dbname", dbname,
            "--budget", str(budget), "--timeout", str(timeout), "--sampling", sampling,
            "--out", str(out), *extra]


def _factory(dsn, made):
    def factory(args):
        r = SpyRunner(dsn, budget=args.budget, timeout_seconds=args.timeout)
        made.append(r)
        return r
    return factory


# ---------- a passing load publishes ----------
def test_a_passing_load_publishes_version_1(alpha, pb_db, admin_conn, clean_tenant, out_dir, capsys):
    dsn, model = alpha
    made: list = []
    out = out_dir / "o.json"
    code = publish_model.main(_args(model, out, pb_db), runner_factory=_factory(dsn, made))
    assert code == 0
    assert _count(admin_conn) == 1
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["ok"] is True and res["published_version"] == 1 and res["refusal_code"] is None
    assert res["elapsed_seconds"] >= 0
    kinds = {s["kind"] for s in res["statements"]}
    assert {"type_probe", "members", "grain_repeats"} <= kinds
    assert kinds <= {"type_probe", "members", "grain_repeats", "grain_null", "measure"}
    assert all({"seq", "kind", "ms", "ok", "error_code", "sql"} <= set(s) for s in res["statements"])
    assert [s["seq"] for s in res["statements"]] == list(range(1, len(res["statements"]) + 1))
    assert all(isinstance(s["ms"], int) and s["ok"] is True for s in res["statements"])
    assert res["items"] and {"name", "status", "evidence"} <= set(res["items"][0])
    assert made[0]._conn is None                                  # the runner was closed
    stdout = capsys.readouterr().out
    assert "SELECT" not in stdout.upper() and "FROM" not in stdout.upper()
    assert "published" in stdout and "ok" in stdout


# ---------- a blocked publication says why ----------
def test_a_blocked_publication_prints_its_reasons(alpha, pb_db, admin_conn, clean_tenant, out_dir, capsys):
    """PUB-1: the person who publishes sees the code and the name of every blocker."""
    dsn, model = alpha
    doc = yaml.safe_load(model.read_text(encoding="utf-8"))
    link = doc["relationships"][0]
    link["nonportable_extensions"] = [{"vendor_name": "CEPHEI", "data": {"join_type": "inner"}}]
    draft = out_dir / "model.yaml"
    draft.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    code = publish_model.main(_args(draft, out_dir / "o.json", pb_db), runner_factory=_factory(dsn, []))
    assert code == 1
    assert _count(admin_conn) == 0
    err = capsys.readouterr().err
    assert "publish_blocked" in err and f"join_type_inner_undecided: {link['name']}" in err


# ---------- a refusal publishes nothing ----------
def test_a_refusal_publishes_nothing_and_records_the_evidence(alpha, pb_db, admin_conn,
                                                              clean_tenant, out_dir, capsys):
    dsn, model = alpha
    made: list = []
    out = out_dir / "o.json"
    code = publish_model.main(_args(model, out, pb_db, budget=2), runner_factory=_factory(dsn, made))
    assert code == 0                                              # a refusal is a result
    assert _count(admin_conn) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["ok"] is False and res["refusal_code"] == "loader_budget_exceeded"
    assert res["published_version"] is None and "refusal_detail" in res
    assert len(res["statements"]) == 2 == len(made[0].log)        # nothing sent after the refusal
    assert [s["seq"] for s in res["statements"]] == [1, 2]
    assert made[0]._conn is None
    stdout = capsys.readouterr().out
    assert "loader_budget_exceeded" in stdout and "refused" in stdout
    assert "SELECT" not in stdout.upper()


# ---------- bad input ----------
def test_a_dbname_that_is_not_allowed_exits_2_and_creates_no_runner(alpha, out_dir):
    _, model = alpha
    called: list = []
    for name in ("postgres", "phase_b_test_xyz", "phase_b_test_0123456789", "phase_b_dev2"):
        code = publish_model.main(_args(model, out_dir / "o.json", name),
                                  runner_factory=lambda a: called.append(a))
        assert code == 2
    assert called == []


def test_an_out_path_outside_the_ignored_folders_exits_2(alpha, pb_db, tmp_path):
    _, model = alpha
    called: list = []
    code = publish_model.main(_args(model, tmp_path / "o.json", pb_db),
                              runner_factory=lambda a: called.append(a))
    assert code == 2 and called == [] and not (tmp_path / "o.json").exists()


@pytest.mark.parametrize("bad", [["--budget", "0"], ["--timeout", "0"]])
def test_non_positive_numbers_exit_2(alpha, pb_db, out_dir, bad):
    _, model = alpha
    args = _args(model, out_dir / "o.json", pb_db) + bad            # the last value wins
    assert publish_model.main(args, runner_factory=lambda a: pytest.fail("no runner")) == 2


def test_a_missing_model_file_exits_2(pb_db, out_dir):
    code = publish_model.main(_args(out_dir / "absent.yaml", out_dir / "o.json", pb_db),
                              runner_factory=lambda a: pytest.fail("no runner"))
    assert code == 2


# ---------- the database is prepared before any warehouse statement ----------
def test_a_database_that_cannot_be_prepared_exits_1_before_the_warehouse(
        alpha, pb_db, out_dir, monkeypatch, capsys):
    _, model = alpha
    called: list = []

    def boom(dbname):
        raise RuntimeError("secret-looking text must not be printed")

    monkeypatch.setattr(connect, "connect_app", boom)
    code = publish_model.main(_args(model, out_dir / "o.json", pb_db),
                              runner_factory=lambda a: called.append(a))
    assert code == 1 and called == []
    cap = capsys.readouterr()
    assert "RuntimeError" in cap.out + cap.err and "secret-looking" not in cap.out + cap.err


def test_a_migration_failure_exits_1_before_the_warehouse(alpha, pb_db, out_dir, monkeypatch):
    _, model = alpha
    called: list = []
    monkeypatch.setattr(migrate, "apply", lambda *a: (_ for _ in ()).throw(ValueError("x")))
    code = publish_model.main(_args(model, out_dir / "o.json", pb_db),
                              runner_factory=lambda a: called.append(a))
    assert code == 1 and called == []


# ---------- overrides are in memory; the timeout is capped ----------
def test_the_model_file_is_never_written_and_the_timeout_is_capped(
        alpha, pb_db, admin_conn, clean_tenant, out_dir):
    dsn, model = alpha
    before = model.read_bytes()
    made: list = []
    code = publish_model.main(_args(model, out_dir / "a.json", pb_db, timeout=7),
                              runner_factory=_factory(dsn, made))
    assert code == 0 and model.read_bytes() == before
    seen = {t for t in made[0].call_timeouts}
    assert seen == {7}                                             # min(7, 300)

    made2: list = []
    code = publish_model.main(_args(model, out_dir / "b.json", pb_db, timeout=10_000),
                              runner_factory=_factory(dsn, made2))
    assert code == 0 and model.read_bytes() == before
    assert {t for t in made2[0].call_timeouts} == {config.LIMITS.loader_statement_timeout_seconds}


# ---------- unit: kind inference ----------
@pytest.mark.parametrize("sql,kind", [
    ("SELECT TOP 0 a, b FROM t", "members"),
    ("SELECT a, b FROM t LIMIT 0", "members"),
    ("SELECT COALESCE(SUM(c - 1), 0) FROM (SELECT COUNT(*) c FROM t GROUP BY a) g", "grain_repeats"),
    ("SELECT SUM(CASE WHEN k IS NULL THEN 1 ELSE 0 END) FROM (SELECT a AS k FROM t) s", "grain_null"),
    ("SELECT SUM(x) FROM t", "measure"),
])
def test_kind_of(sql, kind):
    assert publish_model.kind_of(sql) == kind
