import pytest
from phase_b.flow.b13_check import check_card  # noqa: E402  (module-level import for item 2 tests)
from tests.fixtures.world4e_check import source, world


@pytest.fixture(params=['alpha', 'beta'])
def locale(request):
    return world(request.param)


def check(text, sources, locale, **kwargs):
    from phase_b.flow.b13_check import check_card
    defaults = dict(units={'measure': 'm'}, raw_id_dims={'code'}, question_numbers={3, 5})
    defaults.update(kwargs)
    result = check_card(text, sources, locale=locale, **defaults)
    assert result.ok == (not result.failures)
    return result.ok


def local(text, locale):
    return text.replace('.', ',') if locale.babel_locale == 'de_DE' else text


@pytest.mark.parametrize('value,ok', [(1150000, True), (1249999, True), (1149999, False), (1250001, False)])
def test_compact_edges(locale, value, ok):
    assert check(local('1.2 M', locale), [source(value)], locale) is ok


@pytest.mark.parametrize('value,ok', [(0.12345, True), (0.12355, False),  # owner 19 Dec 2026: round half up (spec 9.3 line 795 conflict)
     (0.123449, False), (0.123551, False)])
def test_percent_edges(locale, value, ok):
    assert check(local('12.35%', locale), [source(derived={'pct_diff:measure': value})], locale, units={'pct_diff:measure': 'pct'}) is ok


@pytest.mark.parametrize('printed,value,ok', [
    ('1.2 M', 1250000, False), ('1.2 M', 1150000, True), ('1.2 M', 1249999.99, True),
    ('-1.2 M', -1150000, True), ('-1.2 M', -1250000, False), ('-1.3 M', -1250000, True)])
def test_round_half_up_edges(locale, printed, value, ok):
    assert check(local(printed, locale), [source(value)], locale) is ok


def test_card_scope(locale):
    other_card = source(987)
    assert not check('987', [source(42)], locale)
    assert check('987', [other_card], locale)


def test_custom_scale(locale):
    assert check('2 Q', [source(20000)], locale)


@pytest.mark.parametrize('value,ok', [(180, True), (180000000, False)])
def test_unit_symbol(locale, value, ok):
    assert check('180 m', [source(value)], locale) is ok


@pytest.mark.parametrize('text,ok', [('00123', True), ('123', False)])
def test_raw_id(locale, text, ok):
    assert check(text, [source(raw='00123')], locale) is ok


def test_exemptions(locale):
    assert check('2026 on 2026-12-19 top 5 last 3 months', [], locale, question_numbers={2026, 3, 5})


@pytest.mark.parametrize('text,ok', [('sign change', True), ('12%', False)])
def test_null_label(locale, text, ok):
    assert check(text, [source(derived={'pct_diff:measure': None}, labels={'pct_diff:measure': 'sign change'})], locale) is ok


def test_fraction(locale):
    assert check(local('12.5%', locale), [source(derived={'pct_diff:measure': .125})], locale, units={'pct_diff:measure': 'pct'})


def test_pp(locale):
    assert check(local('2.5 pp', locale), [source(derived={'pct_diff:measure': 2.5})], locale,
                 units={'pct_diff:measure': 'pp'})


def test_grand_total(locale):
    assert check('987', [source(total={'measure': 987})], locale)


def test_locale_currency_negative(locale):
    from babel.numbers import format_currency
    text = format_currency(-1234.5, 'USD', locale=locale.babel_locale)
    assert check(text, [source(-1234.5)], locale)


@pytest.mark.parametrize('text', ['', 'No numeric claims.'])
def test_no_numbers(locale, text):
    assert check(text, [], locale)

# Round 2: independent-review regressions. Each runs for both synthetic worlds.
@pytest.mark.parametrize('text', ['about 5K', '180m', '99x', '3rd', 'Q42024', '1e6'])
def test_attached_numbers_fail_closed(locale, text):
    assert not check(text, [source(42)], locale, question_numbers=set())


def test_attached_compact_valid(locale):
    assert check(local('1.2M', locale), [source(1200000)], locale)


