"""Task 2, confirmed numbers: storing and checking (CNF-1 to CNF-9) and the gate (PUG-1 to PUG-7). Real store database
and published F-beta models; a fake runner stands in for the engine, except in the last test. Synthetic names only.
PUG-7 ("the rule which version is served is in one place, b1_load") has no test of its own: it is a fact about the
code, not a behaviour; every "which version is served" assertion below goes through b1_load."""
from __future__ import annotations

import json
import logging
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
import yaml

from phase_b import cli
from phase_b.contracts.s1_ext import MeasureExt
from phase_b.db import connect
from phase_b.flow import b1_load
from phase_b.offline import replay
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.step3b_common import ref
from tests.test_items2_runner import (CH, MD, ME, MG, beta_doc, beta_fx, changed_doc, cube_world, engine_runner,
                                      load as load_version)

REPO = Path(__file__).resolve().parents[1]
SECRET = Decimal("918273.64")                  # a value that nothing else contains
NO_NUMBERS = "no confirmed numbers: nothing was checked"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", "test-only-audit-hmac-key-placeholder")


def _confirmed():
    from phase_b.offline import confirmed
    return confirmed


def number(**over):
    from phase_b.contracts.beside import ConfirmedNumber
    return ConfirmedNumber(**{**record(), **over})


def record(**over) -> dict:
    return {"measure": MD, "start": "2024-01-01", "end": "2024-04-01", "filters": [], "value": "200",
            "tolerance_pct": 5, "data_cutoff": "2024-04-15", "source": "synthetic report",
            "confirmed_by": "synthetic owner", **over}


class Fake:
    """run(...) -> {"columns", "rows"}; `value(version, ir)` gives the number, None, "no_rows" or raises."""

    def __init__(self, value=200.0):
        self.value, self.calls = value, []

    def run(self, *, tenant_id, model_version, payload, as_of_date):
        stored = payload["plan"]
        plan = stored["query_plans"][0]
        self.calls.append((model_version, as_of_date, plan, stored["route"]))
        v = self.value(model_version, plan) if callable(self.value) else self.value
        return {"columns": plan["measures"], "rows": [] if v == "no_rows" else [[v]]}


@pytest.fixture
def beta(pb_db, fixture_beta):
    """A new client: load() stores its next model version."""
    tenant = f"t2c_{uuid.uuid4().hex[:10]}"

    class Client:
        id, dsn, db = tenant, fixture_beta, pb_db

        def load(self, doc=None):
            return w4.publish_doc(beta_fx(fixture_beta), pb_db, doc or beta_doc(fixture_beta), tenant=tenant).version

        def served(self):
            conn = connect.connect_app(pb_db)
            try:
                return b1_load.load(conn, w4.user(tenant, "role_b2")).model_version
            except b1_load.LoadRefused as e:
                return e.reason
            finally:
                conn.close()

    return Client()


def rows(conn, table, tenant, columns="to_jsonb(x)::text"):
    return conn.execute(f"SELECT {columns} FROM phase_b.{table} x WHERE tenant_id = %s ORDER BY created_at",
                        (tenant,)).fetchall()


def check(conn, client, version=1, runner=None):
    return _confirmed().check(conn, client.id, version, runner or Fake())


def add(conn, client, **over):
    return _confirmed().store(conn, client.id, number(**over))


def pass_replay(conn, client, from_v=1, to_v=2):
    class NoRunner:
        def run(self, **kw):
            raise AssertionError("no approved question expected")
    done = replay.replay(conn, client.id, from_v, to_v, NoRunner(), default_as_of=date(2024, 4, 15), profile="t",
                         allow_empty=True, reason="synthetic: no approved questions", actor="test-owner")
    assert done.status == "passed"


def blocked(conn, client, from_v, to_v, override=None):
    with pytest.raises(replay.PublishBlocked):
        replay.publish(conn, client.id, from_v, to_v, override=override)


# ---------------------------------------------------------------- CNF-1 store and retire
def test_cnf1_store_keeps_numbers_and_retire_stops_one_without_deleting(beta, admin_conn):
    """CNF-1, CNF-4: each number has its own id; a retired number stays in the table and is not checked."""
    beta.load()
    one, two = add(admin_conn, beta), add(admin_conn, beta, measure=ME)
    assert one != two
    _confirmed().retire(admin_conn, beta.id, one)
    stored = {r[0]: r[1:] for r in rows(admin_conn, "confirmed_numbers", beta.id, "number_id, status, retired_at")}
    assert set(stored) == {one, two}
    assert stored[one][1] is not None and stored[two][1] is None and stored[one][0] != stored[two][0]
    assert [r.number_id for r in check(admin_conn, beta).results] == [two]


