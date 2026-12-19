"""Follow-up Q3 (non-ISO dates and times exempt in the tenant locale) and Q4 (direction words).

B13 fails closed (coordinator decision after the opus review): a wrong number must never pass.
- Yearless purely numeric dates (3/4, 12/31, 31.12.) are NOT exempt; their numbers are checked.
- Yearless month-name dates (March 12, 12. Maerz) are exempt only when the day lies in the card's date range.
- Times are exempt only with a marker (AM/PM, Uhr, h, at, um); no grain finer than day exists in the IR.
- Every year from the first to the last subtitle year is allowed.
- A negation before a direction word cancels it; an explicit sign must agree with the direction word.
"""
from dataclasses import replace
from datetime import date, datetime

import pytest
from babel.dates import format_date, format_skeleton
from babel.numbers import format_decimal, format_percent

from tests.fixtures.world4e_check import source, world


@pytest.fixture(params=['alpha', 'beta'])
def locale(request):
    return world(request.param)


def check(text, sources, locale, **kwargs):
    from phase_b.flow.b13_check import check_card
    defaults = dict(units={'measure': 'm'}, raw_id_dims={'code'}, question_numbers={3, 5})
    defaults.update(kwargs)
    return check_card(text, sources, locale=locale, **defaults).ok


def dated(value=42, subtitle='2025-01-01 to 2025-12-31'):
    return replace(source(value), subtitle=subtitle)


D = date(2025, 12, 31)


# ---- Q3 dates ----
@pytest.mark.parametrize('style', ['short', 'medium', 'long'])
def test_date_styles_exempt(locale, style):
    text = f'On {format_date(D, format=style, locale=locale.babel_locale)} we sold {format_decimal(42, locale=locale.babel_locale)}'
    assert check(text, [dated()], locale)


@pytest.mark.parametrize('skeleton', ['MMMd', 'MMMMd'])
def test_month_name_date_without_year_exempt_in_range(locale, skeleton):
    text = f'On {format_skeleton(skeleton, D, locale=locale.babel_locale)} we sold 42'
    assert check(text, [dated()], locale)


@pytest.mark.parametrize('skeleton', ['Md', 'MMMd', 'MMMMd'])
def test_date_without_year_checked_without_range(locale, skeleton):
    text = f'On {format_skeleton(skeleton, D, locale=locale.babel_locale)} we sold 42'
    assert not check(text, [source(42)], locale)


@pytest.mark.parametrize('skeleton', ['yMMM', 'yMMMM', 'yM'])
def test_month_year_exempt(locale, skeleton):
    text = f'In {format_skeleton(skeleton, D, locale=locale.babel_locale)} we sold 42'
    assert check(text, [dated()], locale)


@pytest.mark.parametrize('skeleton', ['yQQQ', 'yQQQQ'])
def test_quarter_exempt(locale, skeleton):
    text = f'In {format_skeleton(skeleton, D, locale=locale.babel_locale)} we sold 42'
    assert check(text, [dated()], locale)


def test_en_us_examples():
    loc = world('alpha')
    for text in ['12/31/2025 had 42', 'Dec 31 had 42', 'Dec 31, 2025 had 42',
                 'Q4 2025 had 42', 'at 10:30 we had 42']:
        assert check(text, [dated()], loc), text


def test_de_de_examples():
    loc = world('beta')
    for text in ['31.12.2025 hatte 42', '31.12.25 hatte 42']:
        assert check(text, [dated()], loc), text
    # Owner round 2 (v1 is English-only): German time markers (um, Uhr) were removed, so a bare time is checked.
    assert not check('um 10:30 hatte 42', [dated()], loc)


def test_year_outside_card_range_fails(locale):
    text = f'On {format_date(date(2019, 12, 31), format="medium", locale=locale.babel_locale)} we sold 42'
    assert not check(text, [dated()], locale)


def test_year_in_question_ok(locale):
    text = f'On {format_date(date(2019, 12, 31), format="medium", locale=locale.babel_locale)} we sold 42'
    assert check(text, [dated()], locale, question_numbers={3, 5, 2019})


