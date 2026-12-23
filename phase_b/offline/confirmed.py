"""Confirmed numbers of a client (spec 4b.2 and 4b.3): store, retire, and check a stored model version against them.

`conn` is the admin connection in autocommit. A value is a `Decimal` from the file to the comparison. It goes only into
`confirmed_numbers` and into the `CheckRun` that is returned: never into `confirmed_runs`, an error text or a repr."""
from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import MAX_EMAX, MIN_EMIN, Context, Decimal, localcontext

import yaml
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from phase_b.contracts.beside import ConfirmedNumber
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.plan import PlannedSubQuestion
from phase_b.engine.hidden import Hidden
from phase_b.index import policy
from phase_b.index.scope import scoped
from phase_b.offline.replay import ABS_TOL, REL_TOL, PlanRunner, PlanRunRefused
from phase_b.s1.beside import check_period
from phase_b.s1.errors import LoaderRefusal

PLAN_TEXT = "confirmed number"       # the question text of a made plan: nothing of the client
MAX_POWER = 100                      # no warehouse amount has a power of ten beyond this, up or down


class ConfirmedRefused(Exception):
    """A code and a place (record number, field name), never a value."""

    def __init__(self, code: str, where: str = ""):
        super().__init__(f"{where}{code}")
        self.code = code


@dataclass(frozen=True)
class Result:
    number_id: str
    measure: str
    area: str | None
    start: date
    end: date
    data_cutoff: date
    expected: Decimal = field(repr=False)
    found: Decimal | None = field(repr=False)
    status: str                              # ok | wrong | not_run
    code: str | None = None


@dataclass(frozen=True)
class CheckRun:
    run_id: str
    status: str                              # passed | blocked | nothing_checked
    results: list[Result]


# ---------------------------------------------------------------- the file of confirm-add
class _Float(float):
    text: str


class _Loader(yaml.SafeLoader):
    """safe_load that keeps the text of a decimal number, so that a value never passes through a float, and that
    leaves `010` (octal 8 for YAML) and `1:30` (ninety) as text: in a filter they are codes."""


def _float(loader, node):
    number = _Float(loader.construct_yaml_float(node))
    number.text = node.value
    return number


def _int(loader, node):
    if re.match(r"[-+]?0[0-9a-zA-Z_]", node.value) or ":" in node.value:
        return node.value
    return loader.construct_yaml_int(node)


_Loader.add_constructor("tag:yaml.org,2002:float", _float)
_Loader.add_constructor("tag:yaml.org,2002:int", _int)


def read_records(text: str) -> list[ConfirmedNumber]:
    """A YAML (or JSON) list of records, all checked; the first wrong one refuses the whole list."""
    try:
        listing = yaml.load(text, Loader=_Loader)       # noqa: S506 - a SafeLoader
    except (yaml.YAMLError, ValueError):                # their texts quote the file
        raise ConfirmedRefused("file_not_yaml") from None
    if not isinstance(listing, list) or not listing:
        raise ConfirmedRefused("file_not_a_list")
    numbers = []
    for i, raw in enumerate(listing):
        where = f"record {i}: "
        if isinstance(raw, dict) and isinstance(raw.get("value"), _Float):
            raw = {**raw, "value": raw["value"].text}
        try:
            number = ConfirmedNumber.model_validate(raw)
        except ValidationError as e:                    # its text holds the input: only known field names are shown
            names = {str(x["loc"][0]) if x["loc"] else "record" for x in e.errors()}
            names = sorted(n if n in ConfirmedNumber.model_fields or n == "record" else "unknown_field" for n in names)
            raise ConfirmedRefused("record_invalid", f"{where}{', '.join(names)}: ") from None
        try:
            _check_record(number, where)
        except LoaderRefusal as e:
            raise ConfirmedRefused(e.code, where) from None
        numbers.append(number)
    return numbers


def _check_record(number: ConfirmedNumber, where: str = "") -> None:
    check_period(number)                                 # CNF-1, CHK-21: the one rule for periods
    if not -MAX_POWER <= number.value.adjusted() <= MAX_POWER:
        raise ConfirmedRefused("value_out_of_range", where)
    if not math.isfinite(number.tolerance_pct):
        raise ConfirmedRefused("tolerance_invalid", where)


# ---------------------------------------------------------------- store and retire
def store(conn, tenant_id: str, number: ConfirmedNumber) -> str:
    _check_record(number)
    number_id = f"cn_{uuid.uuid4().hex[:12]}"
    with scoped(conn, tenant_id):
        # the lock of the loader (s1.publish): a number and a version of one tenant get their times in insert order
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (tenant_id,))
        conn.execute("INSERT INTO phase_b.confirmed_numbers (tenant_id, number_id, record) VALUES (%s,%s,%s)",
                     (tenant_id, number_id, Jsonb(number.model_dump(mode="json"))))
    return number_id


def retire(conn, tenant_id: str, number_id: str) -> None:
    """The number is not used any more; nothing is deleted. A second retire changes nothing."""
    with scoped(conn, tenant_id):
        found = conn.execute(
            "UPDATE phase_b.confirmed_numbers SET status = 'retired', retired_at = COALESCE(retired_at, now()) "
            "WHERE tenant_id = %s AND number_id = %s", (tenant_id, number_id)).rowcount
    if not found:
        raise ConfirmedRefused("number_unknown")