def test_cnf1_a_period_that_is_not_finished_at_the_data_cutoff_is_refused(beta, admin_conn):
    """CNF-1, CHK-21, CNF-3: period_not_closed; nothing is stored and the text has no value. The cutoff is the last
    complete day: `end` (exclusive) may be one day after it, not two."""
    confirmed = _confirmed()
    from phase_b.contracts.beside import ConfirmedNumber  # noqa: F401 - import outside the raises block
    with pytest.raises(Exception, match="period_not_closed") as e:
        confirmed.store(admin_conn, beta.id, number(end="2024-04-02", data_cutoff="2024-03-31", value=SECRET))
    assert "918273" not in str(e.value)
    assert rows(admin_conn, "confirmed_numbers", beta.id) == []
    assert confirmed.store(admin_conn, beta.id, number(end="2024-04-01", data_cutoff="2024-03-31"))


def test_cnf1_the_period_is_checked_by_check_period(beta, admin_conn, monkeypatch):
    """CNF-1: the rule is the one of phase_b.s1.beside, not a copy: what it refuses is not stored."""
    confirmed = _confirmed()
    seen = []

    class Refused(Exception):
        pass

    def refuse(rec):
        seen.append(rec)
        raise Refused("period_not_closed")
    monkeypatch.setattr("phase_b.s1.beside.check_period", refuse)
    monkeypatch.setattr(confirmed, "check_period", refuse, raising=False)
    with pytest.raises(Refused):
        confirmed.store(admin_conn, beta.id, number())
    assert len(seen) == 1 and rows(admin_conn, "confirmed_numbers", beta.id) == []


def test_cnf1_cnf5_the_value_stays_an_exact_decimal(beta, admin_conn):
    """CNF-1: a value with more digits than a float can hold is stored and given back exactly."""
    exact = Decimal("12345678901234567.89")
    assert Decimal(float(exact)) != exact
    beta.load()
    add(admin_conn, beta, value=exact, tolerance_pct=0)
    [result] = check(admin_conn, beta, runner=Fake(float(exact))).results
    assert isinstance(result.expected, Decimal) and result.expected == exact
    assert str(exact) in json.dumps(rows(admin_conn, "confirmed_numbers", beta.id, "record::text"))


# ---------------------------------------------------------------- CNF-2 the tables
def test_cnf2_the_runtime_role_reads_two_columns_and_writes_nothing(beta, admin_conn, app_conn):
    """CNF-2: tenant_id and created_at of confirmed_numbers only; no record, no write, no other client."""
    beta.load()
    add(admin_conn, beta, value=SECRET)
    check(admin_conn, beta)
    query = "SELECT tenant_id, created_at FROM phase_b.confirmed_numbers"
    with connect.tenant_scope(app_conn, beta.id):
        assert [r[0] for r in app_conn.execute(query).fetchall()] == [beta.id]
    with connect.tenant_scope(app_conn, "t2c_other"):
        assert app_conn.execute(query).fetchall() == []
    for stmt in ("SELECT record FROM phase_b.confirmed_numbers", "SELECT * FROM phase_b.confirmed_numbers",
                 "SELECT number_id FROM phase_b.confirmed_numbers", "SELECT results FROM phase_b.confirmed_runs",
                 "INSERT INTO phase_b.confirmed_numbers (tenant_id, number_id) VALUES ('x', 'y')",
                 "UPDATE phase_b.confirmed_numbers SET status = 'retired'",
                 "DELETE FROM phase_b.confirmed_numbers",
                 "INSERT INTO phase_b.confirmed_runs (tenant_id, run_id) VALUES ('x', 'y')",
                 "UPDATE phase_b.confirmed_runs SET status = 'passed'"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connect.tenant_scope(app_conn, beta.id):
                app_conn.execute(stmt)


def test_cnf2_both_tables_force_row_security_and_delete_a_client_removes_them(beta, admin_conn):
    """CNF-2: forced row security; "delete a client" removes numbers and runs."""
    from phase_b.admin import delete_tenant as dt
    beta.load()
    add(admin_conn, beta)
    check(admin_conn, beta)
    for table in ("confirmed_numbers", "confirmed_runs"):
        assert admin_conn.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass",
                                  (f"phase_b.{table}",)).fetchone() == (True, True)
    done = dt.delete_tenant(admin_conn, beta.id, langfuse_delete=lambda t: None)
    assert done["deleted"]["phase_b.confirmed_numbers"] == 1 and done["deleted"]["phase_b.confirmed_runs"] == 1


