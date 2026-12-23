"""Task 2: the cases that the independent review of the check and the gate asked for (CNF-1, CNF-3, CNF-5, CNF-9, PUG-1,
PUG-5). Same clients and fake runner as test_items2_confirmed.py. Synthetic names only."""
from __future__ import annotations

import threading
from decimal import Decimal

import psycopg
import pytest
from psycopg.types.json import Jsonb

from phase_b.index.scope import scoped
from phase_b.offline import confirmed, replay
from phase_b.offline.replay import PlanRunRefused
from tests.conftest import admin_conn_to
from tests.test_items2_confirmed import (SECRET, WHY, Fake, _env, add, beta, check, cli_, files,  # noqa: F401
                                         number, pass_replay, record, rows, two_areas)


# ---------------------------------------------------------------- PUG-1: a number and a version at the same time
def test_pug1_a_version_that_waits_for_a_number_is_held(beta, admin_conn):
    """The number is stored first and not yet committed when the version is loaded: the load waits, and the version is
    not served. Without the common lock it would go live and then disappear."""
    with admin_conn_to(beta.db, autocommit=True) as other:
        loading = threading.Thread(target=beta.load)
        with scoped(other, beta.id):
            confirmed.store(other, beta.id, number())
            loading.start()
            loading.join(timeout=1.5)
            assert loading.is_alive()                       # it waits for the number
        loading.join(timeout=30)
    assert not loading.is_alive() and beta.served() == "no_published_model"


def test_pug1_the_time_is_the_moment_of_the_insert(beta, admin_conn):
    """The transaction of the load starts, then a number is stored, then the version is inserted: the number was
    first, so the version is held, although its transaction is older."""
    with admin_conn_to(beta.db, autocommit=True) as loader, scoped(loader, beta.id):
        loader.execute("SELECT now()")
        add(admin_conn, beta)
        loader.execute("INSERT INTO phase_b.model_versions (tenant_id, version, manifest) VALUES (%s, 1, %s)",
                       (beta.id, Jsonb({})))
    assert beta.served() == "no_published_model"


# ---------------------------------------------------------------- PUG-5: how the log counts
@pytest.mark.parametrize("other, counts", [("wrong", (1, 0)), ("refused", (1, 0)), ("both_refused", (0, 1))])
def test_pug5_a_number_of_two_areas_counts_once(beta, admin_conn, other, counts):
    """One number, two areas: it counts once, and wrong in one area is wrong."""
    beta.load(two_areas(beta.dsn))
    add(admin_conn, beta)
    beta.load(two_areas(beta.dsn))
    pass_replay(admin_conn, beta)

    def value(version, plan):
        if other == "both_refused" or (other == "refused" and plan["view"] == "view_e"):
            raise PlanRunRefused("load_window")
        return 1.0
    assert len(check(admin_conn, beta, 2, Fake(value)).results) == 2
    assert replay.publish(admin_conn, beta.id, 1, 2, override=WHY) == "overridden"
    assert rows(admin_conn, "publish_log", beta.id, "numbers_wrong, numbers_not_run")[-1] == counts


# ---------------------------------------------------------------- CNF-5: the limit, and very large values
@pytest.mark.parametrize("expected, found, tolerance, ok", [
    ("1.1", 1.1 * 1.1, 10, True),                     # 1.2100000000000002: on the limit, with the noise of a float
    ("1.1", 1.2101, 10, False), ("-1.1", -(1.1 * 1.1), 10, True), ("200", 210.0, 5, True), ("200", 210.001, 5, False)])
def test_cnf5_a_number_on_the_limit_is_inside(expected, found, tolerance, ok):
    assert confirmed.within(Decimal(expected), confirmed.as_decimal(found), tolerance) is ok


@pytest.mark.parametrize("found", [float("nan"), float("inf"), float("-inf"), None, "200", True])
def test_cnf5_what_is_not_a_number_is_never_inside(found):
    assert confirmed.within(Decimal(200), confirmed.as_decimal(found), 500) is False


def test_cnf1_a_value_out_of_every_range_is_refused(beta, admin_conn):
    with pytest.raises(confirmed.ConfirmedRefused, match="value_out_of_range") as e:
        confirmed.store(admin_conn, beta.id, number(value="1e999999999", tolerance_pct=500))
    assert "e9" not in str(e.value).lower() and rows(admin_conn, "confirmed_numbers", beta.id) == []


def test_cnf9_a_code_with_a_leading_zero_stays_text():
    """010 in a filter is the code 010, not the number 8."""
    text = ("- {measure: flows_b.measure_d, start: 2024-01-01, end: 2024-04-01, value: 200.10, tolerance_pct: 5, "
            "data_cutoff: 2024-04-15, source: s, confirmed_by: c, "
            "filters: [{member: flows_b.channel_b, op: in, values: [010, 12]}]}")
    [got] = confirmed.read_records(text)
    assert got.filters[0].values == ["010", 12] and str(got.value) == "200.10"


# ---------------------------------------------------------------- CNF-3: error texts
@pytest.mark.parametrize("text, code", [
    ("- {value: 918273.64, tolerance_pct: no_number}", "record_invalid"),
    ("- {value: 918273.64, 918273: 1}", "record_invalid"),
    ("- {value: 918273.64\n- ]", "file_not_yaml"), ("value: 918273.64", "file_not_a_list")])
def test_cnf3_a_wrong_file_is_refused_without_its_content(beta, admin_conn, files, capsys, text, code):
    listing = files("numbers.yaml")
    listing.write_text(text, encoding="utf-8")
    assert cli_(beta, "confirm-add", "--tenant", beta.id, "--file", str(listing)) == 2
    shown = capsys.readouterr()
    assert code in shown.err and "918273" not in shown.out + shown.err
    assert rows(admin_conn, "confirmed_numbers", beta.id) == []


def test_cnf3_cnf9_a_database_error_shows_no_record_and_stores_none(beta, admin_conn, files, capsys, monkeypatch):
    """The second record fails: the first is not stored, and the text of the database is not shown."""
    import yaml
    real, seen = confirmed.store, []

    def store(conn, tenant, n):
        seen.append(n)
        if len(seen) == 2:
            raise psycopg.errors.DataError(f"failing row contains ({SECRET})")
        return real(conn, tenant, n)
    monkeypatch.setattr(confirmed, "store", store)
    listing = files("numbers.yaml")
    listing.write_text(yaml.safe_dump([record(), record(value=str(SECRET))]), encoding="utf-8")
    assert cli_(beta, "confirm-add", "--tenant", beta.id, "--file", str(listing)) == 2
    shown = capsys.readouterr()
    assert "store_failed" in shown.err and "918273" not in shown.out + shown.err
    assert rows(admin_conn, "confirmed_numbers", beta.id) == []


# ---------------------------------------------------------------- CNF-9: "never checked"
def test_cnf9_a_run_that_checked_nothing_is_not_a_check(beta, admin_conn, files, capsys):
    """v1 is live and a check ran while there was no number: v1 was never checked, so confirm-add says it."""
    import yaml
    beta.load()
    assert check(admin_conn, beta).status == "nothing_checked"
    listing = files("numbers.yaml")
    listing.write_text(yaml.safe_dump([record()]), encoding="utf-8")
    assert cli_(beta, "confirm-add", "--tenant", beta.id, "--file", str(listing)) == 0
    assert f"confirm-check --tenant {beta.id} --version 1" in capsys.readouterr().out
