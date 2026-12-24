"""C4 on SQL Server: one question with a date column and a column with an exact time, for a client outside UTC.
A date column has no time zone and is never converted; an exact time is converted to the zone of the client.
Only the TEXT of the SQL and its parameters are checked: no SQL Server runs here. Synthetic names only."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

import pytest

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.engine.cube import translate
from phase_b.engine.cube.engine import CubeEngine, EngineRefusal
from phase_b.engine.cube.process import SERVER_DIR, CubeProcess
from phase_b.s1 import loader
from tests.fixtures import helpers as h
from tests.step3b_common import ctx, doc, new_tenant, user
from tests.test_step1b_loader_tsql import FakeRunner

DATE_A, AT_A = "events_a.date_a", "events_a.at_a"
ZONES = ["Asia/Kolkata", "America/New_York"]
ORDERS = [pytest.param(DATE_A, AT_A, id="by_date_filter_time"), pytest.param(AT_A, DATE_A, id="by_time_filter_date")]


@pytest.fixture(scope="module")
def mssql_proc():
    p = CubeProcess(engine="mssql").start()
    try:
        yield p
    finally:
        p.stop()


def _compile(proc, zone: str, by: str, filtered: str):
    """measure_a by day of `by` for March 2025 (the end is exclusive), with `filtered` >= 2025-03-10."""
    d = doc("alpha")
    h.dataset(d, "events_a")["fields"].append({
        "name": "at_a", "expression": {"sql": "at_a"}, "datatype": "DateTimeTz", "dimension": {"is_time": True},
        "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"time_dimension": {"grain": "day"}}}]})
    view = h.views(d)[0]
    view["time_dimensions"].append(AT_A)
    view["ext"]["alternate_time_dims"] = [AT_A]
    h.tenant(d)["calendar"]["timezone"] = zone
    model = loader.load(d, FakeRunner("tsql")).model

    def no_gateway():
        raise AssertionError("compile only")

    engine, tenant = CubeEngine(proc, no_gateway), new_tenant()
    engine.register(tenant, 1, model)
    ir = IRv1(view="view_a", measures=["events_a.measure_a"], time_grain="day",
              time=TimeRange(kind="absolute", start="2025-03-01", end="2025-04-01", time_dim=by),
              filters=[Filter(member=filtered, op="gte", values=["2025-03-10"])])
    return engine.compile(ir, user(tenant, "role_all"), ctx(tenant))


WINDOWS = {"India Standard Time": "Asia/Kolkata", "Eastern Standard Time": "America/New_York"}


def _bounds(cq, column: str) -> list[tuple[str, str]]:
    """(operator, bound) of every comparison of `column` in the WHERE. A bound that the SQL itself brings back from an
    instant to the clock of a zone is given as that local time."""
    assert cq.sql.count("?") == len(cq.params)
    plain = r"CAST\(\? AS DATETIME2\)"
    local = rf"CAST\({plain} AT TIME ZONE 'UTC' AT TIME ZONE '([^']+)' AS DATETIME2\)"
    out = []
    for m in re.finditer(rf"\[{column}\](?: AS DATE\))?\s*(>=|<=|<|>)\s*(?:{local}|{plain})", cq.sql):
        at = datetime.fromisoformat(cq.params[cq.sql[:m.end()].count("?") - 1])
        if m[2]:
            at = at.astimezone(ZoneInfo(WINDOWS[m[2]]))
        out.append((m[1], at.replace(tzinfo=None).isoformat(timespec="milliseconds")))
    return out


def _converted(sql: str, column: str) -> bool:
    return bool(re.search(rf"(TODATETIMEOFFSET|SWITCHOFFSET)\([^)]*\[{column}\]|\[{column}\]\s*AT TIME ZONE", sql))


def _wanted(column: str, by: str, zone: str) -> list[tuple[str, str]]:
    """The bounds of `column`: local midnights for a date, the instant of the client's midnight for an exact time."""
    bounds = ([(">=", datetime(2025, 3, 1)), ("<=", datetime(2025, 4, 1) - timedelta(milliseconds=1))]
              if column == by.split(".")[1] else [(">=", datetime(2025, 3, 10))])
    if column == "at_a":
        bounds = [(op, t.replace(tzinfo=ZoneInfo(zone)).astimezone(timezone.utc).replace(tzinfo=None))
                  for op, t in bounds]
    return [(op, t.isoformat(timespec="milliseconds")) for op, t in bounds]


