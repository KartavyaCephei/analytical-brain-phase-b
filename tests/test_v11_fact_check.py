"""v1.1 Task 10 (TXT-13 to TXT-16): the number check of a text against typed facts. Pure: no database, no engine.
The results are made up here; the facts come from the real build_facts. Expected results are written by hand."""
from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from babel.numbers import format_decimal, format_percent

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1, Rank
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.contracts.user import UserContext
from phase_b.flow import step_narrate
from phase_b.flow.b13_check import check_text, sentence_spans
from phase_b.flow.name_guard import is_protectable
from phase_b.flow.naming import ColumnInfo
from phase_b.flow.step_narrate import B13NumberCheck
from phase_b.flow.steps import ShapedRun
from phase_b.index import policy
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h
from tests.test_v11_facts import CAT, GUARDED, M, TYPES, YEAR, cats, compared, facts, measure, series, two_sides

US = LocaleConfig(babel_locale="en_US", currency_symbol="$")


def result(text, found, *, locale=US, names=None, questions=(), **kw):
    if names is None:
        names = frozenset(c for f in found for _, c in f.subject if is_protectable(c))
    r = check_text(text, found, locale=locale, names=names, question_numbers=questions, **kw)
    assert r.ok == (not r.failures)
    return r


def ok(text, found, **kw):
    return result(text, found, **kw).ok


NSE = facts(cats(("North", D(60)), ("South", D(30)), ("East", D(10))))
WARDS = facts(cats(("Ward 7B", D(60)), ("A2B", D(30)), ("3X", D(10))))
MONTHS = facts(series(D(10), D(25), D(5)))


# ---------- numbers and names (TXT-10, TXT-14) ----------
def test_right_numbers_beside_names_pass():
    assert ok("Ward 7B led with 60, a2b had 30 and 3X had 10.", WARDS)


@pytest.mark.parametrize("text", ["Ward 7B had 61.", "A2B had 2.", "Ward 7B had 7.", "Ward 9B had 60.", "7B had 60.",
                                  "There were 7 cases in Ward 7B."])
def test_an_invented_number_or_name_beside_a_name_fails(text):
    assert not ok(text, WARDS)


def test_a_sentence_that_breaks_off_fails():
    out = result("North had 60. South had 30... wait", NSE)
    assert [(f.reason, f.sentence) for f in out.failures] == [("unfinished_sentence", 1)]
    assert ok("Other ... had 60.", facts(cats(("Other ...", D(60)), ("South", D(30)))))


def test_every_category_with_digits_passes_and_a_wrong_number_beside_it_fails():
    pairs = [(f"{a} {i}{b}", D(1000 + 37 * i)) for i in range(1, 9) for a, b in (("Ward", "B"), ("Unit", "-X"), ("Q", ""))]
    found = facts(cats(*pairs))
    for name, value in pairs:
        assert ok(f"{name} had {value:,}.", found), name
        for wrong in (value + 1, value * 10, D(name.split()[1][0])):
            assert not ok(f"{name} had {wrong:,}.", found), (name, wrong)


@pytest.mark.parametrize("babel_locale", ["en_US", "de_DE", "en_IN"])
def test_the_format_of_the_tenant_passes_and_another_format_fails(babel_locale):
    value, found = 1234567.5, facts(cats(("North", D("1234567.5")), ("South", D("0.5"))))
    locale = LocaleConfig(babel_locale=babel_locale)
    for other in ("en_US", "de_DE", "en_IN"):
        text = f"North had {format_decimal(value, locale=other)}."
        assert ok(text, found, locale=locale) is (other == babel_locale), other


# ---------- category, period, side (TXT-14) ----------
@pytest.mark.parametrize("text", [
    "North had 60 and South had 30.", "North had 60, South 30 and East 10.", "60 in North and 30 in South.",
    "North (60) and South (30).", "North: 60; South: 30.", "With 60, North led.", "North led South by 30.",
    "North led with 60, followed by South with 30.", "North's 60 exceeded South's 30.", "- North: 60\n- South: 30",
    "North had 60 of the total of 100.", "Of the total 100, North had 60.", "North had 60% of the total.",
    "Across 3 groups, the total was 100.", "North led the 3 groups.", "The result was 30.", "North ranked 1st.",
    "South ranked 2nd with 30.", "North made up 60% of the 100 total.", "South is 20 ahead of East.",
    "North is 30 more than South.", "South came second. It had 30.", "Amount was 100, led by North (60)."])