# ---------------------------------------------------------------- CNF-4 to CNF-7 the check
def test_cnf4_each_number_runs_on_that_version_for_its_exact_period_at_its_cutoff(beta, admin_conn):
    """CNF-4, CNF-5, CNF-8: the plan of the runner and the fields of a result."""
    beta.load(), beta.load()
    nid = add(admin_conn, beta, filters=[{"member": CH, "op": "eq", "values": ["chan_1"]}])
    add(admin_conn, beta, start="2023-10-01", end="2024-01-01", data_cutoff="2024-02-01")
    runner = Fake()
    done = check(admin_conn, beta, 2, runner)
    assert done.run_id and done.status == "passed" and len(done.results) == 2
    calls = {c[1]: c for c in runner.calls}
    version, as_of, plan, route = calls[date(2024, 4, 15)]
    assert (version, route, plan["view"], plan["measures"], plan["dimensions"]) == (2, "data", "view_b", [MD], [])
    assert (plan["time"]["kind"], plan["time"]["start"], plan["time"]["end"]) == ("absolute", "2024-01-01",
                                                                                  "2024-04-01")
    assert plan["time"]["time_dim"] in (None, "flows_b.date_b")          # the main date of the area
    assert [(f["member"], f["op"], f["values"]) for f in plan["filters"]] == [(CH, "eq", ["chan_1"])]
    assert plan["compare"] is None and calls[date(2024, 2, 1)][2]["time"]["start"] == "2023-10-01"
    got = next(r for r in done.results if r.number_id == nid)
    assert (got.measure, str(got.start), str(got.end), str(got.data_cutoff), got.status) == \
        (MD, "2024-01-01", "2024-04-01", "2024-04-15", "ok")
    assert float(got.expected) == 200.0 and float(got.found) == 200.0


@pytest.mark.parametrize("expected, tolerance, found, status", [
    (200.0, 5, 210.0, "ok"), (200.0, 5, 190.0, "ok"), (200.0, 5, 210.001, "wrong"), (200.0, 5, 189.999, "wrong"),
    (-200.0, 5, -210.0, "ok"), (-200.0, 5, -190.0, "ok"), (-200.0, 5, -210.001, "wrong"),
    (-200.0, 5, -189.999, "wrong"), (-200.0, 5, 200.0, "wrong"),
    (0.0, 5, 0.0, "ok"), (0.0, 5, 0.001, "wrong"),
    (SECRET, 0, float(SECRET) + 1e-10, "ok"), (SECRET, 0, float(SECRET) + 0.01, "wrong"),
    (200.0, 5, None, "wrong"), (200.0, 5, "no_rows", "wrong"), (0.0, 5, None, "wrong"), (0.0, 5, "no_rows", "wrong")])
def test_cnf5_cnf6_inside_or_outside_the_allowed_difference(beta, admin_conn, expected, tolerance, found, status):
    """CNF-5, CNF-6, CNF-7: |found - expected| <= |expected| * tolerance / 100, the limit inside; no data is wrong."""
    beta.load()
    add(admin_conn, beta, value=str(expected), tolerance_pct=tolerance)
    done = check(admin_conn, beta, runner=Fake(found))
    assert [r.status for r in done.results] == [status]
    assert done.status == ("passed" if status == "ok" else "blocked")


def test_cnf6_a_refused_number_does_not_stop_the_others(beta, admin_conn):
    """CNF-6, CNF-7: not_run with the code of the runner; the other numbers are still calculated."""
    beta.load()
    confirmed = _confirmed()
    from phase_b.offline.engine_runner import PlanRunRefused

    def value(version, plan):
        if plan["measures"] == [ME]:
            raise PlanRunRefused("load_window")
        return 200.0
    ids = [add(admin_conn, beta, measure=m) for m in (MD, ME, MD)]
    done = confirmed.check(admin_conn, beta.id, 1, Fake(value))
    got = {r.number_id: (r.status, r.code, r.found) for r in done.results}
    assert done.status == "blocked" and got[ids[1]] == ("not_run", "load_window", None)
    assert got[ids[0]][0] == got[ids[2]][0] == "ok"


@pytest.mark.parametrize("retire_it", [False, True], ids=["none", "all_retired"])
def test_cnf7_nothing_checked_without_an_active_number(beta, admin_conn, retire_it):
    """CNF-7: nothing_checked, the runner is not called, the run is stored."""
    beta.load()
    confirmed, runner = _confirmed(), Fake()
    if retire_it:
        confirmed.retire(admin_conn, beta.id, add(admin_conn, beta))
    done = confirmed.check(admin_conn, beta.id, 1, runner)
    assert (done.status, done.results, runner.calls) == ("nothing_checked", [], [])
    assert rows(admin_conn, "confirmed_runs", beta.id, "status, model_version") == [("nothing_checked", 1)]


def test_cnf7_the_run_is_stored(beta, admin_conn):
    """CNF-7: run id, version, status and the ids and states of the results."""
    beta.load()
    nid = add(admin_conn, beta, value=SECRET)
    done = check(admin_conn, beta, runner=Fake(1.0))
    [(run_id, version, status, results)] = rows(admin_conn, "confirmed_runs", beta.id,
                                                "run_id, model_version, status, results")
    assert (run_id, version, status) == (done.run_id, 1, "blocked")
    assert nid in json.dumps(results) and "wrong" in json.dumps(results) and "918273" not in json.dumps(results)


# ---------------------------------------------------------------- CNF-8 the areas
def two_areas(dsn, *, channel_in_copy=True) -> dict:
    """view_e is a second area with measure_d (a copy of view_b)."""
    doc = beta_doc(dsn)
    copy = h.clone(next(v for v in h.views(doc) if v["name"] == "view_b"))
    copy["name"] = "view_e"
    if not channel_in_copy:
        copy["dimensions"].remove(CH)
        copy["ext"].pop("default_filters")
    h.views(doc).append(copy)
    return doc


