"""v1.1 Task 11 (TXT-17 to TXT-19, 7.5): removing failed sentences and writing the numbers of facts. Pure."""
from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest

from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow import fmt
from phase_b.flow.b13_check import CheckFailure, check_text
from phase_b.flow.facts import Fact
from phase_b.flow.text_repair import drop_failed, drop_parts, fill_markers, number_text, split_sentences
from tests.test_v11_facts import cats, facts

US = LocaleConfig(babel_locale="en_US", currency_symbol="$")
NSE = facts(cats(("North", D(60)), ("St. A", D(30)), ("East", D(10))))


def dropped(text, found=NSE):
    r = check_text(text, found, locale=US, names=frozenset())
    return drop_failed(text, r.failures, r.sentences)


# ---------- sentences ----------
def test_a_decimal_and_a_short_form_do_not_split_a_sentence():
    assert [s.strip() for s in split_sentences("A had 2.5 K, e.g. in May. B had 3.")] == \
        ["A had 2.5 K, e.g. in May.", "B had 3."]


@pytest.mark.parametrize("text,left", [
    ("North had 60. East had 11.", "North had 60."),
    ("East had 11. North had 60.", "North had 60."),
    ("East had 11. This is a lot. North had 60.", "North had 60."),
    ("East had 11. However, that is little. It is the last one. North had 60.", "North had 60."),
    ("East had 11. In all, its value is small. North had 60.", "North had 60."),        # "its": of the removed one
    ("- North: 60\n- East: 11\n- St. A: 30", "- North: 60\n- St. A: 30"),
    ("North had 60. The others were:\n- East: 11", "North had 60."),                    # no heading without its list
    ("Then St. A had 30. East had 11.", "Then St. A had 30."),                          # the dot of a name ends nothing
    ("East had 11.", None)])
def test_only_the_failed_sentence_and_what_points_back_to_it_go(text, left):
    assert dropped(text) == left


def test_a_failure_without_a_place_removes_the_whole_text():
    assert drop_failed("North had 60.", [], []) is None
    assert drop_failed("North had 60.", [CheckFailure("", "x")], []) is None


def test_parts_of_a_list():
    assert drop_parts(["A.", "This too.", "B."], {0}) == ["B."] and drop_parts(["A.", "B."], set()) == ["A.", "B."]


# ---------- numbers ----------
def fact(value, unit=None, kind="value", **kw):
    return Fact(**{**dict(id="x", kind=kind, value=D(str(value)), unit=unit, measure="Amount", subject=(), period=None,
                          side=None, run_id="r1", label=None), **kw})


@pytest.mark.parametrize("found,locale,text", [
    (fact(1234567), "en_US", "1.23 M"), (fact(1234), "en_US", "1,234"), (fact("0.125"), "en_US", "0.13"),
    (fact("1234.5"), "de_DE", "1.234,5"), (fact("0.6", "pct"), "en_US", "60%"), (fact("0.1", "pp", "diff"), "en_US", "10 pp"),
    (fact(-20, None, "diff"), "en_US", "20"), (fact("-0.25", "pct", "pct_change"), "en_US", "25%"),
    (fact(-20), "en_US", "-20"), (fact(12, "minutes"), "en_US", "12 minutes"), (fact(5, "USD"), "en_US", "$5"),
    (fact(-5, "USD"), "en_US", "-5 USD"), (fact(1, None, "rank"), "en_US", "1st"), (fact(12, None, "rank"), "en_US", "12th"),
    (fact(22, None, "rank"), "en_US", "22nd"), (fact(20000, None, "row_count"), "en_US", "20,000"),
    (fact("0.0004", "pct"), "en_US", "0.04%"), (fact("0.00001234"), "en_US", "0.000012")])
def test_how_a_fact_is_written(found, locale, text):
    assert number_text(found, LocaleConfig(babel_locale=locale)) == text


def test_the_currency_follows_the_setting_of_the_tenant():
    locale = LocaleConfig(babel_locale="de_DE", currency_symbol="EUR", currency_placement="suffix")
    assert number_text(fact("1200.5", "EUR"), locale) == "1.200,5 EUR"


def test_markers_become_the_numbers_and_an_unknown_marker_stays_to_be_refused():
    found = [fact("0.6", "pct"), fact(5, "USD"), fact(-20, None, "diff")]
    assert fill_markers("A had {f1} and { f2 }, down by {f3}.", found, US) == "A had 60% and $5, down by 20."
    assert fill_markers("A had {f1}% and ${f2}.", found, US) == "A had 60% and $5."          # the unit is never doubled
    text = fill_markers("A had {f9}.", found, US)
    assert text == "A had {f9}." and not check_text(text, found, locale=US, names=frozenset()).ok


# ---------- periods ----------
@pytest.mark.parametrize("a,b,locale,text", [
    (date(2030, 2, 1), date(2030, 3, 1), "en_US", "February 2030"), (date(2030, 1, 1), date(2031, 1, 1), "en_US", "2030"),
    (date(2030, 1, 1), date(2030, 4, 1), "en_GB", "January 2030 to March 2030"), (date(2030, 2, 1), date(2030, 3, 1), "de_DE", "Februar 2030"),
    (date(2030, 2, 5), date(2030, 2, 6), "en_GB", "5 February 2030"),
    (date(2030, 2, 5), date(2030, 2, 8), "en_GB", "5 February 2030 to 7 February 2030")])
def test_a_period_in_words(a, b, locale, text):
    assert fmt.period((a, b), LocaleConfig(babel_locale=locale)) == text