def test_a_number_of_the_named_category_passes(text):
    assert ok(text, NSE)


@pytest.mark.parametrize("text", [
    "North had 30 and South had 60.", "30 in North and 60 in South.", "North (30) and South (60).",
    "With 30, North led.", "North had 100.", "North had a total of 100.", "North led, with 100.", "South led North with 60.",
    "North led East by 30.", "North had 30% of the total.", "North had 3.", "South had 2.", "South ranked 1st.",
    "Amount was 3.", "Across 30 groups, North led.", "North had 60%.\nSouth had 60%.",
    "North led South by 60.", "North had 60 more than South.", "South is 30 ahead of North.", "The total was 60.", "Amount was 60.",
    "North led. It had 30.", "North led. It was strong. It had 30.", "North led. However, it had 30.", "With 60, South followed North."])
def test_a_real_number_of_another_category_or_kind_fails(text):
    assert not ok(text, NSE)


def test_a_category_without_facts_is_still_a_named_subject():
    found = NSE[:4]                                                     # the limit cut the other facts
    assert not ok("West had 100.", found, subjects=[("Group", "West")])


@pytest.mark.parametrize("text,right", [
    ("Amount was 10 in January and 25 in February 2030.", True), ("In January 2030, Amount was 10.", True),
    ("Amount rose from 10 in January to 25 in February.", True), ("2030-02-01 had 25.", True),
    ("Amount rose by 15 from January to February 2030.", True), ("In 2030 the total was 40.", True),
    ("From January to March 2030 the total was 40.", True), ("From 1 to 31 January 2030 Amount was 10.", True),
    ("Amount was 25 in January and 10 in February 2030.", False), ("In January 2030, Amount was 25.", False),
    ("Amount was 5 in Feb 2030.", False), ("2030-03-01 had 25.", False), ("In January the total was 40.", False),
    ("In 2029 the total was 40.", False), ("In Q1 2030 Amount was 25.", False), ("In April Amount was 25.", False)])
def test_periods(text, right):
    assert ok(text, MONTHS) is right


RISING = facts(series(D(5), D(10), D(25)))
OPEN = facts(series(D(10), D(25), D(30), partial=["2030-03-01"]))


@pytest.mark.parametrize("text,right", [
    ("The value fell from 25 in February 2030 to 5 in March 2030.", True), ("The value rose from 25 in February 2030 to 5 in March 2030.", False),
    ("From 25 in February, the value fell to 5 in March.", True), ("The value, 25 in February, rose to 5 in March.", False),
    ("The value fell from 25 to 5.", True), ("The value rose from 25 to 5.", False), ("The value rose from 5 to 25.", False),
    ("The value rose from 10 to 25 and fell to 5 in March.", True), ("The value fell from 10 to 25 and rose to 5 in March.", False),
    ("The value rose to 25 in February before it fell to 5 in March.", True), ("A drop of 20 in February.", False),
    ("In February the value rose and in March it fell.", True), ("In February the value fell and in March it rose.", False),
    ("The value fell from January to March 2030.", True), ("The value rose from January to March 2030.", False),
    ("The value fell by 5 from January to March 2030.", True), ("The value fell by 20 from January to March 2030.", False),
    ("Overall, the value fell over the period.", True), ("Overall, the value increased over the period.", False),
    ("Overall, the value fell by 5.", True), ("Overall, the value fell by 20.", False), ("In 2030 the value rose.", False),
    ("The value grew steadily.", False), ("The value fell steadily.", False),
    ("The largest fall was in March 2030, by 20.", True), ("The largest fall was 20.", True), ("The value fell by 20 in March.", True),
    ("A fall of 20 came in March.", True), ("March brought a loss of 20 against February.", True), ("March saw a 20 drop.", True),
    ("The value rose by 20 in March.", False), ("The largest rise was in March 2030, by 20.", False),
    ("A rise of 20 came in March.", False), ("March saw a 20 gain.", False)])
def test_moves_of_a_trend(text, right):
    assert ok(text, MONTHS) is right


def test_every_pair_of_months_has_one_right_direction():
    months = ("January", "February", "March")
    for values in ((10, 25, 5), (5, 10, 25), (25, 10, 5), (7, 3, 4)):
        found = facts(series(*map(D, values)))
        for i, j in ((0, 1), (1, 2), (0, 2)):
            for word, up in (("rose", True), ("fell", False)):
                right = (values[j] > values[i]) is up
                assert ok(f"The value {word} from {values[i]} in {months[i]} to {values[j]} in {months[j]}.", found) is right
                assert ok(f"The value {word} from {months[i]} to {months[j]} 2030.", found) is right
                size = abs(values[j] - values[i])
                if j == i + 1 and size not in values:
                    assert ok(f"The value {word} from {months[i]} to {months[j]} 2030, by {size + 1}.", found) is False