@pytest.mark.parametrize("wrong_view, status", [(None, "passed"), ("view_b", "blocked"), ("view_e", "blocked")])
def test_cnf8_the_number_must_be_right_in_each_area(beta, admin_conn, wrong_view, status):
    """CNF-8: a measure in two areas is calculated in both."""
    beta.load(two_areas(beta.dsn))
    nid = add(admin_conn, beta)
    runner = Fake(lambda v, plan: 999.0 if plan["view"] == wrong_view else 200.0)
    done = check(admin_conn, beta, runner=runner)
    assert sorted({c[2]["view"] for c in runner.calls}) == ["view_b", "view_e"]
    assert done.status == status
    assert {(r.number_id, r.area): r.status for r in done.results} == \
        {(nid, v): "wrong" if v == wrong_view else "ok" for v in ("view_b", "view_e")}      # the area of each result
    [(stored,)] = rows(admin_conn, "confirmed_runs", beta.id, "results::text")
    assert "view_b" in stored and "view_e" in stored


def test_cnf8_an_area_without_a_member_of_the_filters_is_left_out(beta, admin_conn):
    """CNF-8: only areas that have the measure and all members of the filters."""
    beta.load(two_areas(beta.dsn, channel_in_copy=False))
    add(admin_conn, beta, filters=[{"member": CH, "op": "eq", "values": ["chan_1"]}])
    runner = Fake()
    assert check(admin_conn, beta, runner=runner).status == "passed"
    assert [c[2]["view"] for c in runner.calls] == ["view_b"]


@pytest.mark.parametrize("over", [
    {"measure": "flows_b.no_such_measure"},
    {"filters": [{"member": "ledger_b.zone_b", "op": "eq", "values": ["zone_1"]}]},       # not with measure_d
    {"measure": MG, "filters": [{"member": CH, "op": "eq", "values": ["chan_1"]}]}],
    ids=["no_measure", "filter_of_another_area", "other_measure"])
def test_cnf8_no_area_that_fits_is_not_run(beta, admin_conn, over):
    """CNF-8, CNF-6: not_run with member_not_found; nothing is asked from the runner."""
    beta.load()
    add(admin_conn, beta, **over)
    runner = Fake()
    done = check(admin_conn, beta, runner=runner)
    assert [(r.status, r.code) for r in done.results] == [("not_run", "member_not_found")]
    assert done.status == "blocked" and runner.calls == []


@pytest.mark.skipif("date" not in MeasureExt.model_fields, reason="MeasureExt.date (PLC-11, block A) is not merged")
def test_cnf8_the_date_of_the_measure_is_used(beta, admin_conn):
    """CNF-8, PLC-11: a measure that declares its date is calculated on that date."""
    doc = beta_doc(beta.dsn)
    h.ext_data(h.metric(doc, "flows_b", "measure_d"))["date"] = "flows_b.date_b"
    beta.load(doc)
    add(admin_conn, beta)
    runner = Fake()
    check(admin_conn, beta, runner=runner)
    assert [c[2]["time"]["time_dim"] for c in runner.calls] == ["flows_b.date_b"]


# ---------------------------------------------------------------- CNF-3 no value leaves
def test_cnf3_a_confirmed_value_is_in_no_run_log_error_or_screen(beta, admin_conn, capsys, caplog):
    """CNF-3, CNF-9: a blocked check and a refused publish show no expected value."""
    caplog.set_level(logging.DEBUG)
    beta.load()
    confirmed = _confirmed()
    add(admin_conn, beta, value=SECRET)
    done = confirmed.check(admin_conn, beta.id, 1, Fake(1.0))
    assert done.status == "blocked" and done.results[0].expected == SECRET
    out = REPO / "exports" / f"test_report_{uuid.uuid4().hex}.json"
    out.parent.mkdir(exist_ok=True)
    try:
        argv = ["confirm-check", "--tenant", beta.id, "--version", "1", "--out", str(out)]
        assert cli.main(argv, dbname=beta.db, runner=Fake(1.0)) == 3
    finally:
        out.unlink(missing_ok=True)
    beta.load()
    pass_replay(admin_conn, beta)
    confirmed.check(admin_conn, beta.id, 2, Fake(1.0))
    with pytest.raises(replay.PublishBlocked) as e:
        replay.publish(admin_conn, beta.id, 1, 2)
    shown = capsys.readouterr()
    stored = [r[0] for t in ("confirmed_runs", "publish_log", "replay_runs") for r in rows(admin_conn, t, beta.id)]
    assert len(stored) >= 3
    for text in (shown.out, shown.err, caplog.text, str(e.value), *stored):
        assert "918273" not in text


# ---------------------------------------------------------------- CNF-9 command line
@pytest.fixture
def files():
    """Paths that the test may write; removed afterwards. `ignored`: in the git-ignored folder exports/."""
    made = []

    def make(name, *, ignored=True):
        folder = REPO / ("exports" if ignored else "tests")
        folder.mkdir(exist_ok=True)
        made.append(folder / f"_tmp_{uuid.uuid4().hex}_{name}")
        return made[-1]
    yield make
    for path in made:
        path.unlink(missing_ok=True)