def test_babel_compact(locale):
    from babel.numbers import format_compact_decimal
    text = format_compact_decimal(1200000, locale=locale.babel_locale, fraction_digits=1)
    configured = locale.model_copy(update={'compact_scales': [(1000000, 'Mio.' if locale.babel_locale == 'de_DE' else 'M')]})
    assert check(text, [source(1200000)], configured)
    assert not check(text, [source(42)], configured)


@pytest.mark.parametrize('value,ok', [(1234.5, False), (-1234.5, True)])
def test_babel_currency_sign(locale, value, ok):
    from babel.numbers import format_currency
    text = format_currency(-1234.5, 'USD', locale=locale.babel_locale)
    assert check(text, [source(value)], locale) is ok


@pytest.mark.parametrize('value,ok', [(5, False), (-5, True)])
def test_unicode_minus(locale, value, ok):
    assert check('−5', [source(value)], locale, question_numbers=set()) is ok


@pytest.mark.parametrize('value,ok', [(5, False), (-5, True)])
def test_babel_swedish_minus(locale, value, ok):
    from babel.numbers import format_decimal, get_minus_sign_symbol
    swedish = locale.model_copy(update={'babel_locale': 'sv_SE'})
    text = get_minus_sign_symbol('sv_SE') + format_decimal(5, locale='sv_SE')
    assert check(text, [source(value)], swedish, question_numbers=set()) is ok


@pytest.mark.parametrize('text', ['We sold 1999 items', 'Sales were 2024'])
def test_year_like_quantity(locale, text):
    assert not check(text, [source(42)], locale)


def test_resolved_year(locale):
    from dataclasses import replace
    dated = replace(source(42), subtitle='2025-01-01 to 2025-12-31')
    assert check('in 2025', [dated], locale)


@pytest.mark.parametrize('text', ['revenue was 3 M', 'up 5%'])
def test_question_number_with_suffix(locale, text):
    assert not check(text, [source(42, derived={'pct_diff:measure': .9})], locale,
                     units={'measure': 'm', 'pct_diff:measure': 'pct'})


def test_raw_id_cannot_mask_measure(locale):
    assert not check('revenue 1 M', [source(42, raw='1')], locale)


def test_unknown_derived_unit(locale):
    assert not check('250%', [source(derived={'pct_diff:measure': 2.5})], locale, units={})


@pytest.mark.parametrize('text', ['1.2 M', '1200000'])
def test_pct_not_bare_or_compact(locale, text):
    assert not check(local(text, locale), [source(derived={'pct_diff:measure': 1200000})], locale,
                     units={'pct_diff:measure': 'pct'})


def test_card_result_source(locale):
    from phase_b.flow.b10_shape import CardResult
    card = CardResult(derived_metrics={'diff:measure': 87})
    assert check('87 m', [], locale, card_result=card, units={'diff:measure': 'm'})


def test_card_result_label(locale):
    from phase_b.flow.b10_shape import CardResult
    card = CardResult(derived_metrics={'pct_diff:measure': None},
                      derived_labels={'pct_diff:measure': 'sign change'})
    assert check('sign change', [], locale, card_result=card)
    assert not check('12%', [], locale, card_result=card)


def test_shaped_defaults(locale):
    from dataclasses import replace
    from phase_b.flow.b13_check import check_card
    shaped = replace(source(180, raw='00123'), display_formats={'code': 'raw_id'})
    assert check_card('180m code 00123', [shaped], locale=locale, question_numbers=set()).ok
    assert not check_card('180m code 123', [shaped], locale=locale, question_numbers=set()).ok



# ---- review fixes (opus review of B13) ----
# Scale words are a safety deny-list: a scale word whose magnitude is declared in
# LocaleConfig.compact_scales is a valid scale; a known scale word whose magnitude is
# not declared fails as unknown_scale.
@pytest.mark.parametrize('text,value,reason', [('revenue reached 3 billion', 3, 'unknown_scale'),
                                               ('revenue 1.2bn', 1.2, 'unknown_scale'),
                                               ('1.2 Mrd', 1.2, 'unknown_scale')])
