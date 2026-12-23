"""v1.1 Task 2 (CUR-1 to CUR-7): a number is never made from two currencies or units on a single view.

F-alpha only, synthetic names. `events_a.region_code` plays the currency column: it has five codes and blank rows.
Expected numbers come from hand-written SQL."""
from __future__ import annotations

import asyncio

import pytest

from phase_b.contracts.ir import Filter, IRv1, Rank, TimeRange
from phase_b.engine.cube import translate
from phase_b.engine.cube.process import CubeProcess
from phase_b.index import policy
from phase_b.s1.errors import LoaderRefusal
from phase_b.s1.loader import load
from phase_b.s1.runner import ReadOnlyRunner
from tests.fixtures import helpers as h
from tests.step3b_common import ctx, doc, engine_for, new_tenant, ref, user

AMOUNT, QTY, RATIO = "events_a.measure_a", "events_a.measure_b", "events_a.ratio_a"
CODE = "events_a.region_code"
KINDS = [("currency", "currency_column"), ("unit", "unit_column")]


def GuardValue(*a):                        # imported late, so that the engine tests run before the module exists
    from phase_b.engine import unit_guard
    return unit_guard.GuardValue(*a)


def check_rows(kind, rows, *, one_for_all):
    from phase_b.engine import unit_guard
    return unit_guard.check_rows(kind, [GuardValue(*r) for r in rows], one_for_all=one_for_all)


def needs_one_unit(ir):
    from phase_b.engine import unit_guard
    return unit_guard.needs_one_unit(ir)


# ================================================================ the check itself (no database)
def test_two_currencies_in_one_row_are_refused():
    assert check_rows("currency", [("EUR", "USD", 0)], one_for_all=False).code == "mixed_currency"


def test_case_and_spaces_are_the_same_currency():
    r = check_rows("currency", [("usd ", "USD", 0)], one_for_all=False)
    assert r.code is None and r.row_units == ("USD",)


def test_breakdown_may_have_one_currency_per_row_but_a_rank_may_not():
    rows = [("EUR", "EUR", 0), ("USD", "USD", 0)]
    ok = check_rows("currency", rows, one_for_all=False)
    assert ok.code is None and ok.row_units == ("EUR", "USD")
    assert check_rows("currency", rows, one_for_all=True).code == "mixed_currency"


@pytest.mark.parametrize("value", [("USD", "USD", 2), (None, None, 3), (" ", " ", 0)])
def test_a_blank_currency_is_unknown(value):
    assert check_rows("currency", [value], one_for_all=False).code == "unknown_currency"


def test_two_currencies_and_a_blank_are_mixed():
    assert check_rows("currency", [("EUR", "USD", 1)], one_for_all=False).code == "mixed_currency"


def test_units_have_their_own_codes():
    assert check_rows("unit", [("KG", "TON", 0)], one_for_all=False).code == "mixed_unit"
    assert check_rows("unit", [("KG", "KG", 1)], one_for_all=False).code == "unknown_unit"


def test_no_rows_is_not_a_refusal():
    r = check_rows("currency", [], one_for_all=True)
    assert r.code is None and r.row_units == ()


def _ir(**kw) -> IRv1:
    kw.setdefault("measures", [AMOUNT])
    kw.setdefault("time", TimeRange(kind="all_time"))
    return IRv1(view="view_a", **kw)


def test_which_questions_need_one_currency_for_all_rows():
    assert not needs_one_unit(_ir(dimensions=[CODE]))
    assert not needs_one_unit(_ir(dimensions=[CODE], order_by=[(CODE, "asc")], limit=3))
    assert needs_one_unit(_ir(dimensions=[CODE], order_by=[(AMOUNT, "desc")]))
    assert needs_one_unit(_ir(dimensions=[CODE], rank=Rank(by=AMOUNT, n=3)))
    assert needs_one_unit(_ir(dimensions=[CODE], limit=3))            # cut in the default order: by value