# ---------------------------------------------------------------- one comparison, also for the engine check
def as_decimal(x) -> Decimal | None:
    """A found number as a Decimal; None when it is not a number. A float is read by its shortest text, which gives
    back the same float: `Decimal(x)` would add binary digits that no warehouse sent."""
    if isinstance(x, bool) or not isinstance(x, (int, float, Decimal)):
        return None
    return Decimal(str(float(x))) if isinstance(x, float) else Decimal(x)


def within(expected: Decimal, found: Decimal | None, tolerance_pct: float) -> bool:
    """CNF-5: |found - expected| <= |expected| * tolerance / 100, the limit inside. The noise of decimal numbers, as
    in the replay, comes on top: a number on the limit stays inside. All in Decimal."""
    if found is None or not found.is_finite() or not expected.is_finite():
        return False
    with localcontext(Context(prec=100, Emax=MAX_EMAX, Emin=MIN_EMIN)):
        noise = max(Decimal(str(REL_TOL)) * max(abs(expected), abs(found)), Decimal(str(ABS_TOL)))
        return abs(found - expected) <= abs(expected) * Decimal(str(tolerance_pct)) / 100 + noise


def run_plan(runner: PlanRunner, **call) -> tuple[list | None, str | None]:
    """(rows, None), or (None, code) when the runner did not run the plan: one plan never stops the others."""
    try:
        return runner.run(**call)["rows"], None
    except PlanRunRefused as e:
        return None, e.code
    except Exception as e:      # noqa: BLE001 - the class only: the text could hold SQL, a value or a DSN
        return None, f"run_error:{type(e).__name__}"


# ---------------------------------------------------------------- the check
def check(conn, tenant_id: str, version: int, runner: PlanRunner) -> CheckRun:
    """CNF-4: every active number on exactly this version. The run is stored after the calculation, with the ids that
    were read at the start: a number stored or retired meanwhile was not checked (PUG-4)."""
    with scoped(conn, tenant_id):
        row = conn.execute("SELECT manifest FROM phase_b.model_versions WHERE tenant_id = %s AND version = %s",
                           (tenant_id, version)).fetchone()
        if row is None:
            raise PlanRunRefused("version_not_loaded")
        stored = conn.execute(
            "SELECT number_id, record FROM phase_b.confirmed_numbers WHERE tenant_id = %s AND status = 'active' "
            "ORDER BY created_at, number_id", (tenant_id,)).fetchall()
    info = policy.get_model(row[0])
    results: list[Result] = []
    for number_id, record in stored:
        try:
            number = ConfirmedNumber.model_validate(record)
        except ValidationError:                          # its text holds the value
            raise ConfirmedRefused("stored_record_invalid", f"{number_id}: ") from None
        results += _check_number(info, number_id, number, runner, tenant_id, version)
    status = "nothing_checked" if not stored else "passed" if all(r.status == "ok" for r in results) else "blocked"
    run = CheckRun(f"chk_{uuid.uuid4().hex[:12]}", status, results)
    with scoped(conn, tenant_id):
        conn.execute(
            "INSERT INTO phase_b.confirmed_runs (tenant_id, run_id, model_version, status, number_ids, results) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (tenant_id, run.run_id, version, status, [i for i, _ in stored],
             Jsonb([{"number_id": r.number_id, "area": r.area, "status": r.status, "code": r.code} for r in results])))
    return run


def _check_number(info: policy.ModelInfo, number_id: str, number: ConfirmedNumber, runner: PlanRunner,
                  tenant_id: str, version: int) -> list[Result]:
    """CNF-8: one result for each area that has the measure and all members of the filters."""
    def result(area: str | None, status: str, found: Decimal | None = None, code: str | None = None) -> Result:
        return Result(number_id, number.measure, area, number.start, number.end, number.data_cutoff, number.value,
                      found, status, code)

    members = {f.member for f in number.filters}
    areas = [name for name, view in info.views.items()
             if number.measure in view.measures and members <= set(info.view_members(name))]
    if not areas:
        return [result(None, "not_run", code="member_not_found")]
    ext = info.metric_ext(number.measure)
    time = TimeRange(kind="absolute", start=number.start, end=number.end, time_dim=ext.date if ext else None)
    results = []
    for area in areas:
        ir = IRv1(view=area, measures=[number.measure], time=time, filters=number.filters)
        plan = PlannedSubQuestion(sub_question_id="sq_1", question_span=PLAN_TEXT, route="data", query_plans=[ir],
                                  purposes=["headline_kpi"])
        rows, code = run_plan(runner, tenant_id=tenant_id, model_version=version,
                              payload={"plan": plan.model_dump(mode="json")}, as_of_date=number.data_cutoff)
        if code is not None:
            results.append(result(area, "not_run", code=code))
        elif not rows or (len(rows) == 1 and list(rows[0]) == [None]):
            results.append(result(area, "wrong"))        # no data
        elif len(rows) != 1 or len(rows[0]) != 1:
            results.append(result(area, "not_run", code="result_not_one_value"))
        elif isinstance(rows[0][0], Hidden):             # PRV-15: a count of very few people has no number here
            results.append(result(area, "not_run", code="small_group_hidden"))
        else:
            found = as_decimal(rows[0][0])
            results.append(result(area, "ok" if within(number.value, found, number.tolerance_pct) else "wrong", found))
    return results