def test_a_steady_move_needs_every_step():
    assert ok("The value grew steadily.", RISING) and not ok("The value fell steadily.", RISING)
    assert ok("The value rose from January to March 2030.", RISING)
    assert not ok("The value grew steadily.", facts(series(D(10), D(5), D(25))))
    assert not ok("The value grew steadily.", [f for f in RISING if f.value != 10])      # a step is not known


def test_an_open_bucket_ends_no_move():
    assert ok("Overall, the value rose.", OPEN) and ok("The value rose in February.", OPEN)
    for text in ("The value rose in March.", "The value rose from 25 in February to 30 in March.",
                 "The value rose from January to March 2030."):
        assert not ok(text, OPEN), text


def test_two_lists_of_the_same_length_belong_together():
    assert ok("South and East follow with 30 and 10.", NSE) and ok("North, South and East had 60, 30 and 10.", NSE)
    assert ok("In January and February the value was 10 and 25.", MONTHS)
    for text in ("South and East follow with 10 and 30.", "North, South and East had 60, 10 and 30.",
                 "South and East follow with 30, 10 and 60."):
        assert not ok(text, NSE), text


@pytest.mark.parametrize("text,right", [
    ("Group A had 60 against 50 in 2029.", True), ("A rose from 50 to 60.", True), ("A rose 20% compared with 2029.", True),
    ("A rose 20% and B fell 25%.", True), ("A rose by 10 (20%) to 60.", True), ("A rose by 10 (60%).", False), ("A had 50 in the previous period.", True),
    ("A had 50.", False), ("A fell from 60 to 50.", False), ("A had 60 in 2029.", False), ("A had 60 in the previous period.", False),
    ("A fell 20%.", False), ("A rose 25%.", False), ("A had 20%.", False), ("A had 10.", False), ("In 2029 A rose 20%.", False)])
def test_a_comparison_with_a_baseline(text, right):
    assert ok(text, facts(compared())) is right


def test_swapped_sides_and_measures_fail():
    found = two_sides()
    assert ok("Amount was 14 and Cost was 10.", found) and ok("V had 14 and W had 10.", found)
    assert not ok("Amount was 10 and Cost was 14.", found)
    assert not ok("V had 10 and W had 14.", found)
    assert not ok("Amount was 24.", found)              # the sum of the two sides


# ---------- numbers of the question (TXT-13) ----------
def test_a_number_of_the_question_passes_as_it_is():
    found = facts(cats(("North", D(60)), ("South", D(30)), ir={"rank": Rank(by=M, n=2)}))
    assert ok("The top 5 groups are shown.", found, questions={5})
    assert not ok("The top 5 groups are shown.", found) and not ok("It rose 5%.", found, questions={5})


def test_a_number_of_the_question_is_never_a_value():
    assert not ok("North had 75.", NSE, questions={75}) and not ok("Amount was 75.", NSE, questions={75})
    assert ok("North is above 50.", NSE, questions={50}) and not ok("South is above 50.", NSE, questions={50})
    assert ok("South and East are below 50.", NSE, questions={50}) and not ok("North had more than 75.", NSE, questions={75})
    assert ok("North led in the last 30 days.", NSE, questions={30})


def test_the_top_n_of_the_plan_is_only_a_count():
    assert ok("The top 7 groups are shown.", NSE, top_n={7}) and ok("The 7 groups are shown.", NSE, top_n={7})
    assert not ok("North had 7.", NSE, top_n={7}) and not ok("Amount was 7.", NSE, top_n={7})


# ---------- units ----------
def test_percent_and_points_have_the_scale_of_the_facts():
    found = facts(cats(("A", D("0.6")), ("B", D("0.5")), columns=[CAT, measure(unit="pct")]), m=TYPES["ratio"])
    assert ok("Alpha rate: 60%, which is a lead of 10 pp.", found) and ok("The gap is 10 percentage points.", found)
    assert ok("The rate was 60 percent.", found)
    assert not ok("The gap is 0.1 pp.", found) and not ok("The gap is 10%.", found) and not ok("The rate was 0.6.", found)


