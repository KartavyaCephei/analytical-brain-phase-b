"""B13 seam: check_card(text, sources, *, locale, units, raw_id_dims,
question_numbers) -> CheckResult(ok, failures). Sources are card-local ShapedRuns.
units maps source keys to unit symbols (including pct and pp); raw_id_dims is
 a set of row keys; question_numbers contains numeric values from the question.
"""
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.contracts.s1_ext import LocaleConfig
from phase_b.flow.b10_shape import ShapedRun


def world(name):
    return LocaleConfig(babel_locale='en_US' if name == 'alpha' else 'de_DE',
                        currency_symbol='$', compact_scales=[(1000, 'K'), (1000000, 'M'), (10000, 'Q')])


def source(value=None, *, derived=None, labels=None, total=None, raw=None):
    rows = [] if value is None else [{'measure': value}]
    if raw is not None:
        rows.append({'code': raw})
    run = QueryRun(run_id='r1', sub_question_id='card1', purpose='headline_kpi',
                   ir=None, sql=None, params=None, statements=0,
                   rows_meta=RowsMeta(row_count=len(rows), truncated=False, grand_total=total),
                   shape='scalar', derived_metrics=derived or {}, derived_labels=labels or {}, status='ok')
    return ShapedRun(run, rows, '', 'Measure', 'm', None)
