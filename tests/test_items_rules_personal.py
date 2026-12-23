"""Business rules that calculate on personal data (RUL-23 with PRV-6 to PRV-8, PRV-13 to PRV-19, PRV-26): the rule is
evaluated on the key of a person, the key never leaves the engine, a list shows the masked text and a small count is
replaced. Data: tests/fixtures/rules_world. Active in November 2025: K1, K2, K4 and K5 with 3 orders each; K1 and K2
have the same name."""
from __future__ import annotations

import pytest

from phase_b.contracts.ir import Rank
from phase_b.engine.hidden import Fewer
from tests.fixtures import helpers as h
from tests.test_items_rules import CUSTOMERS, O, ORDERS, REGION, cephei, dsn, model, number, question, world  # noqa: F401

NAME, REF = O + "customer_name", O + "customer_ref"
NEEDS_KEY = ("A list by this personal data is not available, because people with the same name could not be kept apart.")


def people(entity: str = REF, *, size: int = 1, pii: str = "mask", key: bool = True, value: int = 3, area=True) -> dict:
    """The name is protected and customer_ref is its key; `entity`: the entity of the rule."""
    doc = model()
    h.dim_ext(doc, "r_orders", "customer_name").update(
        {"pii": pii, "mask_form": "first_letter", **({"person_key": "customer_ref"} if key else {})})
    top = cephei(doc)
    top["tenant"]["min_group_size"] = size
    rule = next(r for r in top["calculated_rules"] if r["name"] == "active customers")
    rule.update(entity=entity, value=value)
    if not area:                                    # the key is no member of the area
        for v in top["views"]:
            v["dimensions"] = [d for d in v["dimensions"] if d != REF]
        top["calculated_rules"] = [rule]
        top["tenant"]["roles"] = [r for r in top["tenant"]["roles"] if r["name"] != "no_customer"]
    return doc


def text(res) -> str:
    return repr((res.rows, res.columns, res.notes, res.notice))


@pytest.mark.parametrize("doc", [people(), people(NAME), people(NAME, pii="allow_aggregate_only"),
                                 people(NAME, area=False), people(NAME, pii="allow_aggregate_only", area=False)],
                         ids=["key", "masked_name", "counted_name", "masked_name_key_not_in_area",
                              "counted_name_key_not_in_area"])
def test_a_small_count_of_a_rule_is_replaced(world, doc):
    """RUL-23 PRV-13 PRV-15: 4 active customers are "fewer than 5", in total and in each group."""
    res = world.ask(question(), doc=doc)
    assert res.status == "ok" and res.columns == [CUSTOMERS]
    assert [r[0] for r in res.rows] == ["fewer than 5"] and isinstance(res.rows[0][0], Fewer)
    by = world.ask(question(dimensions=[REGION]), doc=doc)
    assert {str(r[by.columns.index(CUSTOMERS)]) for r in by.rows} == {"fewer than 5"}


@pytest.mark.parametrize("entity", [REF, NAME])
def test_a_count_that_is_large_enough_or_zero_is_shown(world, entity):
    """PRV-14 PRV-15."""
    assert number(world.ask(question(), doc=people(entity, size=4))) == 4
    assert number(world.ask(question(), doc=people(entity, value=99))) == 0


@pytest.mark.parametrize("entity", [REF, NAME])
def test_the_rule_counts_people_and_not_names(world, entity):
    """RUL-23: at least 4 orders: nobody. Wrong build (by the name): Ann Bell with 6."""
    doc = people(entity, value=4)
    assert number(world.ask(question(), doc=doc)) == 0
    assert number(world.ask(question(ORDERS), doc=doc)) == 0


@pytest.mark.parametrize("entity", [REF, NAME])
def test_other_numbers_stay(world, entity):
    """A number that counts no people is not replaced."""
    assert number(world.ask(question(ORDERS), doc=people(entity))) == 12