def cli_(beta, *argv, runner=None):
    return cli.main([*argv], dbname=beta.db, runner=runner)


def test_cnf9_add_check_and_retire(beta, admin_conn, files, capsys):
    """CNF-9, CNF-3: add from a file, check (exit 3 when blocked, the full report only in --out), retire."""
    _confirmed()
    beta.load()
    listing, out = files("numbers.yaml"), files("report.json")
    listing.write_text(yaml.safe_dump([record(value=str(SECRET)), record(measure=ME, value="50")]), encoding="utf-8")
    assert cli_(beta, "confirm-add", "--tenant", beta.id, "--file", str(listing)) == 0
    ids = [r[0] for r in rows(admin_conn, "confirmed_numbers", beta.id, "number_id")]
    screen = capsys.readouterr().out
    assert len(ids) == 2 and all(i in screen for i in ids) and "918273" not in screen

    check_argv = ("confirm-check", "--tenant", beta.id, "--version", "1", "--out", str(out))
    assert cli_(beta, *check_argv, runner=Fake(lambda v, p: 777.5)) == 3
    shown = capsys.readouterr()
    for hidden in ("918273", "777.5"):
        assert hidden not in shown.out + shown.err
    assert all(i in shown.out for i in ids) and "wrong" in shown.out
    report = out.read_text(encoding="utf-8")
    for part in ("918273.64", "777.5", MD, "view_b", "2024-01-01", "2024-04-15", "wrong", *ids):
        assert part in report

    for i in ids:
        assert cli_(beta, "confirm-retire", "--tenant", beta.id, "--number", i) == 0
    assert cli_(beta, *check_argv, runner=Fake()) == 0
    assert NO_NUMBERS in capsys.readouterr().out
    assert cli_(beta, "confirm-retire", "--tenant", beta.id, "--number", "no_such_number") == 2


def test_cnf9_a_passed_check_exits_0(beta, admin_conn, files):
    """CNF-9: exit 0 when every number is right."""
    beta.load()
    add(admin_conn, beta)
    out = files("report.json")
    assert cli_(beta, "confirm-check", "--tenant", beta.id, "--version", "1", "--out", str(out), runner=Fake()) == 0
    assert out.exists()


@pytest.mark.parametrize("which", ["file", "out"])
def test_cnf9_files_in_a_tracked_folder_are_refused(beta, admin_conn, files, capsys, which):
    """CNF-9, CNF-3: inside the repository --file and --out may only be in tenants/, logs/ or exports/."""
    beta.load()
    _confirmed()
    good = files("numbers.yaml")
    good.write_text(yaml.safe_dump([record()]), encoding="utf-8")
    assert cli_(beta, "confirm-add", "--tenant", beta.id, "--file", str(good)) == 0
    bad = files("x.yaml", ignored=False)
    if which == "file":
        bad.write_text(yaml.safe_dump([record(value=str(SECRET))]), encoding="utf-8")
        assert cli_(beta, "confirm-add", "--tenant", beta.id, "--file", str(bad)) == 2
        assert len(rows(admin_conn, "confirmed_numbers", beta.id)) == 1
    else:
        argv = ("confirm-check", "--tenant", beta.id, "--version", "1", "--out", str(bad))
        assert cli_(beta, *argv, runner=Fake()) == 2
        assert not bad.exists()
    shown = capsys.readouterr()
    assert "918273" not in shown.out + shown.err


@pytest.mark.parametrize("folder", ["tenants", "logs", "exports", "outside"])
def test_cnf9_allowed_folders(beta, admin_conn, tmp_path, monkeypatch, folder):
    """CNF-9: the three folders in the repository, and any path outside it. Git is not called."""
    import subprocess
    _confirmed()
    beta.load()
    base = tmp_path if folder == "outside" else REPO / folder
    made = not base.exists()
    base.mkdir(exist_ok=True)

    def no_git(*args, **kw):
        raise AssertionError("no process may be started")
    monkeypatch.setattr(subprocess, "Popen", no_git)
    listing, out = (base / f"_tmp_{uuid.uuid4().hex}_{n}" for n in ("numbers.yaml", "report.json"))
    try:
        listing.write_text(yaml.safe_dump([record()]), encoding="utf-8")
        assert cli_(beta, "confirm-add", "--tenant", beta.id, "--file", str(listing)) == 0
        argv = ("confirm-check", "--tenant", beta.id, "--version", "1", "--out", str(out))
        assert cli_(beta, *argv, runner=Fake()) == 0 and out.exists()
    finally:
        listing.unlink(missing_ok=True)
        out.unlink(missing_ok=True)
        if made and folder != "outside":
            base.rmdir()


