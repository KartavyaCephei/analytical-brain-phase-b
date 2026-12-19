"""Step 4d test world for B10 (phase_b/flow/b10_shape.py). Synthetic names only (spec 0.1).
No database and no warehouse: the context is built from the fixture model documents (as in
world4b_validate) and every statement goes through the recording fakes below.

SEAM CONTRACT these tests expect from b10_shape:

    shaper = b10.Shaper(ctx, source, calc, *, index=None, limits=LIMITS)
    out = shaper.shape(run, resolved, *, asked_for=False)
        run: QueryRun as left by B8/B9; resolved: the B6 ResolvedIR (dates come from it only).
        returns b10.ShapedRun.
    Cross-view (cases 1/3) values come from 4c's run_crossview on the QueryRun; B10 has no
    shape_card (dropped by the owner-approved 4d interface change).

    ShapedRun (frozen dataclass in flow/steps.py, re-exported by b10_shape; B10 builds it,
    visuals.py reads it; shared with the visuals tests):
        run: QueryRun            shape, status, rows_meta, derived_metrics, derived_labels filled
        rows: list[dict]         rows after calc (time bucket key: time_key(fx))
        subtitle: str            code-built from the RESOLVED dates (ISO, END DATE INCLUSIVE),
                                 compare mode, share scope, data_as_of
        measure_label: str
        unit: str | None
        dimension_label: str | None
        display_formats: dict[str, str] = {}   dimension id -> "raw_id" | "auto" (manifest)
        asked_for: bool = False
        suggestions: list[str] = []            close values (empty status only)
        message: str | None = None             code message for an empty result (no LLM)
        narrate: bool = True                   False for an empty result (no B12 call)
        notices: list[str] = []                gateway refusal codes, e.g. "statement_cap_exceeded"
        aux_runs: list[QueryRun] = []          grand-total / diagnostic / scalar-total statements
                                               recorded as QueryRun (purpose grand_total,
                                               diagnostic, scalar_total)   # owner Q11 (provisional)

    EngineSource protocol (every statement of B10 goes through it; B10 opens no connection and
    keeps no counter of its own: the source / gateway counts and refuses):
      rows(run) -> list[dict]                       rows of the run (not a new statement)
      grand_total(run, *, scope="filtered"|"unfiltered") -> dict[str, float|None]   ONE statement
      scalar_total(run) -> dict[str, float|None]    ONE statement (ungrouped, same scope)
      diagnose(run) -> obj with .has_rows: bool | None   ONE statement: the run re-run with the user's
                                                    filters removed (None: the statement failed, not a cap hit)
      live_lookup(dimension_id, term, user) -> list[str]    NOT used by B10 any more (owner, 19 Dec 2026):
                                                    the fake records a call so tests can assert none
    The fake raises GatewayRefusal("statement_cap_exceeded") when the next statement would exceed
    LIMITS.max_total_warehouse_statements_per_turn (as gateway._reserve_slot does).
    ValueIndex protocol (S2 value index, pg_trgm):
      close_values(*, dimension_id, term, min_similarity, predicates, limit) -> list of
          obj(value, tags, score)   score >= min_similarity applied by the index
    B10 must still drop every value the user may not see (policy.value_visible on `tags`).

    Keys: derived_key(op, measure) and baseline_col(measure) from world4d_keys. The time bucket
    key is time_key(fx) (below; shared with the visuals fixtures).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from types import SimpleNamespace

from phase_b.config import LIMITS
from phase_b.contracts.ir import IRv1, TimeRange
from phase_b.contracts.run import QueryRun, RowsMeta
from phase_b.flow.b6_resolve import ResolvedCompare, ResolvedIR, ResolvedRange
from phase_b.gateway.guard import GatewayRefusal
from phase_b.index import policy
from tests.fixtures import helpers as h
from tests.fixtures import world4b_validate as w
from tests.fixtures.meta import META


def time_key(fx: str) -> str:
    """Row key of the time bucket in a time-series row (same on every fixture). Shared with the
    visuals fixtures: import it from here, do not redefine it. The value lives only in
    b10_shape.TIME_KEY."""
    from phase_b.flow.b10_shape import TIME_KEY
    return TIME_KEY


W = w.W
ROLE_G = "role_g4d"            # grants role: one `in` grant on the text dimension
ROLE_BLK = w.ROLE_BLK          # all_rows role with a column block on the text dimension
VISIBLE_VALUE = "val_ok"       # the only value of the text dimension role_g4d may see
HIDDEN_TAG = "val_other"
AS_OF = datetime(2025, 5, 15, 8, 0, tzinfo=timezone.utc)      # data_as_of
TODAY = date(2025, 5, 20)      # ResolvedIR.today (tenant tz): differs from AS_OF on purpose
START, END = date(2025, 1, 1), date(2025, 6, 1)               # END is exclusive ([start, end))


def dim_of(name: str) -> str:
    return W[name].dim


def measure(name: str) -> str:
    return W[name].measure


def doc_with_roles(name: str, *mutations) -> dict:
    doc = w.doc_of(name)
    schema = META[name]["fact_table"].split(".")[0]
    ds = W[name].fact
    t = h.tenant(doc)
    t["roles"].append({"name": ROLE_G, "access_scope": "grants"})
    t["row_grants"].append({"role": ROLE_G, "dataset": {"parts": [schema, ds]},
                            "column": dim_of(name).split(".")[1], "op": "in",
                            "value_source": "literal", "values": [VISIBLE_VALUE]})
    for m in mutations:
        m(doc, name)
    return doc


def m_raw_id(doc: dict, name: str) -> None:
    ds, col = dim_of(name).split(".")
    h.dim_ext(doc, ds, col)["display_format"] = "raw_id"


def m_role_blk(doc: dict, name: str) -> None:
    w.v_role_blk(doc, name)


def m_remainder_label(label: str):
    def mut(doc: dict, name: str) -> None:
        h.tenant(doc).setdefault("locale", {})["remainder_label"] = label
    return mut


def m_negative_baseline(mode: str, member: str | None = None):
    def mut(doc: dict, name: str) -> None:
        ds, met = (member or measure(name)).split(".", 1)
        h.ext_data(h.metric(doc, ds, met))["negative_baseline_mode"] = mode
    return mut


def m_locked_default(flt):
    """A non-overridable view default filter (B6 adds it to the IR; applied lists it)."""
    def mut(doc: dict, name: str) -> None:
        h.views(doc)[0]["ext"]["default_filters"] = [{"filter": flt.model_dump(mode="json"),
                                                      "overridable": False}]
    return mut


def ctx(name: str, role: str | None = None, *mutations):
    doc = doc_with_roles(name, *mutations)
    return w.ctx_of(doc, role or W[name].all_rows_role)


def tag_key(name: str) -> str:
    return dim_of(name)


def tags_visible(name: str) -> dict:
    return {tag_key(name): [VISIBLE_VALUE]}


def tags_hidden(name: str) -> dict:
    return {tag_key(name): [HIDDEN_TAG]}


# ---------- IR, resolved IR and run builders ----------
def abs_time(start=START, end=END) -> TimeRange:
    return TimeRange(kind="absolute", start=start, end=end)


def make_ir(name: str, **kw) -> IRv1:
    kw.setdefault("measures", [measure(name)])
    return IRv1(view=W[name].view, **kw)


_UNSET = object()


def resolved_of(ir: IRv1, *, today: date = TODAY, time=_UNSET, compare: ResolvedCompare | None = None,
                applied: list[str] | None = None) -> ResolvedIR:
    """A B6 ResolvedIR. Default time: the IR's absolute range ([start, end), source "ir") or
    all time (source "all_time_default")."""
    if time is _UNSET:
        if ir.time is not None and ir.time.kind == "absolute":
            time = ResolvedRange(ir.time.start, ir.time.end, "ir")
        else:
            time = ResolvedRange(None, None, "all_time_default")
    return ResolvedIR(ir=ir, tz="UTC", today=today, time=time, compare=compare,
                      applied=applied or [])


def make_run(ir: IRv1 | None, *, row_count: int = 1, truncated: bool = False,
             grand_total: dict | None = None, purpose: str = "breakdown",
             data_as_of: datetime | None = AS_OF, run_id: str = "run_1",
             status: str = "ok", error_code: str | None = None,
             no_rows_meta: bool = False) -> QueryRun:
    meta = None if no_rows_meta else RowsMeta(row_count=row_count, truncated=truncated,
                                              grand_total=grand_total)
    return QueryRun(
        run_id=run_id, sub_question_id="sq_1", purpose=purpose, ir=ir, sql="SELECT 1", params=[],
        statements=1, rows_meta=meta, shape=None, status=status, error_code=error_code,
        data_as_of=data_as_of)


def run_for(ir: IRv1, rows: list[dict], **kw) -> QueryRun:
    return make_run(ir, row_count=len(rows), **kw)


def shaped(b10, run: QueryRun, rows: list[dict], **kw):
    """A ShapedRun as B10's `shape` leaves it (for shape_card tests)."""
    base = dict(run=run, rows=rows, subtitle="", measure_label="m", unit=None,
                dimension_label=None)
    base.update(kw)
    return b10.ShapedRun(**base)