def test_an_amount_with_another_currency_fails():
    found = facts(cats(("North", D(60)), ("South", D(30)), columns=[CAT, measure(unit="EUR")]), m=GUARDED)
    assert ok("North had €60, South EUR 30.", found) and ok("North had 60 EUR.", found)
    for text in ("North had $60.", "North had USD 60.", "North had 60 USD.", "North had £60."):
        assert not ok(text, found), text


@pytest.mark.parametrize("text", ["North had 1.2 K.", "North had 1,234.", "North had more than 1.2 K."])
def test_scales(text):
    assert ok(text, facts(cats(("North", D("1234")), ("South", D(5)))))
    assert not ok(text, facts(cats(("North", D("1334")), ("South", D(5)))))


# ---------- identifiers ----------
def test_a_category_that_is_a_number_passes_only_exact_and_after_its_name():
    found = facts(cats(("00123", D(60)), ("100", D(30)), ("18-25", D(10))))
    assert ok("Group 00123 led with 60, and group 100 had 30.", found) and ok("Group 18-25 had 10.", found)
    for text in ("Group 123 had 60.", "The value was 00123.", "The value was 123.", "Amount was 18.", "Group 100 K had 30.",
                 "Group 100 had 60.", "Group 60 led."):
        assert not ok(text, found), text


# ---------- comparison words (TXT-15) ----------
def split(a, b):
    return facts(cats(("North", D(a)), ("South", D(b)), ("East", D(100 - a - b))))


def test_half_as_a_share():
    text = "North had about half of the total."
    assert ok(text, split(48, 40)) and not ok(text, split(30, 20))
    assert ok("In the first half of 2030, North led.", NSE)             # a half year is no amount
    assert 0 < LIMITS.comparison_tolerance < 1


@pytest.mark.parametrize("text,right", [
    ("North had twice as much as South.", True), ("South had half as much as North.", True), ("South had twice as much as North.", False),
    ("North had 60, twice South's 30.", True), ("North had 60, twice East's 10.", False),
    ("North had more than half of the total.", True), ("South had more than half of the total.", False),
    ("North had more than South.", True), ("South had more than North.", False), ("South had less than North.", True),
    ("North had more than 59.", True), ("North had more than 60.", False), ("North had more than 20.", False),
    ("South had less than 31.", True), ("South had less than 30.", False),
    ("North had the most.", True), ("South had the most.", False), ("East had the least.", True), ("North had the lowest value.", False),
    ("South was the second largest.", True), ("East was the second largest.", False), ("South led.", False),
    ("The largest value was 60.", True), ("The largest value was 30.", False), ("At least 3 groups are shown.", True)])
def test_comparison_words(text, right):
    assert ok(text, NSE) is right


@pytest.mark.parametrize("text,right", [
    ("A rose.", True), ("B rose.", False), ("B fell and A rose.", True), ("A did not rise.", False),
    ("A had the largest increase.", True), ("A rose about 20%.", True), ("B fell by more than 24%.", True),
    ("The increase in A was 20%.", True), ("A rose about 60%.", False), ("A rose by about 60.", False), ("A rose more than 55%.", False),
    ("A had a 60% increase.", False), ("The increase in A was 60%.", False), ("A had an increase of 10 (60%).", False), ("B fell by more than 25.5%.", False), ("B had the largest increase.", False)])
def test_up_and_down_without_a_number(text, right):
    assert ok(text, facts(compared())) is right


def test_up_or_down_fails_when_nothing_is_compared():
    assert not ok("North rose to 60.", NSE) and not ok("North rose 60%.", NSE)
    assert ok("North had up to 60, broken down by group.", NSE)


# ---------- raw names (TXT-16), sentences, odd texts ----------
def test_a_raw_column_name_fails():
    assert not ok("The ds.order_value was 60.", NSE, raw_names={"ds.order_value", "order_value"})
    assert not ok("Order_Value was 60.", NSE, raw_names={"order_value"})
    assert ok("The order value was 60.", NSE, raw_names={"order_value"})


def test_a_text_that_is_too_long_is_refused_before_the_check():
    r = result("x" * (LIMITS.max_checked_text_chars + 1), NSE)
    assert [f.reason for f in r.failures] == ["text_too_long"]


def test_a_failure_names_its_sentence():
    r = result("North had 60. Approx. 2.5 K, e.g. South had 30. East had 11.", NSE, questions={"2.5"})
    assert [f.sentence for f in r.failures if f.text == "11"] == [2]