def test_cnf9_a_path_that_climbs_out_of_an_allowed_folder_is_refused(beta, admin_conn, files):
    """CNF-9: the real path counts, not its text."""
    _confirmed()
    beta.load()
    bad = files("x.json", ignored=False)
    sneaky = REPO / "exports" / ".." / "tests" / bad.name
    argv = ("confirm-check", "--tenant", beta.id, "--version", "1", "--out", str(sneaky))
    assert cli_(beta, *argv, runner=Fake()) == 2 and not bad.exists()


@pytest.mark.parametrize("state", ["never_checked", "checked", "nothing_live"])
def test_cnf9_confirm_add_says_when_the_live_version_was_never_checked(beta, admin_conn, files, capsys, state):
    """CNF-9, PUG-1: the number of the live version and the command that checks it; no value."""
    _confirmed()
    if state != "nothing_live":
        beta.load()
    if state == "checked":
        add(admin_conn, beta)
        check(admin_conn, beta)
    listing = files("numbers.yaml")
    listing.write_text(yaml.safe_dump([record(value=str(SECRET))]), encoding="utf-8")
    assert cli_(beta, "confirm-add", "--tenant", beta.id, "--file", str(listing)) == 0
    shown = capsys.readouterr().out
    assert "918273" not in shown
    assert (f"confirm-check --tenant {beta.id} --version 1" in shown) == (state == "never_checked")


def test_cnf9_cnf1_an_open_period_is_refused_on_the_command_line(beta, admin_conn, files, capsys):
    """CNF-9, CNF-1: exit 2 with the code, without the value."""
    listing = files("numbers.yaml")
    listing.write_text(yaml.safe_dump([record(end="2024-05-01", value=str(SECRET))]), encoding="utf-8")
    assert cli_(beta, "confirm-add", "--tenant", beta.id, "--file", str(listing)) == 2
    shown = capsys.readouterr()
    assert "period_not_closed" in shown.out + shown.err and "918273" not in shown.out + shown.err
    assert rows(admin_conn, "confirmed_numbers", beta.id) == []


# ---------------------------------------------------------------- PUG-1 to PUG-3 the first version
def test_pug1_pug2_pug3_a_number_stored_before_v1_holds_v1(beta, admin_conn):
    """PUG-1, PUG-2, PUG-3: no published model until a checked publish from 0; then 0 is refused."""
    add(admin_conn, beta)
    beta.load()
    assert beta.served() == "no_published_model"
    blocked(admin_conn, beta, 0, 1)                                                 # PUG-4: no check run
    assert check(admin_conn, beta).status == "passed"
    assert beta.served() == "no_published_model"                                    # a check alone publishes nothing
    assert replay.publish(admin_conn, beta.id, 0, 1) == "published"
    assert beta.served() == 1
    beta.load()
    check(admin_conn, beta, 2)
    blocked(admin_conn, beta, 0, 2)                                                 # a version is live
    assert beta.served() == 1


def test_pug3_publish_from_0_on_the_command_line(beta, admin_conn, capsys):
    """PUG-3, CNF-9: publish --from 0."""
    add(admin_conn, beta)
    beta.load()
    check(admin_conn, beta)
    assert cli_(beta, "publish", "--tenant", beta.id, "--from", "0", "--to", "1") == 0
    assert "published" in capsys.readouterr().out and beta.served() == 1


def test_pug3_a_client_without_an_active_number_may_publish_from_0(beta, admin_conn):
    """PUG-3, PUG-6: the number that held v1 is retired: publish from 0 needs no check run."""
    nid = add(admin_conn, beta)
    beta.load()
    _confirmed().retire(admin_conn, beta.id, nid)
    assert replay.publish(admin_conn, beta.id, 0, 1) == "published"
    assert beta.served() == 1


def test_pug1_a_number_retired_before_v1_still_holds_v1(beta, admin_conn):
    """PUG-1: the runtime role sees only that a number was stored, not that it is retired."""
    _confirmed().retire(admin_conn, beta.id, add(admin_conn, beta))
    beta.load()
    assert beta.served() == "no_published_model"
    assert replay.publish(admin_conn, beta.id, 0, 1) == "published" and beta.served() == 1


def test_pug1_a_number_stored_after_v1_keeps_v1_live(beta, admin_conn):
    """PUG-1: a live version stays live when numbers are added later, also when it would be wrong."""
    beta.load()
    add(admin_conn, beta)
    assert check(admin_conn, beta, runner=Fake(1.0)).status == "blocked"
    assert beta.served() == 1


def test_pug5_a_first_version_with_a_wrong_number_needs_an_override(beta, admin_conn):
    """PUG-5, PUG-3: blocked; with name and reason it is accepted and logged."""
    add(admin_conn, beta)
    beta.load()
    check(admin_conn, beta, runner=Fake(1.0))
    blocked(admin_conn, beta, 0, 1)
    assert beta.served() == "no_published_model"
    for bad in (replay.Override("", "why"), replay.Override("someone", " ")):
        with pytest.raises(ValueError):
            replay.publish(admin_conn, beta.id, 0, 1, override=bad)
    assert replay.publish(admin_conn, beta.id, 0, 1,
                          override=replay.Override("someone", "known change")) == "overridden"
    assert beta.served() == 1
    assert rows(admin_conn, "publish_log", beta.id, "outcome, actor, reason")[-1] == \
        ("overridden", "someone", "known change")