@pytest.mark.parametrize("by, filtered", ORDERS)
@pytest.mark.parametrize("zone", ["UTC", *ZONES])
def test_a_date_column_is_never_converted(mssql_proc, zone, by, filtered):
    cq = _compile(mssql_proc, zone, by, filtered)
    got = (_converted(cq.sql, "date_a"), _bounds(cq, "date_a"))
    assert got == (False, _wanted("date_a", by, zone)), f"{cq.sql}\nparams={cq.params}"


@pytest.mark.parametrize("by, filtered", ORDERS)
@pytest.mark.parametrize("zone", ["UTC", *ZONES])
def test_an_exact_time_keeps_the_zone_of_the_client(mssql_proc, zone, by, filtered):
    """The bounds are instants. Grouped by it, the column is converted (not for a UTC client)."""
    cq = _compile(mssql_proc, zone, by, filtered)
    assert _bounds(cq, "at_a") == _wanted("at_a", by, zone), f"{cq.sql}\nparams={cq.params}"
    if by == AT_A:
        assert _converted(cq.sql, "at_a") == (zone != "UTC"), cq.sql


@pytest.mark.parametrize("zone, windows", [
    ("America/New_York", "Eastern Standard Time"), ("US/Eastern", "Eastern Standard Time"),
    ("Asia/Kolkata", "India Standard Time"), ("Europe/London", "GMT Standard Time"),
    ("Europe/Kyiv", "FLE Standard Time"),
    ("America/Argentina/Buenos_Aires", "Argentina Standard Time")])
def test_an_exact_time_follows_the_clock_of_its_own_day(mssql_proc, zone, windows):
    """New York is -05:00 until 9 March 2025 and -04:00 after it, and London has the time of UTC in winter only: one
    fixed offset puts rows on the wrong day. SQL Server has its own names, also for zones with a newer name."""
    cq = _compile(mssql_proc, zone, AT_A, DATE_A)
    assert f"[at_a] AT TIME ZONE 'UTC' AT TIME ZONE '{windows}'" in cq.sql, cq.sql
    assert "SWITCHOFFSET" not in cq.sql


@pytest.mark.parametrize("zone", ["UTC", "Etc/UTC", "GMT"])
def test_utc_has_no_conversion(mssql_proc, zone):
    sql = _compile(mssql_proc, zone, AT_A, DATE_A).sql
    assert "TIME ZONE" not in sql and "OFFSET(" not in sql, sql


def test_a_zone_without_a_windows_name_is_refused(mssql_proc):
    """Never a fixed offset in silence."""
    with pytest.raises(EngineRefusal) as e:
        _compile(mssql_proc, "Antarctica/Troll", AT_A, DATE_A)
    assert (e.value.status, e.value.code) == ("error", "time_zone_not_supported")


def test_every_zone_has_a_windows_name_or_is_one_of_the_refused():
    """The names that Cube knows, read from its own file."""
    file, = SERVER_DIR.glob("node_modules/@cubejs-backend/schema-compiler/dist/src/adapter/windows-iana.js")
    known = set(re.findall(r"^ +'?([\w/+-]+)'?: '", file.read_text(encoding="utf-8"), re.MULTILINE))
    assert len(known) > 400
    assert {z for z in available_timezones() if translate._sql_server_zone(z) not in known} <= {
        "Antarctica/Troll", "CST6CDT", "EST5EDT", "MST7MDT", "PST8PDT", "Factory", "localtime"}