def test_a_dot_in_a_name_an_amount_or_a_short_form_does_not_end_a_sentence():
    text = "St. A had 2.5 K, e.g. in May vs. June. Next one!\nThird"
    assert [text[a:b].strip() for a, b in sentence_spans(text)] == \
        ["St. A had 2.5 K, e.g. in May vs. June.", "Next one!", "Third"]


@pytest.mark.parametrize("text", ["", "No numbers here.", "\ufffc 60 \u202e", "(((", "North " * 400 + "had 60."])
def test_odd_texts_do_not_break_the_check(text):
    assert ok(text, NSE)


def test_without_facts_no_number_passes():
    assert not ok("Amount was 60.", []) and ok("There is no data yet.", [])


# ---------- the adapter ----------
def _card(rows, *, unit="u", run_id="r1", sub="q1", rank=None):
    """One described result (alpha model) with a made-up category column."""
    doc = h.clone(h.read_doc(FIXTURES / "alpha" / "model.yaml"))
    info = policy.get_model(doc)
    dim, mid = "events_a.region_code", "events_a.measure_a"
    ir = IRv1(view=next(iter(info.views)), measures=[mid], dimensions=[dim], rank=rank)
    run = QueryRun(run_id=run_id, sub_question_id=sub, purpose="breakdown", ir=ir, sql=None, params=None, statements=1,
                   rows_meta=RowsMeta(row_count=len(rows), truncated=False, grand_total=None), shape="category_breakdown",
                   status="ok")
    columns = [ColumnInfo(dim, dim, "Group", None, "dimension", None, None),
               ColumnInfo(mid, mid, "Amount", unit, "measure", None, YEAR)]
    shaped = ShapedRun(run, [{dim: c, mid: v} for c, v in rows], "", "Amount", unit, "Group", columns=columns)
    return SimpleNamespace(manifest=doc, user=UserContext(tenant_id="t", user_id="u", roles=["role_all"])), run, shaped


def test_the_step_uses_names_and_facts_of_the_result():
    ctx, run, sr = _card([("Ward 7B", 60.0), ("A2B", 30.0)])
    check = lambda text: B13NumberCheck().check(ctx, text, [run], {"r1": sr})
    assert check("Ward 7B had 60 and A2B had 30.")
    assert not check("Ward 7B had 30 and A2B had 60.") and not check("measure_a was 60.")


def test_the_step_checks_a_top_n_and_a_second_card():
    ctx, run, sr = _card([(f"Ward {i}B", 1000.0 - i) for i in range(70)], rank=Rank(by="events_a.measure_a", n=70))
    _, run2, sr2 = _card([("North", 5.0), ("South", 4.0)], run_id="r2", sub="q2")
    check = lambda text: B13NumberCheck().check(ctx, text, [run, run2], {"r1": sr, "r2": sr2})
    assert check("The top 70 are shown.") and check("North had 5.") and not check("The top 71 are shown.")


def test_a_result_with_columns_never_falls_back_to_the_row_values(monkeypatch):
    """Two currencies give no amount facts: the rows still hold the numbers, and the text must not state them."""
    ctx, run, sr = _card([("North", 5.0)])
    monkeypatch.setattr(step_narrate, "build_facts", lambda *a, **k: [])
    assert not B13NumberCheck().check(ctx, "North had 5.", [run], {"r1": sr})


def test_a_summary_over_a_data_card_and_a_why_card():
    ctx, run, sr = _card([("North", 60.0), ("South", 30.0)])
    steps = run.model_copy(update={"run_id": "w1", "sub_question_id": "why", "derived_metrics": {"diff": -7.0}})
    why = ShapedRun(steps, [], "", "Amount", None, None)
    check = lambda text: B13NumberCheck().check(ctx, text, [run, steps], {"r1": sr, "w1": why})
    assert check("North had 60. Amount fell by 7.")
    assert not check("North had 60. Amount fell by 8.") and not check("South had 60.") and not check("South led.")


def test_positions_stay_correct_for_the_repair():
    text = "St. A \u2212 no number. North had 61."
    r = result(text, NSE)
    assert [text[a:b].strip() for a, b in r.sentences][r.failures[0].sentence] == "North had 61."


@pytest.mark.parametrize("text,right", [
    ("North is above South.", True), ("South is above North.", False), ("North is 30 above South.", True),
    ("South is ahead of North.", False), ("South outperformed North.", False), ("East is below South.", True),
    ("North is below East.", False), ("East trails South.", True), ("South exceeded East.", True)])
def test_a_comparison_of_two_names_without_than_is_checked(text, right):
    assert ok(text, NSE) is right