# ---------------------------------------------------------------- PUG-4, PUG-5 later versions
def live_v1_with_a_number(beta, conn):
    """v1 live, one number stored after it, v2 loaded, the replay of 1 -> 2 passed."""
    beta.load()
    nid = add(conn, beta)
    beta.load()
    pass_replay(conn, beta)
    return nid


WHY = replay.Override("someone", "why")


def test_pug4_publish_needs_a_check_run_and_no_override_replaces_it(beta, admin_conn):
    """PUG-4: a passed replay is not enough; without a check run also an override is refused."""
    live_v1_with_a_number(beta, admin_conn)
    blocked(admin_conn, beta, 1, 2)
    blocked(admin_conn, beta, 1, 2, WHY)
    check(admin_conn, beta, 1)                                              # a run of another version
    blocked(admin_conn, beta, 1, 2, WHY)
    assert beta.served() == 1
    check(admin_conn, beta, 2)
    assert replay.publish(admin_conn, beta.id, 1, 2) == "published" and beta.served() == 2


def test_pug4_a_run_older_than_the_version_does_not_count(beta, admin_conn):
    """PUG-4: the run must be made after the version was loaded."""
    live_v1_with_a_number(beta, admin_conn)
    check(admin_conn, beta, 2)
    admin_conn.execute("UPDATE phase_b.confirmed_numbers SET created_at = created_at - interval '2 days' "
                       "WHERE tenant_id = %s", (beta.id,))
    admin_conn.execute("UPDATE phase_b.confirmed_runs SET created_at = created_at - interval '1 day' "
                       "WHERE tenant_id = %s", (beta.id,))
    blocked(admin_conn, beta, 1, 2)
    blocked(admin_conn, beta, 1, 2, WHY)
    check(admin_conn, beta, 2)
    assert replay.publish(admin_conn, beta.id, 1, 2) == "published"


@pytest.mark.parametrize("change", ["store", "retire"])
def test_pug4_a_run_older_than_a_changed_number_does_not_count(beta, admin_conn, change):
    """PUG-4: after a new or a retired number the check must run again."""
    nid = live_v1_with_a_number(beta, admin_conn)
    add(admin_conn, beta, measure=ME)
    check(admin_conn, beta, 2)
    if change == "store":
        add(admin_conn, beta)
    else:
        _confirmed().retire(admin_conn, beta.id, nid)
    blocked(admin_conn, beta, 1, 2)
    blocked(admin_conn, beta, 1, 2, WHY)
    check(admin_conn, beta, 2)
    assert replay.publish(admin_conn, beta.id, 1, 2) == "published"


def test_pug4_a_number_stored_during_the_check_was_not_checked(beta, admin_conn):
    """PUG-4: the run is newer than the new number but did not calculate it: publish is refused, also with an
    override."""
    live_v1_with_a_number(beta, admin_conn)
    late = []

    def value(version, plan):
        if not late:
            late.append(add(admin_conn, beta, measure=ME))
        return 200.0
    done = check(admin_conn, beta, 2, Fake(value))
    assert done.status == "passed" and late[0] not in {r.number_id for r in done.results}
    # the run is stored after the number: the times alone would accept it
    [(run_at,)] = rows(admin_conn, "confirmed_runs", beta.id, "created_at")
    assert run_at >= rows(admin_conn, "confirmed_numbers", beta.id, "created_at")[-1][0]
    blocked(admin_conn, beta, 1, 2)
    blocked(admin_conn, beta, 1, 2, WHY)
    assert beta.served() == 1
    check(admin_conn, beta, 2)
    assert replay.publish(admin_conn, beta.id, 1, 2) == "published"


def test_pug5_a_person_may_accept_numbers_that_could_not_run_and_the_log_counts_them(beta, admin_conn):
    """PUG-5: one number is wrong and two could not run: the log says so, with name and reason."""
    live_v1_with_a_number(beta, admin_conn)
    for _ in range(2):
        add(admin_conn, beta, measure="flows_b.no_such_measure")
    done = check(admin_conn, beta, 2, Fake(1.0))
    assert sorted(r.status for r in done.results) == ["not_run", "not_run", "wrong"]
    blocked(admin_conn, beta, 1, 2)
    assert replay.publish(admin_conn, beta.id, 1, 2, override=WHY) == "overridden"
    assert rows(admin_conn, "publish_log", beta.id,
                "outcome, actor, reason, check_run_id, numbers_wrong, numbers_not_run")[-1] == \
        ("overridden", "someone", "why", done.run_id, 1, 2)


@pytest.mark.parametrize("values, outcome", [((200.0, 1.0), "blocked"), ((1.0, 200.0), "published")],
                         ids=["later_wrong", "later_right"])