def test_year_without_provenance_fails(locale):
    text = f'On {format_date(D, format="medium", locale=locale.babel_locale)} we sold 42'
    assert not check(text, [source(42)], locale)


@pytest.mark.parametrize('text', ['13/45 had 42', '45.13. hatte 42', '2/30 had 42', '31.02.2025 had 42', '25:61 had 42'])
def test_invalid_date_still_checked(text):
    loc = world('beta' if '.' in text else 'alpha')
    assert not check(text, [dated()], loc)


def test_date_does_not_hide_wrong_number(locale):
    text = f'On {format_date(D, format="short", locale=locale.babel_locale)} we sold 43'
    assert not check(text, [dated()], locale)


@pytest.mark.parametrize('skeleton', ['Hm', 'hm'])
def test_time_exempt(locale, skeleton):
    text = f'At {format_skeleton(skeleton, datetime(2025, 12, 31, 10, 30), locale=locale.babel_locale)} we sold 42'
    assert check(text, [source(42)], locale)


# ---- Q4 direction words ----
def pct(value, locale):
    return format_percent(value, locale=locale.babel_locale)


def pct_source(value):
    return source(42, derived={'pct_diff:measure': value})


PCT = dict(units={'measure': 'm', 'pct_diff:measure': 'pct'})


@pytest.mark.parametrize('word', ['down', 'fell', 'dropped', 'declined', 'decreased by', 'Down'])
def test_down_words_match_negative(word):
    loc = world('alpha')
    assert check(f'Sales {word} {pct(0.05, loc)}', [pct_source(-0.05)], loc, **PCT)


@pytest.mark.parametrize('word', ['up', 'rose', 'grew', 'increased by', 'climbed'])
def test_up_words_match_positive(word):
    loc = world('alpha')
    assert check(f'Sales {word} {pct(0.05, loc)}', [pct_source(0.05)], loc, **PCT)


@pytest.mark.parametrize('word,value', [('up', -0.05), ('rose', -0.05), ('down', 0.05), ('fell', 0.05),
                                        ('decreased by', 0.05), ('increased by', -0.05)])
def test_wrong_direction_fails(word, value):
    loc = world('alpha')
    assert not check(f'Sales {word} {pct(0.05, loc)}', [pct_source(value)], loc, **PCT)


def test_bare_percent_vs_negative_fails(locale):
    assert not check(pct(0.05, locale), [pct_source(-0.05)], locale, **PCT)


def test_decreased_by_plain_number():
    loc = world('alpha')
    assert check('decreased by 7', [source(-7)], loc)
    assert not check('decreased by 7', [source(7)], loc)
    assert not check('7', [source(-7)], loc)


def test_direction_word_must_be_directly_before():
    loc = world('alpha')
    assert not check('down in the quarter, 5%', [pct_source(-0.05)], loc, **PCT)


def test_german_direction_words():
    loc = world('beta')
    # Owner round 2 (v1 is English-only): German direction words were removed, so there is no direction
    # logic for them: the number is checked with its plain sign. "um 5 % gesunken" vs -0.05 now fails.
    assert not check(f'Umsatz sank um {pct(0.05, loc)}', [pct_source(-0.05)], loc, **PCT)
    assert check(f'Umsatz stieg um {pct(0.05, loc)}', [pct_source(0.05)], loc, **PCT)
    assert not check(f'Umsatz stieg um {pct(0.05, loc)}', [pct_source(-0.05)], loc, **PCT)


# ---- fail-closed rules ----
@pytest.mark.parametrize('text,name', [('3/4 of sales had 42', 'alpha'), ('12/31 had 42', 'alpha'),
                                       ('31.12. hatte 42', 'beta'), ('3.4. hatte 42', 'beta')])
def test_yearless_numeric_date_is_checked(text, name):
    assert not check(text, [dated()], world(name))


def test_yearless_numeric_share_vs_card():
    loc = world('alpha')
    assert not check('3/4 of sales', [source(42, derived={'share': 0.40})], loc)