def test_non_declared_scale_word_is_unknown_scale(locale, text, value, reason):
    from phase_b.flow.b13_check import check_card
    r = check_card(local(text, locale), [source(value)], locale=locale, question_numbers=set(),
                   units={'measure': 'm'})
    assert not r.ok
    assert any(f.reason == reason for f in r.failures)


@pytest.mark.parametrize('text,value', [('about 42 thousand orders', 42000), ('3 Mio', 3000000)])
def test_declared_scale_word_matches_card_value(locale, text, value):
    from phase_b.flow.b13_check import check_card
    # thousand (1e3) and Mio (1e6) are declared magnitudes: valid scales, value matches.
    assert check_card(local(text, locale), [source(value)], locale=locale, question_numbers=set(),
                      units={'measure': 'm'}).ok


@pytest.mark.parametrize('text,value', [('about 42 thousand orders', 42), ('3 Mio', 3)])
def test_declared_scale_word_mismatch_is_number_not_in_card(locale, text, value):
    from phase_b.flow.b13_check import check_card
    # thousand (1e3) and Mio (1e6) are declared magnitudes: valid scales, value does not match.
    r = check_card(local(text, locale), [source(value)], locale=locale, question_numbers=set(),
                   units={'measure': 'm'})
    assert not r.ok
    assert any(f.reason == 'number_not_in_card' for f in r.failures)
    assert not any(f.reason == 'unknown_scale' for f in r.failures)


# ---------- item 2: long-form scale words map only when magnitude is declared ----------
from phase_b.contracts.s1_ext import LocaleConfig  # noqa: E402


def _locale(babel_locale: str, compact_scales) -> LocaleConfig:
    return LocaleConfig(babel_locale=babel_locale, compact_scales=compact_scales)


def test_crore_scale_declared_magnitude_passes():
    """en_IN long compact pattern: crore = 1e7. Declared magnitude -> valid scale, value matches."""
    loc = _locale('en_IN', [(10000000, 'M')])   # 1e7 declared under symbol 'M'; 'crore' comes from Babel
    assert check_card('5 crore', [source(50000000)], locale=loc, question_numbers=set()).ok


def test_crore_scale_undeclared_magnitude_is_unknown_scale():
    """en_IN: crore = 1e7 from Babel, but 1e7 not declared -> unknown_scale, must not pass."""
    loc = _locale('en_IN', [(1000, 'K'), (1000000, 'M'), (10000, 'Q')])
    r = check_card('5 crore', [source(5)], locale=loc, question_numbers=set())
    assert not r.ok
    assert any(f.reason == 'unknown_scale' for f in r.failures)


def test_million_scale_declared_magnitude_passes():
    """million = 1e6 from Babel en_US; declared magnitude -> valid scale, value matches."""
    loc = _locale('en_US', [(1000000, 'M')])
    assert check_card('1.2 million', [source(1200000)], locale=loc, question_numbers=set()).ok


def test_configured_scale_still_works_after_scale_words(locale):
    assert check(local('1.2 M', locale), [source(1200000)], locale)
    assert check('2 Q', [source(20000)], locale)
    assert check('3 millionaire', [source(3)], locale, units={})


def test_null_label_not_required(locale):
    assert check('Revenue was 42.', [source(42, derived={'pct_diff:measure': None},
                                            labels={'pct_diff:measure': 'sign change'})], locale)
    assert not check('Revenue was 42 and 12%.', [source(42, derived={'pct_diff:measure': None},
                                                        labels={'pct_diff:measure': 'sign change'})], locale)


@pytest.mark.parametrize('text,ok', [('total 1234-56-78', False), ('on 2026-12-19', True)])
def test_invalid_iso_date_not_blanked(locale, text, ok):
    assert check(text, [source(42)], locale, question_numbers=set()) is ok


def test_none_text_is_ok(locale):
    from phase_b.flow.b13_check import check_card
    r = check_card(None, [source(42)], locale=locale)
    assert r.ok and r.failures == []


def test_question_number_strings(locale):
    from phase_b.flow.b13_check import check_card
    assert check_card('5', [source(42)], locale=locale, question_numbers={'5', 'abc', '1,000'}).ok


def test_none_subtitle(locale):
    from dataclasses import replace
    assert check('42', [replace(source(42), subtitle=None)], locale)