@pytest.mark.parametrize("entity", [REF, NAME])
@pytest.mark.parametrize("more", [{}, {"rank": Rank(by=ORDERS, n=10)}, {"order_by": [(ORDERS, "desc")]}],
                         ids=["plain", "top", "ordered"])
def test_a_list_of_the_people_of_a_rule_is_masked(world, entity, more):
    """RUL-23 PRV-6 PRV-7: one row for each person, no key and no name."""
    res = world.ask(question(ORDERS, dimensions=[NAME], **more), doc=people(entity))
    assert res.status == "ok" and sorted(res.columns) == sorted([NAME, ORDERS])
    at, n = res.columns.index(NAME), res.columns.index(ORDERS)
    assert sorted((r[at], int(r[n])) for r in res.rows) == [("A•••", 3), ("A•••", 3), ("N•••", 3), ("N•••", 3)]
    assert not any(x in text(res) for x in ("Ann", "Name K", "K1", "K2", "K4", "K5"))


@pytest.mark.parametrize("entity", [REF, NAME])
def test_a_trend_of_masked_people(world, entity):
    """PRV-26: the dates are in order."""
    from tests.test_items_rules import period
    res = world.ask(question(ORDERS, dimensions=[NAME], time=period((10, 1), (12, 1)), time_grain="month"),
                    doc=people(entity))
    assert res.status == "ok" and len(res.rows) == 4 and "K1" not in text(res)


@pytest.mark.parametrize("split, doc", [(REF, people()), (NAME, people(NAME, pii="allow_aggregate_only"))],
                         ids=["key", "counted_name"])
def test_a_column_that_is_only_counted_is_never_a_split(world, split, doc):
    """PRV-8 PRV-21, also when it is the entity of the rule."""
    res = world.ask(question(ORDERS, dimensions=[split]), doc=doc)
    assert (res.status, res.error_code, res.rows) == ("not_covered", "personal_data_count_only", [])


@pytest.mark.parametrize("pii", ["mask", "allow_aggregate_only"])
def test_a_rule_on_a_name_without_a_key_is_refused(world, pii):
    """RUL-23."""
    res = world.ask(question(ORDERS), doc=people(NAME, pii=pii, key=False))
    assert (res.status, res.error_code, res.notice) == ("not_covered", "masked_list_needs_key", NEEDS_KEY)


def test_the_statement_is_marked_so_that_it_is_never_cached(world):
    """PRV-19."""
    assert world.compile(question(), doc=people()).personal is not None
    assert world.compile(question(ORDERS, dimensions=[NAME]), doc=people(NAME)).personal is not None
    assert world.compile(question()).personal is None


def test_a_confirmed_number_of_a_small_group_is_not_called_wrong():
    """CNF-8 with PRV-15: the check cannot read a hidden count. It still blocks, with the reason."""
    from datetime import date

    from phase_b.contracts.beside import ConfirmedNumber
    from phase_b.index import policy
    from phase_b.offline.confirmed import _check_number

    class Runner:
        def run(self, **call):
            return {"columns": [CUSTOMERS], "rows": [[Fewer("fewer than 5")]]}

    number = ConfirmedNumber.model_construct(measure=CUSTOMERS, filters=[], start=date(2025, 11, 1), end=date(2025, 12, 1),
                                             data_cutoff=date(2025, 12, 1), value=4, tolerance_pct=0)
    found = _check_number(policy.get_model(people()), "n1", number, Runner(), "t", 1)
    assert found and {(r.status, r.code, r.found) for r in found} == {("not_run", "small_group_hidden", None)}


def test_a_problem_text_with_a_glossary_word_of_a_hidden_member_is_found():
    """HON-22 with SRP-30: the glossary words are names of the member too."""
    from phase_b.flow import problems
    from phase_b.index import policy
    from tests.fixtures.companies import load_company
    info = policy.get_model(load_company("multi_country", None, items=True).model)
    assert problems._hidden_names(info, {"trade_entries.trade_value"}).search("The turnover of May is too low")