def test_yearless_numeric_date_numbers_are_checked_individually():
    loc = world('alpha')
    assert check('12/31 had 42', [dated(), source(12), source(31)], loc)


def june():
    return dated(9, '2025-06-01 to 2025-06-30')


def test_month_name_day_outside_range_fails(locale):
    text = f'In {format_skeleton("MMMMd", date(2025, 3, 12), locale=locale.babel_locale)} stores opened 9'
    assert not check(text, [june()], locale)
    text = f'In {format_skeleton("MMMMd", date(2025, 3, 12), locale=locale.babel_locale)} 12 stores opened'
    assert not check(text, [june()], locale)


def test_month_name_day_inside_range_ok(locale):
    text = f'On {format_skeleton("MMMMd", date(2025, 6, 12), locale=locale.babel_locale)} we sold 9'
    assert check(text, [june()], locale)


def test_en_in_march_12_stores():
    assert not check('In March 12 stores opened', [june()], world('alpha'))


def test_de_ch_number_with_trailing_dot_is_checked():
    from phase_b.contracts.s1_ext import LocaleConfig
    loc = LocaleConfig(babel_locale='de_CH', currency_symbol='$', compact_scales=[(1000, 'K')])
    assert not check('Umsatz betrug 12.5.', [dated()], loc)


def test_de_de_12_5_still_fails():
    assert not check('Umsatz betrug 12.5.', [dated()], world('beta'))


@pytest.mark.parametrize('text,name', [('ratio 10:30', 'alpha'), ('score 3:15', 'alpha'), ('Quote 10:30', 'beta')])
def test_time_without_marker_is_checked(text, name):
    assert not check(text + ' had 42', [dated()], world(name))


@pytest.mark.parametrize('text,name', [('10:30 pm we sold 42', 'alpha'), ('at 10:30 we sold 42', 'alpha'),
                                       ('10:30 h we sold 42', 'alpha')])
def test_time_with_marker_exempt(text, name):
    assert check(text, [dated()], world(name))


def test_negation_cancels_direction():
    loc = world('alpha')
    assert not check('Sales not down 5%', [pct_source(-0.05)], loc, **PCT)
    assert check('Sales not down 5%', [pct_source(0.05)], loc, **PCT)


def test_german_negation_cancels_direction():
    loc = world('beta')
    for neg in ('nicht', 'kein', 'keine'):
        assert not check(f'Umsatz {neg} gesunken um {pct(0.05, loc)}', [pct_source(-0.05)], loc, **PCT)


def test_explicit_sign_contradicting_direction_fails():
    loc = world('alpha')
    assert not check('Sales fell +5%', [pct_source(0.05)], loc, **PCT)
    assert not check('Sales rose -5%', [pct_source(-0.05)], loc, **PCT)
    assert check('Sales fell -5%', [pct_source(-0.05)], loc, **PCT)
    assert check('Sales rose +5%', [pct_source(0.05)], loc, **PCT)


def test_german_explicit_sign_contradicting_direction_fails():
    loc = world('beta')
    # Owner round 2: no German direction words any more, so the explicit sign is simply checked as written.
    assert check(f'Umsatz sank um +{pct(0.05, loc)}', [pct_source(0.05)], loc, **PCT)


def test_all_years_in_range_allowed(locale):
    sub = '2023-06-01 to 2025-06-30'
    text = f'On {format_date(date(2024, 12, 31), format="medium", locale=locale.babel_locale)} we sold 42'
    assert check(text, [dated(42, sub)], locale)
    assert check('in 2024 we sold 42', [dated(42, sub)], locale)


def test_unknown_name_is_not_a_valid_date():
    import re
    from phase_b.flow.b13_check import _valid_date_match
    m = re.match(r'(\w+)', 'Foo')
    assert _valid_date_match(m, ('monthname',), {'monthname': {}}, set()) is False
    assert _valid_date_match(m, ('quartername', ), {'quartername': {}}, set()) is False