def test_the_offer_names_the_column_only_when_the_user_may_see_it():
    from phase_b.engine import unit_guard
    info = policy.get_model(_guarded())
    assert unit_guard.offer("mixed_currency", info, {CODE}, _ir()) == "Show it by Region code."
    assert unit_guard.offer("mixed_currency", info, set(), _ir()) is None
    assert unit_guard.offer("unknown_currency", info, {CODE}, _ir()) is None


def test_the_fixed_unit_is_only_for_a_measure_without_a_guard_column():
    from phase_b.engine import unit_guard
    assert unit_guard.shown_unit({}, AMOUNT, "unit_a") == "unit_a"
    assert unit_guard.shown_unit({AMOUNT: ("EUR", "EUR")}, AMOUNT, "unit_a") == "EUR"
    assert unit_guard.shown_unit({AMOUNT: ("EUR", "USD")}, AMOUNT, "unit_a") is None


# ================================================================ publish
def _guarded(column: str = "region_code", field: str = "currency_column", measures=("measure_a",)) -> dict:
    d = doc("alpha")
    for m in measures:
        h.ext_data(h.metric(d, "events_a", m))[field] = column
    return d


@pytest.mark.parametrize("field", ["currency_column", "unit_column"])
@pytest.mark.parametrize("column", ["no_such_field", "area"])       # area: a field of ANOTHER dataset
def test_publish_refuses_a_guard_column_that_is_not_in_the_dataset(fixture_alpha, field, column):
    with pytest.raises(LoaderRefusal) as e:
        load(_guarded(column, field), ReadOnlyRunner(fixture_alpha, budget=500))
    assert e.value.code == "guard_column_not_found"


def test_publish_accepts_a_guard_column_of_the_dataset(fixture_alpha):
    load(_guarded(), ReadOnlyRunner(fixture_alpha, budget=500))


# ================================================================ the Cube model
def test_the_guard_ignores_case_and_spaces_before_min_and_max():
    """With min / max on the raw text, 'eur' can hide between 'USD' and 'usd'."""
    plain, guarded = translate.to_cube_model(doc("alpha")), translate.to_cube_model(_guarded())
    added = "\n".join(x for x in guarded.splitlines() if x not in plain.splitlines()).upper()
    assert "UPPER(" in added and "TRIM(" in added


# ================================================================ the real engine
@pytest.fixture(scope="module")
def proc(fixture_alpha):
    p = CubeProcess(fixture_alpha).start()
    try:
        yield p
    finally:
        p.stop()


@pytest.fixture
def run(proc, pb_db, fixture_alpha):
    eng, runner = engine_for(proc, fixture_alpha, pb_db)

    def go(d: dict, ir: IRv1, role: str = "role_all", tenant: str | None = None):
        if tenant is None:
            tenant = new_tenant()
            eng.register(tenant, 1, d)
        go.tenant, go.engine = tenant, eng
        return asyncio.run(eng.run(ir, user(tenant, role), ctx(tenant, policy_hash=f"policy_{role}")))

    try:
        yield go
    finally:
        runner.close()


def _codes(*values) -> list[Filter]:
    return [Filter(member=CODE, op="in", values=list(values))]


def _refused(res, code: str) -> None:
    assert (res.status, res.error_code, res.rows) == ("not_covered", code, [])


@pytest.mark.parametrize("kind,field", KINDS)
@pytest.mark.parametrize("measure,name", [(AMOUNT, "measure_a"), (RATIO, "ratio_a")])
def test_a_total_over_several_currencies_is_refused(run, kind, field, measure, name):
    _refused(run(_guarded(field=field, measures=(name,)), _ir(measures=[measure])), f"mixed_{kind}")


def test_one_currency_gives_the_hand_written_total(run, fixture_alpha):
    res = run(_guarded(), _ir(filters=_codes("code_1")))
    want = ref(fixture_alpha, "SELECT SUM(amount_a) FROM wh_a.events_a WHERE region_code = 'code_1'")
    assert res.status == "ok" and res.columns == [AMOUNT] and res.rows == want
    assert res.row_units == {AMOUNT: ("CODE_1",)}


