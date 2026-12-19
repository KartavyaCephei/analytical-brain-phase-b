"""Step 4d visuals test world: fake already-shaped runs for phase_b/flow/visuals.py (spec 8.5, 10,
12.2, 12.4, 7A.3). No warehouse, no database, no B10: the inputs are built here directly.
Synthetic names only (spec 0.1).

Interface these tests pin (visuals.py does not exist yet):
    b10_shape.ShapedRun (ONE shared class, owned by B10; imported lazily here):
        run: QueryRun; rows: list[dict]; subtitle: str; measure_label: str; unit: str | None;
        dimension_label: str | None; display_formats: dict[str, str] = {}; asked_for: bool = False;
        suggestions: list[str] = []; message: str | None = None; narrate: bool = True;
        notices: list[str] = []; aux_runs: list[QueryRun] = []
    visuals.build_card_visuals(shaped, *, dispatch=None, limits=LIMITS) -> CardVisuals
    CardVisuals: kpi_cards, charts, tables, overflow_tables
    visuals.format_label(value, display_format) -> str
Visuals copies ShapedRun.subtitle into VisualSpec.subtitle (B10 builds its content) and builds only
the title (measure label + unit). Keys: derived_key / baseline_col from world4d_keys, time_key from
world4d_shape (imported lazily).
visuals and b10_shape are imported lazily, so every test is collected and fails on its own.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

from phase_b.contracts.ir import Compare, IRv1, Share, TimeRange
from phase_b.contracts.run import QueryRun, RowsMeta
from tests.fixtures.world4d_keys import baseline_col, derived_key  # noqa: F401 (re-exported)

AS_OF = datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc)
START, END = date(2026, 1, 1), date(2026, 4, 1)

# per fixture: synthetic member ids (they need not exist in the model: visuals reads no model)
W = {
    "alpha": SimpleNamespace(
        view="view_a",
        measures=[f"events_a.measure_{c}" for c in "abcdef"],
        dims=[f"events_a.dim_{i}" for i in range(1, 7)],
        view_b="view_a2", measures_b=["sales_a.measure_x", "sales_a.measure_y"],
        dims_b=["sales_a.dim_x"],
        unit="unit_a", unit_b="unit_b"),
    "beta": SimpleNamespace(
        view="view_b",
        measures=[f"flows_b.measure_{c}" for c in "defghi"],
        dims=[f"flows_b.dim_{i}" for i in range(1, 7)],
        view_b="view_b2", measures_b=["costs_b.measure_p", "costs_b.measure_q"],
        dims_b=["costs_b.dim_p"],
        unit="unit_c", unit_b="unit_d"),
}

DEFAULT_PURPOSE = {
    "scalar": "headline_kpi", "time_series": "trend", "ranking": "breakdown",
    "category_breakdown": "breakdown", "share_of_total": "share",
    "multi_dim_matrix": "breakdown", "value_list": "breakdown",
    "empty": "breakdown", "diagnostic": "diagnostic",
}


def visuals():
    """Lazy import: a missing module fails the test, not the collection."""
    from phase_b.flow import visuals as v
    return v


def time_key_of(name: str) -> str:
    """Lazy import of the shared time-bucket key (the module belongs to the B10 tests)."""
    from tests.fixtures.world4d_shape import time_key
    return time_key(name)


def shaped_run_cls():
    from phase_b.flow.b10_shape import ShapedRun
    return ShapedRun


def build(shaped, **kw):
    return visuals().build_card_visuals(shaped, **kw)


def make_ir(name: str, *, measure: str, dims=(), grain=None, compare=None, share=None,
            time=(START, END), view: str | None = None) -> IRv1:
    w = W[name]
    return IRv1(view=view or w.view, measures=[measure], dimensions=list(dims),
                time=TimeRange(kind="absolute", start=time[0], end=time[1]) if time else None,
                time_grain=grain, compare=compare, share=share)


def default_rows(shape: str, name: str, measure: str, dims, n: int) -> list[dict]:
    if shape == "scalar":
        return [{measure: 10.0}]
    if shape == "time_series":
        return [{time_key_of(name): date(2026, 1 + i, 1).isoformat(), measure: float(i + 1)}
                for i in range(n)]
    if shape in ("multi_dim_matrix",):
        return [{dims[0]: f"a{i}", dims[1]: f"b{i}", measure: float(i + 1)} for i in range(n)]
    if shape == "value_list":
        return [{dims[0]: f"v{i}"} for i in range(n)]
    if shape in ("empty", "diagnostic"):
        return []
    return [{dims[0]: f"v{i}", measure: float(i + 1)} for i in range(n)]


def shaped(name: str, run_id: str, shape: str, *, mi: int = 0, di=(0,), grain=None, n: int = 4,
           rows=None, purpose=None, asked: bool = False, compare=None, share=None,
           time=(START, END), partial=(), gap=(), truncated=False, grand_total=None,
           derived=None, labels=None, unit=None, measure=None, dims=None, view=None,
           display_formats=None, status="ok", subtitle=None):
    """One fake shaped run. mi/di index the fixture's synthetic measures and dimensions.
    derived / labels are keyed by op name here; the run holds them under derived_key(op, measure)."""
    w = W[name]
    measure = measure or w.measures[mi]
    if dims is None:
        dims = [w.dims[i] for i in di] if shape not in ("scalar", "time_series", "empty",
                                                       "diagnostic") else []
    if shape == "time_series" and grain is None:
        grain = "month"
    if shape == "multi_dim_matrix" and len(dims) < 2:
        dims = [w.dims[0], w.dims[1]]
    rows = rows if rows is not None else default_rows(shape, name, measure, dims, n)
    run = QueryRun(
        run_id=run_id, sub_question_id="sq_4d", purpose=purpose or DEFAULT_PURPOSE[shape],
        ir=make_ir(name, measure=measure, dims=dims, grain=grain, compare=compare, share=share,
                   time=time, view=view),
        sql=None, params=None, statements=1,
        rows_meta=RowsMeta(row_count=len(rows), truncated=truncated, grand_total=grand_total,
                           partial_period_buckets=list(partial), gap_filled_buckets=list(gap)),
        shape=shape,
        derived_metrics={derived_key(op, measure): v for op, v in (derived or {}).items()},
        derived_labels={derived_key(op, measure): t for op, t in (labels or {}).items()},
        status=status if shape != "empty" else "empty", data_as_of=AS_OF)
    return shaped_run_cls()(
        run=run, rows=rows, subtitle=subtitle or f"subtitle of {run_id}",
        measure_label=f"Label of {measure}", unit=unit or w.unit,
        dimension_label=(f"Label of {dims[0]}" if dims else None),
        display_formats=display_formats or {}, asked_for=asked)


def denied(name: str, run_id: str, side: int = 1):
    """A cross-view side whose query was refused by policy: no rows."""
    w = W[name]
    return shaped(name, run_id, "scalar",
                  measure=w.measures_b[0] if side else w.measures[0],
                  view=w.view_b if side else w.view, rows=[], status="policy_denied",
                  purpose="cross_view_side")


def cmp_prev(mode="same_elapsed_days", ops=()) -> Compare:
    return Compare(kind="previous_period", compare_mode=mode, ops=list(ops))


def names_of(items) -> list[str]:
    return [x.run_id for x in items]


def chart_run_ids(card) -> list[str]:
    return [rid for c in card.charts for rid in c.run_ids]


def all_text(card) -> str:
    """Every code-built title and subtitle of the card, for substring checks."""
    out = []
    for v in [*card.kpi_cards, *card.charts]:
        out += [v.title, v.subtitle]
    return "\n".join(out)
