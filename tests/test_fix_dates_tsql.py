"""C4 on SQL Server: one question with a date column and a column with an exact time, for a client outside UTC.
A date column has no time zone and is never converted; an exact time is converted to the zone of the client.
Only the TEXT of the SQL and its parameters are checked: no SQL Server runs here. Synthetic names only."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.engine.cube.engine import CubeEngine
from phase_b.engine.cube.process import CubeProcess
from phase_b.s1 import loader
from tests.fixtures import helpers as h
from tests.step3b_common import ctx, doc, new_tenant, user
from tests.test_step1b_loader_tsql import FakeRunner

DATE_A, AT_A = "events_a.date_a", "events_a.at_a"
ZONES = ["Asia/Kolkata", "America/New_York"]
# strict: the mark must go when the fault is corrected
DATE_FAULT = pytest.mark.xfail(strict=True, reason="known fault on SQL Server: a question with both kinds of column "
                                                   "converts the date; waits for the lead")
OFFSET_FAULT = pytest.mark.xfail(strict=True, reason="known fault on SQL Server: every day gets the offset of today; "
                                                     "waits for the lead")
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


def _bounds(cq, column: str) -> list[tuple[str, str]]:
    """(operator, parameter without the trailing Z) of every comparison of `column` in the WHERE."""
    assert cq.sql.count("?") == len(cq.params)
    found = re.finditer(rf"\[{column}\]\s*(>=|<=|<|>)\s*CAST\(\? AS DATETIME2\)", cq.sql)
    return [(m[1], str(cq.params[cq.sql[:m.end()].count("?") - 1]).removesuffix("Z")) for m in found]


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
@pytest.mark.parametrize("zone", ["UTC", *(pytest.param(z, marks=DATE_FAULT) for z in ZONES)])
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


@OFFSET_FAULT
def test_an_exact_time_follows_daylight_saving(mssql_proc):
    """New York is -05:00 until 9 March 2025 and -04:00 after it: one fixed offset puts rows on the wrong day."""
    cq = _compile(mssql_proc, "America/New_York", AT_A, DATE_A)
    assert "AT TIME ZONE 'Eastern Standard Time'" in cq.sql, cq.sql