def test_group_by_currency_gives_one_correct_row_each(run, fixture_alpha):
    res = run(_guarded(), _ir(dimensions=[CODE], filters=_codes("code_1", "code_2", "code_3")))
    want = ref(fixture_alpha, "SELECT region_code, SUM(amount_a) FROM wh_a.events_a "
                              "WHERE region_code IN ('code_1', 'code_2', 'code_3') GROUP BY 1")
    assert res.status == "ok" and set(res.columns) == {CODE, AMOUNT}
    c, a = res.columns.index(CODE), res.columns.index(AMOUNT)
    assert {r[c]: r[a] for r in res.rows} == dict(want)
    assert res.row_units == {AMOUNT: tuple(r[c].upper() for r in res.rows)}


def test_a_breakdown_by_something_else_is_refused(run):
    _refused(run(_guarded(), _ir(dimensions=["segments_a.seg_name"], filters=_codes("code_1", "code_2"))),
             "mixed_currency")


@pytest.mark.parametrize("extra", [dict(order_by=[(AMOUNT, "desc")]), dict(rank=Rank(by=AMOUNT, n=2))])
def test_an_order_by_value_across_currencies_is_refused(run, extra):
    _refused(run(_guarded(), _ir(dimensions=[CODE], filters=_codes("code_1", "code_2"), **extra)), "mixed_currency")


def test_blank_currency_rows_are_refused(run):
    _refused(run(_guarded(), _ir(filters=[Filter(member=CODE, op="is_null", values=[])])), "unknown_currency")


def _one_code_role(d: dict) -> dict:
    grant = next(g for g in h.tenant(d)["row_grants"] if g["role"] == "role_a")
    grant["values"] = ["code_1"]
    return d


def test_the_guard_sees_only_the_rows_of_the_user(run, fixture_alpha):
    d = _one_code_role(_guarded())
    res = run(d, _ir(), role="role_a")
    want = ref(fixture_alpha, "SELECT SUM(amount_a) FROM wh_a.events_a WHERE region_code = 'code_1'")
    assert res.status == "ok" and res.rows == want
    _refused(run(d, _ir(), role="role_all", tenant=run.tenant), "mixed_currency")


def test_a_number_keeps_its_currency_when_the_currency_column_is_blocked(run):
    """Owner, 22 Dec 2026: an amount without its currency can mislead, so the currency stays; the column does not."""
    d = _one_code_role(_guarded())
    next(r for r in h.tenant(d)["roles"] if r["name"] == "role_a")["column_blocks"] = [CODE]
    res = run(d, _ir(), role="role_a")
    assert (res.status, res.columns, res.row_units) == ("ok", [AMOUNT], {AMOUNT: ("CODE_1",)})


def test_a_refusal_never_holds_the_guard_column_or_its_values(run, caplog):
    d = _guarded()
    next(r for r in h.tenant(d)["roles"] if r["name"] == "role_all")["column_blocks"] = [CODE]
    res = run(d, _ir())
    _refused(res, "mixed_currency")
    said = " ".join([*res.columns, *res.notes, str(res.row_units), caplog.text])
    assert "region_code" not in said and "code_1" not in said.lower()


def test_a_cached_result_is_checked_too(run):
    d = _guarded()
    first = run(d, _ir())
    again = run(d, _ir(), tenant=run.tenant)
    _refused(first, "mixed_currency")
    _refused(again, "mixed_currency")
    assert again.from_cache


def test_a_measure_without_a_guard_column_keeps_its_v1_sql(run):
    sqls = []
    for d in (doc("alpha"), _guarded()):
        res = run(d, _ir(measures=[QTY], dimensions=["segments_a.seg_name"]))
        assert res.status == "ok" and res.row_units == {}
        sqls.append(res.sql)
    assert sqls[0] == sqls[1]


def test_a_mixed_run_with_one_unguarded_measure_is_refused_whole(run):
    _refused(run(_guarded(), _ir(measures=[QTY, AMOUNT])), "mixed_currency")