def test_pug4_the_latest_run_counts(beta, admin_conn, values, outcome):
    """PUG-4, PUG-5: the latest check run of the version decides."""
    live_v1_with_a_number(beta, admin_conn)
    for value in values:
        check(admin_conn, beta, 2, Fake(value))
    if outcome == "published":
        assert replay.publish(admin_conn, beta.id, 1, 2) == "published"
    else:
        blocked(admin_conn, beta, 1, 2)
        assert beta.served() == 1


@pytest.mark.parametrize("value, state", [(1.0, "wrong"), (None, "wrong")], ids=["another_number", "no_data"])
def test_pug5_a_blocked_check_keeps_the_live_version_and_an_override_is_logged(beta, admin_conn, value, state):
    """PUG-5: the live version keeps serving; an override needs name and reason and is logged."""
    live_v1_with_a_number(beta, admin_conn)
    assert [r.status for r in check(admin_conn, beta, 2, Fake(value)).results] == [state]
    blocked(admin_conn, beta, 1, 2)
    assert beta.served() == 1
    with pytest.raises(ValueError):
        replay.publish(admin_conn, beta.id, 1, 2, override=replay.Override("someone", ""))
    assert replay.publish(admin_conn, beta.id, 1, 2, override=WHY) == "overridden"
    assert beta.served() == 2
    assert rows(admin_conn, "publish_log", beta.id, "outcome, actor, reason")[-1] == ("overridden", "someone", "why")


def test_pug4_a_passed_check_does_not_replace_the_replay(beta, admin_conn):
    """PUG-4: the check comes in addition to the replay."""
    beta.load()
    add(admin_conn, beta)
    beta.load()
    assert check(admin_conn, beta, 2).status == "passed"
    blocked(admin_conn, beta, 1, 2)
    assert beta.served() == 1


# ---------------------------------------------------------------- PUG-6
def test_pug6_a_client_without_numbers_has_the_gate_of_today(beta, admin_conn):
    """PUG-6 (behaviour that must not change): v1 is served at once; v2 needs the replay only."""
    beta.load()
    assert beta.served() == 1
    beta.load()
    blocked(admin_conn, beta, 1, 2)
    pass_replay(admin_conn, beta)
    assert replay.publish(admin_conn, beta.id, 1, 2) == "published" and beta.served() == 2


def test_pug6_only_retired_numbers_need_no_check_run(beta, admin_conn):
    """PUG-6: no active number: no check run is needed."""
    nid = live_v1_with_a_number(beta, admin_conn)
    _confirmed().retire(admin_conn, beta.id, nid)
    assert replay.publish(admin_conn, beta.id, 1, 2) == "published"


# ---------------------------------------------------------------- end to end with the real runner
@pytest.fixture(scope="module")
def world(pb_db, fixture_beta):
    with cube_world(fixture_beta, pb_db) as w:
        yield w


def test_pug_cnf_a_wrong_number_stops_a_first_and_a_second_version(world, admin_conn):
    """CNF-4 to CNF-7, PUG-1 to PUG-5 with the real runner: the number comes from hand-written SQL."""
    confirmed = _confirmed()
    tenant = f"t2e_{uuid.uuid4().hex[:10]}"
    truth = float(ref(world.dsn, "SELECT SUM(amount_b) FROM wh_b.flows_b WHERE channel_b IS NOT NULL "
                                 "AND date_b >= '2024-01-01' AND date_b < '2024-04-01'")[0][0])

    def served():
        conn = connect.connect_app(world.pb_db)
        try:
            return b1_load.load(conn, w4.user(tenant, "role_b2")).model_version
        except b1_load.LoadRefused as e:
            return e.reason
        finally:
            conn.close()

    def checked(version):
        return confirmed.check(admin_conn, tenant, version, engine_runner(world))

    wrong = confirmed.store(admin_conn, tenant, number(value=str(round(truth * 1.1, 2)), tolerance_pct=1))
    load_version(world, tenant=tenant)
    assert checked(1).status == "blocked" and served() == "no_published_model"
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, tenant, 0, 1)
    confirmed.retire(admin_conn, tenant, wrong)
    confirmed.store(admin_conn, tenant, number(value=str(truth), tolerance_pct=0))
    done = checked(1)
    assert done.status == "passed" and float(done.results[0].found) == pytest.approx(truth)
    assert replay.publish(admin_conn, tenant, 0, 1) == "published" and served() == 1

    client = type("C", (), {"id": tenant})
    load_version(world, changed_doc(world.dsn), tenant)                     # v2 calculates another number
    pass_replay(admin_conn, client, 1, 2)
    assert [r.status for r in checked(2).results] == ["wrong"]
    with pytest.raises(replay.PublishBlocked):
        replay.publish(admin_conn, tenant, 1, 2)
    assert served() == 1
    load_version(world, tenant=tenant)                                      # v3 = v1
    pass_replay(admin_conn, client, 1, 3)
    assert checked(3).status == "passed"
    assert replay.publish(admin_conn, tenant, 1, 3) == "published" and served() == 3