# ---------- fakes ----------
class FakeEngineSource:
    """Fake engine source. Counts every statement per turn (`statements`, starting at `prior`)
    and raises GatewayRefusal("statement_cap_exceeded") at the turn cap, as the gateway does."""

    def __init__(self, rows: list[dict] | None = None, *, grand_total: dict | None = None,
                 unfiltered_total: dict | None = None, scalar_total: dict | None = None,
                 has_rows: bool | None = True, prior: int = 0,
                 live_values: list | None = None):
        self._rows = list(rows or [])
        self._grand_total = grand_total
        self._unfiltered_total = unfiltered_total
        self._scalar_total = scalar_total
        self._has_rows = has_rows
        self._live_values = list(live_values or [])
        self.statements = prior
        self.calls: list[str] = []
        self.scopes: list[str] = []
        self.live_calls: list[dict] = []
        self._ctx = None

    def bind(self, ctx) -> None:
        self._ctx = ctx

    def _count(self) -> None:
        cap = LIMITS.max_total_warehouse_statements_per_turn
        if self.statements + 1 > cap:
            raise GatewayRefusal("statement_cap_exceeded", {"limit": cap})
        self.statements += 1

    def rows(self, run):
        self.calls.append("rows")
        return [dict(r) for r in self._rows]

    def grand_total(self, run, *, scope="filtered"):
        self.calls.append("grand_total")
        self._count()
        self.scopes.append(scope)
        src = self._unfiltered_total if scope == "unfiltered" else self._grand_total
        return dict(src or {})

    def scalar_total(self, run):
        self.calls.append("scalar_total")
        self._count()
        return dict(self._scalar_total or {})

    def diagnose(self, run):
        self.calls.append("diagnose")
        self._count()
        return SimpleNamespace(has_rows=self._has_rows)

    def live_lookup(self, dimension_id, term, user):
        """Like the 3b path: the policy filter for `user` runs inside the lookup."""
        self.calls.append("live_lookup")
        self._count()
        self.live_calls.append({"dimension_id": dimension_id, "term": term, "user": user})
        out = []
        for e in self._live_values:
            if self._ctx is None or policy.value_visible(e.tags, self._ctx.manifest, user,
                                                         dimension_id):
                out.append(e.value)
        return out


@dataclass
class IndexEntry:
    value: str
    tags: dict
    score: float


class FakeValueIndex:
    """Fake S2 value index. Applies the similarity floor like pg_trgm, but ignores the policy
    predicates on purpose: B10 must still filter by the policy tags itself."""

    def __init__(self, entries: list[IndexEntry]):
        self.entries = entries
        self.calls: list[dict] = []

    def close_values(self, *, dimension_id, term, min_similarity, predicates, limit):
        self.calls.append({"dimension_id": dimension_id, "term": term,
                           "min_similarity": min_similarity, "predicates": predicates,
                           "limit": limit})
        return [e for e in self.entries if e.score >= min_similarity]

