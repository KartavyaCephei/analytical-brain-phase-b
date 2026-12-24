"""Step 15 "Saved views and extra blocks", server part (spec block EF 6.1, SAV-1 to SAV-16, no screen parts). A real
turn makes the stored plan (real B6, B7, Cube engine, gateway, shape, visuals; recorded planner, in-memory
conversation store), then the routes are called. Every expected number is hand-written SQL on the rows of fixture alpha
with hand-written dates. A test that says "Assumption:" fixes a point that the spec leaves open.

Days, with today 2025-03-15 (UTC): the last 30 complete days are 2025-02-13 to 2025-03-14, the 30 before them
2025-01-14 to 2025-02-12, the last 7 are 2025-03-08 to 2025-03-14. With today 2025-06-15 the last 30 are
2025-05-16 to 2025-06-14. Synthetic names only; no live AI."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from phase_b.admin import delete_tenant as dt
from phase_b.api import serve
from phase_b.contracts.ir import Compare, Filter, TimeRange
from phase_b.contracts.plan import ClarifyOption, CombineRequest
from phase_b.contracts.run import VisualData
from phase_b.contracts.ui import BlockResult, ExtrasReply, ValuesReply, ViewCreate, ViewCreated, ViewRun
from phase_b.engine.cube import engine as cube_engine
from phase_b.db import connect
from phase_b.db.conversations import DbConversationStore
from phase_b.engine.base import EngineResult
from phase_b.engine.cube.live_lookup import live_for
from phase_b.flow import b7_validate
from phase_b.flow.access import ModelAccess
from phase_b.flow.real_steps import real_steps
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.flow.saved_views import ordered
from phase_b.index import distinct
from tests import ui_common as ui
from tests.conftest import FIXTURES, admin_conn_to
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.step3b_common import ref
from tests.test_items2_runner import cube_world
from tests.test_ui_evidence import GRADE, JANUARY, LIMITED, MemoryAccess, MemoryStore, labels, limited

REGION, TIER, SITE_AREA = "events_a.region_code", "segments_a.tier", "sites_a.area"
A, B = "events_a.measure_a", "events_a.measure_b"
SUM_A, SUM_B = "SUM(e.amount_a)", "SUM(e.qty_a)"
LAST_30 = ("2025-02-13", "2025-03-15")
PREVIOUS_30 = ("2025-01-14", "2025-02-13")
LAST_7 = ("2025-03-08", "2025-03-15")
LATER_30 = ("2025-05-16", "2025-06-15")
JAN = ("2025-01-01", "2025-02-01")
LATER = datetime(2025, 6, 15, 12, 0, tzinfo=timezone.utc)
RELATIVE_30 = TimeRange(kind="relative", unit="day", n=30, anchor="completed")
GRANTS = "role_a"                  # row grant of the fixture: region code_1 and code_2 only
PAGE = {"main_measure": A, "ranking_dimension": REGION, "split_dimension": TIER, "filter_dimension": SITE_AREA}
NOT_FOUND = (404, {"detail": "not_found"})


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


def paged(doc):
    """Hand-written labels, a role that may not see the tier, and the page settings (PAGE-2 to PAGE-6)."""
    limited(False)(doc)
    h.views(doc)[0]["ext"]["page"] = dict(PAGE)


@pytest.fixture(scope="module")
def cube(pb_db, fixture_alpha):
    with cube_world(fixture_alpha, pb_db) as made:
        yield made


def publish(cube, fixture_alpha, mutate):
    world = ui.make_world(fixture_alpha, cube.pb_db, mutate)
    cube.eng.register(world.tenant, world.version, world.manifest)
    return world


@pytest.fixture(scope="module")
def world(cube, fixture_alpha):
    return publish(cube, fixture_alpha, paged)


# ================================================================ harness
class NoAI:
    """The LLM and the writer of a run: both fail when called, and count the calls."""

    def __init__(self):
        self.calls = 0

    async def run(self, *a, **kw):
        self.calls += 1
        raise AssertionError("a run of a view must use no AI")

    async def narrate(self, *a, **kw):
        await self.run()


class Views:
    """One turn of user_1, then the four routes with no AI, at any "today"."""

    def __init__(self, world, cube, keys, *sqs, role=None, real=False):
        self.world, self.cube, self.keys = world, cube, keys
        connect_ = lambda: connect.connect_app(cube.pb_db)      # noqa: E731
        access = ModelAccess() if real else MemoryAccess()
        hooks = {"conversations": DbConversationStore(connect_, access) if real else MemoryStore(), "access": access}
        deps = ui.make_deps(world, cube.pb_db, keys.pub, ui.plan_script(*(sqs or [plan(world)])), engine=cube.eng,
                            **hooks)
        if real:
            deps = replace(deps, session=SessionStoreImpl(connect_, now=lambda: ui.NOW))
        self.session_id = str(uuid4()) if real else None
        steps = real_steps(engine=cube.eng, llm=deps.llm, store_connect=deps.store_connect)
        self.freshness = steps["freshness_for"]
        self.deps = replace(deps, shape=steps["shape"], card_visuals=steps["card_visuals"],
                            freshness_for=self.freshness, live_for=live_for(cube.eng),
                            distinct_for=lambda ctx, gctx: distinct.distinct_for(cube.eng._gateway, ctx.manifest)(
                                ctx, gctx))
        self.turn = ui.ask(self.deps, ui.token(world, keys, role), session_id=self.session_id)
        self.no_ai = NoAI()

    def client(self, today=ui.NOW, **change):
        deps = replace(self.deps, llm=self.no_ai, narrate=self.no_ai, now=lambda: today, **change)
        return ui.served(self.cube.pb_db, self.keys.pub, deps)

    def auth(self, role=None, uid="user_1"):
        return {"Authorization": f"Bearer {ui.token(self.world, self.keys, role, uid=uid)}"}

    def post(self, path, body, *, role=None, uid="user_1", today=ui.NOW, **change):
        return self.client(today, **change).post(path, json=body, headers=self.auth(role, uid))

    def get(self, path, *, role=None, uid="user_1", **params):
        return self.client().get(path, params=params, headers=self.auth(role, uid))

    def body(self, listed="charts", index=0, card="sq_1", **kw):
        return {"turn_id": self.turn.turn_id, "card_id": card, "list": listed, "index": index, **kw}

    def pin(self, listed="charts", index=0, role=None, **kw) -> str:
        res = self.post("/views", self.body(listed, index, **kw), role=role)
        assert res.status_code == 201, (res.status_code, res.json())
        return ViewCreated.model_validate(res.json()).view_id

    def run(self, view_id, body=None, *, role=None, today=ui.NOW, **change) -> BlockResult:
        res = self.post(f"/views/{view_id}/run", body or {}, role=role, today=today, **change)
        assert res.status_code == 200, (res.status_code, res.json())
        assert self.no_ai.calls == 0
        return BlockResult.model_validate(res.json())

    def statements(self) -> list[tuple]:
        """(turn id, user id) of each data statement of this tenant that reached the warehouse."""
        with admin_conn_to(self.cube.pb_db) as conn:
            return conn.execute(
                "SELECT turn_id, user_id FROM phase_b.gateway_audit WHERE tenant_id = %s AND sql LIKE %s ORDER BY id",
                (self.world.tenant, "%amount_a%")).fetchall()


def plan(world, i=1, **ir):
    return ui.sq(i, plans=[world.ir(**{"time": RELATIVE_30, **ir})])


def by_region(world, **ir):
    return plan(world, dimensions=[REGION], **ir)


def views(world, cube, keys, *sqs, **kw) -> Views:
    made = Views(world, cube, keys, *sqs, **kw)
    assert made.turn.answers[0].status == "ok", made.turn.answers[0]
    return made


def numbers(visual) -> list[float]:
    assert visual is not None and visual.data is not None
    return [float(x) for row in visual.data.rows for x in row if isinstance(x, (int, float))]


def pairs(visual) -> dict[str, float]:
    """label -> first number of its row, for the labels of the fixture (rows without a label are left out)."""
    assert visual is not None and visual.data is not None
    out = {}
    for row in visual.data.rows:
        label = next((x for x in row if isinstance(x, str) and x.startswith(("code_", "tier_"))), None)
        if label is not None:
            out[label] = float(next(x for x in row if isinstance(x, (int, float))))
    return out


def total(world, days, expr=SUM_A, where="TRUE") -> float:
    return float(ref(world.dsn, f"SELECT {expr} FROM wh_a.events_a e LEFT JOIN wh_a.segments_a s USING (seg_id) "
                                f"WHERE e.date_a >= %s AND e.date_a < %s AND {where}", days)[0][0])


def grouped(world, days, column="e.region_code", expr=SUM_A, where="TRUE") -> dict[str, float]:
    rows = ref(world.dsn, f"SELECT {column}, {expr} FROM wh_a.events_a e LEFT JOIN wh_a.segments_a s USING (seg_id) "
                          f"WHERE e.date_a >= %s AND e.date_a < %s AND {where} AND {column} IS NOT NULL GROUP BY 1",
               days)
    return {k: float(v) for k, v in rows}


def close(expected):
    return pytest.approx(expected, abs=0.005)


def refused(res) -> tuple:
    return res.status_code, res.json()


# ================================================================ seam (these pass before the feature)
def test_the_harness_stores_a_plan_to_run_again(world, cube, keys):
    """Positive control of 5.4: a real turn has its chart, its `rerun` plan and the SQL numbers."""
    v = views(world, cube, keys, by_region(world))
    record, = v.deps.conversations.records()
    assert record.plans["sq_1"]["rerun"]["question_span"] == "span_1"
    assert pairs(v.turn.answers[0].charts[0]) == close(grouped(world, LAST_30))


def test_request_and_reply_classes_are_strict():
    """SAV-1, UI-8: unknown keys are refused; POST /views takes exactly one of its two forms."""
    ViewCreate(turn_id="t", card_id="c", list="charts", index=0, chart_kind="line")
    ViewCreate(standard="kpis", area="view_a")
    for body in ({}, {"standard": "kpis"}, {"turn_id": "t", "card_id": "c", "list": "charts"},
                 {"standard": "kpis", "area": "view_a", "turn_id": "t"},
                 {"standard": "kpis", "area": "view_a", "plan": {}}):
        with pytest.raises(ValidationError):
            ViewCreate(**body)
    for model, body in ((ViewRun, {"plan": {}}), (ViewRun, {"period_days": 14}), (ExtrasReply, {"x": 1}),
                        (ValuesReply, {"label": "l", "x": 1})):
        with pytest.raises(ValidationError):
            model(**body)


def test_the_helpers_of_the_later_checks_work(cube, fixture_alpha, keys):
    """The audit count, the SQL reference and the next model version: used after a route exists."""
    world = publish(cube, fixture_alpha, paged)
    v = views(world, cube, keys, by_region(world))
    assert v.statements() and {user for _, user in v.statements()} == {"user_1"}
    assert {"code_1", "code_2"} < set(grouped(world, LAST_30)) and total(world, LAST_30) > total(world, LAST_7) > 0
    assert total(world, LAST_30, where="s.tier = 'tier_1'") > 0
    publish_without_tier(cube, world)


# ================================================================ create (SAV-1)
def test_a_pinned_visual_is_stored_by_the_server(world, cube, keys):
    """SAV-1: the browser sends ids only; the view is a copy and runs without the chat."""
    v = views(world, cube, keys, by_region(world))
    res = v.post("/views", v.body())
    assert res.status_code == 201, refused(res)
    made = ViewCreated.model_validate(res.json())
    assert made.view_id and made.title and made.fixed_period is False
    v.deps.conversations.rows.clear()
    block = v.run(made.view_id)
    assert block.status == "ok" and block.view_id == made.view_id
    assert pairs(block.chart) == close(grouped(world, LAST_30))


def test_a_plan_in_a_request_body_is_refused(world, cube, keys):
    """SAV-1, UI-8, UI-9: no plan, SQL or filter list comes from the browser."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    plan_body = world.ir().model_dump(mode="json")
    invalid = (422, {"detail": "invalid_request"})
    for path, body in (("/views", v.body("kpi_cards", plan=plan_body)), (f"/views/{view_id}/run", {"plan": plan_body}),
                       (f"/views/{view_id}/run", {"sql": "SELECT 1"}), ("/views", {"plan": plan_body}),
                       ("/views", {"standard": "kpis", "area": "view_a", "plan": plan_body})):
        assert refused(v.post(path, body)) == invalid, (path, body)


def test_the_view_of_another_user_does_not_exist(world, cube, keys):
    """SAV-1, UI 2.2: 404 with the body of an unknown id, for create, run and extras; 401 without a token."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    assert v.run(view_id).status == "ok"
    extras = f"/turns/{v.turn.turn_id}/cards/sq_1/extras"
    assert v.get(extras).status_code == 200
    assert refused(v.post(f"/views/{view_id}/run", {}, uid="user_2")) == NOT_FOUND
    assert refused(v.post("/views/no_such_view/run", {})) == NOT_FOUND
    assert refused(v.post("/views", v.body("kpi_cards"), uid="user_2")) == NOT_FOUND
    assert refused(v.get(extras, uid="user_2")) == NOT_FOUND
    client = v.client()
    for res in (client.post("/views", json=v.body("kpi_cards")), client.post(f"/views/{view_id}/run", json={}),
                client.get(extras), client.get("/values", params={"area": "view_a", "dimension": REGION})):
        assert refused(res) == (401, {"detail": "unauthorized"})


def test_a_hidden_turn_cannot_be_pinned(world, cube, keys):
    """SAV-1, CNV-9: a turn that the user may not see any more is "not found"."""
    v = views(world, cube, keys)
    v.pin("kpi_cards")
    v.deps.access.ok = False
    assert refused(v.post("/views", v.body("kpi_cards"))) == NOT_FOUND


def test_a_card_that_did_not_run_is_not_pinnable(world, cube, keys):
    """SAV-1, 6.1 API: 422 `not_pinnable` for a card without `rerun` (here a clarify card)."""
    patch = world.ir().model_dump(mode="json")
    options = [ClarifyOption(label=x, ir_patch=patch) for x in ("first one", "second one")]
    v = Views(world, cube, keys, ui.sq(1, route="clarify", clarify_question="Which one?", clarify_options=options))
    assert v.turn.answers[0].status == "clarify"
    assert refused(v.post("/views", v.body("charts"))) == (422, {"detail": "not_pinnable"})


def test_a_card_with_combine_can_be_pinned(world, cube, keys):
    """SAV-1, 6.1 API: the whole planned card is stored, both query plans and `combine`."""
    both = ui.sq(1, plans=[world.ir(time=RELATIVE_30, dimensions=[REGION], measures=[m]) for m in (A, B)],
                 plan_names=["first", "second"], combine_request=CombineRequest(sides=["first", "second"]))
    v = views(world, cube, keys, both)
    record, = v.deps.conversations.records()
    assert record.plans["sq_1"]["rerun"]["combine"] is not None
    listed = "charts" if v.turn.answers[0].charts else "tables"
    block = v.run(v.pin(listed))
    assert block.status == "ok"
    found = numbers(block.chart or block.table)
    for value in grouped(world, LAST_30).values():
        assert any(x == close(value) for x in found), (value, found)


# ================================================================ run (SAV-2 to SAV-7)
def test_a_run_needs_no_ai_and_keeps_the_question_part(world, cube, keys, monkeypatch):
    """SAV-2: B7 gets the stored question part, so the gates apply; no AI call (the LLM raises)."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    spans, real = [], b7_validate.validate

    def spy(conn, ctx, sq, **kw):
        spans.append(sq.question_span)
        return real(conn, ctx, sq, **kw)

    monkeypatch.setattr(b7_validate, "validate", spy)
    block = v.run(view_id)
    assert block.status == "ok" and v.no_ai.calls == 0
    assert spans and set(spans) == {"span_1"}
    assert numbers(block.kpi)[0] == close(total(world, LAST_30))


def test_a_relative_period_moves_with_today(world, cube, keys):
    """SAV-5: relative dates stay relative."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    first, later = v.run(view_id), v.run(view_id, today=LATER)
    assert numbers(first.kpi)[0] == close(total(world, LAST_30))
    assert numbers(later.kpi)[0] == close(total(world, LATER_30))
    assert first.period_text and first.period_text != later.period_text
    assert first.fixed_period is False and later.fixed_period is False


def test_a_fixed_period_does_not_move(world, cube, keys):
    """SAV-5: a question with exact dates gives `fixed_period: true`, on create and on each run."""
    v = views(world, cube, keys, plan(world, time=JANUARY))
    res = v.post("/views", v.body("kpi_cards"))
    assert res.status_code == 201 and res.json()["fixed_period"] is True, refused(res)
    for today in (ui.NOW, LATER):
        block = v.run(res.json()["view_id"], today=today)
        assert block.fixed_period is True and numbers(block.kpi)[0] == close(total(world, JAN))


def test_a_run_uses_the_rights_of_the_viewer(world, cube, keys):
    """SAV-3, SAV-4: the same view of the same user gives fewer rows with a limited role, and the statement is
    audited for the user, never for the check user of the plan runner."""
    v = views(world, cube, keys, by_region(world))
    view_id = v.pin()
    full, less = v.run(view_id), v.run(view_id, role=GRANTS)
    expected = grouped(world, LAST_30)
    assert pairs(full.chart) == close(expected)
    assert pairs(less.chart) == close({k: expected[k] for k in ("code_1", "code_2")})
    assert {user for _, user in v.statements()} == {"user_1"}


def publish_without_tier(cube, world):
    """The next version of this client: the tier is gone."""
    fx = SimpleNamespace(name="alpha", dsn=world.dsn, model=FIXTURES / "alpha" / "model.yaml")
    doc = w4.doc_of(fx)
    labels(doc)
    h.views(doc)[0]["dimensions"].remove(TIER)
    fields = h.dataset(doc, "segments_a")["fields"]
    fields[:] = [f for f in fields if f["name"] != "tier"]
    new = w4.publish_doc(fx, cube.pb_db, doc, tenant=world.tenant, index=True)
    w4.release_version(cube.pb_db, world.tenant, world.version, new.version)       # B1 serves gated versions only


def test_a_removed_name_gives_unavailable(cube, fixture_alpha, keys):
    """SAV-4: the model version is checked on each run."""
    world = publish(cube, fixture_alpha, paged)
    v = views(world, cube, keys, plan(world, dimensions=[TIER]))
    view_id = v.pin()
    assert v.run(view_id).status == "ok"

    publish_without_tier(cube, world)
    block = v.run(view_id)
    assert block.status == "unavailable" and block.message
    assert block.chart is None and block.table is None and block.kpi is None


def test_no_right_gives_no_access_and_names_no_member(world, cube, keys):
    """SAV-4. Assumption: the title, too, names no member that this user may not see."""
    v = views(world, cube, keys, plan(world, dimensions=[TIER]))
    view_id = v.pin()
    assert v.run(view_id).status == "ok"
    res = v.post(f"/views/{view_id}/run", {}, role=LIMITED)
    assert res.status_code == 200 and res.json()["status"] == "no_access", refused(res)
    for word in ("tier", GRADE, TIER):
        assert word.lower() not in res.text.lower(), word
    block = BlockResult.model_validate(res.json())
    assert block.chart is None and block.table is None and block.kpi is None


def test_zero_grants_is_refused(world, cube, keys):
    """6.1 API: 403 `no_access` for a user without any grant."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    assert refused(v.post(f"/views/{view_id}/run", {}, role="role_nobody")) == (403, {"detail": "no_access"})


def test_each_run_has_its_own_turn_id_and_audit_row(world, cube, keys):
    """SAV-6: a new turn id (so its own statement cap) and an audit row for each run; without freshness, no cache."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    before = v.statements()
    v.run(view_id, freshness_for=None)
    v.run(view_id, freshness_for=None)
    new = v.statements()[len(before):]
    ids = [turn_id for turn_id, _ in new]
    assert len(ids) == 2 and len(set(ids)) == 2 and v.turn.turn_id not in ids, new


def test_the_same_view_twice_is_one_warehouse_query(cube, fixture_alpha, keys):
    """SAV-7: same data, same rights, inside the cache life. Assumption: the freshness statement is not counted.
    7 days, so that the statement of the turn itself cannot be in the cache."""
    world = publish(cube, fixture_alpha, paged)          # a cache of its own
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    before = len(v.statements())
    first, second = v.run(view_id, {"period_days": 7}), v.run(view_id, {"period_days": 7})
    assert len(v.statements()) - before == 1
    assert numbers(first.kpi)[0] == close(total(world, LAST_7)) == numbers(second.kpi)[0]
    assert first.data_as_of_text


def test_without_a_freshness_date_there_is_no_cache(world, cube, keys):
    """SAV-7: the block works and each run asks the warehouse."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    before = len(v.statements())
    blocks = [v.run(view_id, {"period_days": 7}, freshness_for=None) for _ in range(2)]
    assert [b.status for b in blocks] == ["ok", "ok"] and len(v.statements()) - before == 2


def test_different_rights_never_share_a_cached_row(cube, fixture_alpha, keys):
    """SAV-7: two policies give two queries and two results, in both orders."""
    world = publish(cube, fixture_alpha, paged)          # a cache of its own
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    before = len(v.statements())
    full = v.run(view_id, {"period_days": 7})
    less = v.run(view_id, {"period_days": 7}, role=GRANTS)
    again = v.run(view_id, {"period_days": 7})
    assert len(v.statements()) - before == 2
    assert numbers(less.kpi)[0] == close(total(world, LAST_7, where="e.region_code IN ('code_1', 'code_2')"))
    assert numbers(full.kpi)[0] == close(total(world, LAST_7)) == numbers(again.kpi)[0]


def test_a_failed_block_does_not_stop_another(world, cube, keys):
    """SAV-8 (server part). Assumption: a failed warehouse query is 200 with status `error`, so the block can offer
    "Try again"."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")

    class Broken:
        dialect = cube.eng.dialect
        _models = cube.eng._models
        register = cube.eng.register

        async def run(self, *a, **kw):
            raise RuntimeError("warehouse down")

    failed = v.run(view_id, engine=Broken())
    assert failed.status == "error" and failed.message and failed.kpi is None
    assert "warehouse down" not in failed.message
    assert v.run(view_id).status == "ok"


class Wrapped:
    """The real engine, with one change in what a run does."""

    def __init__(self, engine, run):
        self.dialect, self._models, self.register = engine.dialect, engine._models, engine.register
        self.run = run


def test_the_code_of_a_refused_statement_is_traced_and_not_sent(world, cube, keys):
    """Decision 5: a failed warehouse query is 200 with status `error`; the code goes to the trace only."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")

    async def run(ir, *a, **kw):
        return EngineResult([], [*ir.measures], "error", "load_window", "SELECT 1", [])

    res = v.post(f"/views/{view_id}/run", {}, engine=Wrapped(cube.eng, run))
    assert res.status_code == 200 and res.json()["status"] == "error", refused(res)
    assert "load_window" not in res.text
    assert "load_window" in [e[5].get("error_code") for e in v.deps.trace.events]


def test_a_pinned_visual_is_never_that_of_another_plan(world, cube, keys):
    """SAV-14: two plans that differ only by a filter. When the run of the pinned one fails, the block is `error`,
    never the chart or the table of the other plan."""
    two = ui.sq(1, plans=[world.ir(time=RELATIVE_30, dimensions=[REGION],
                                   filters=[Filter(member=TIER, op="eq", values=[tier])])
                          for tier in ("tier_1", "tier_2")])
    v = views(world, cube, keys, two)
    assert len(v.turn.answers[0].charts) == 2, v.turn.answers[0].charts
    view_id = v.pin("charts", 1)
    assert pairs(v.run(view_id).chart) == close(grouped(world, LAST_30, where="s.tier = 'tier_2'"))

    async def run(ir, *a, **kw):
        if any("tier_2" in f.values for f in ir.filters):
            raise RuntimeError("warehouse down")
        return await cube.eng.run(ir, *a, **kw)

    block = v.run(view_id, engine=Wrapped(cube.eng, run))
    assert block.status == "error" and block.chart is None and block.table is None, block


def test_a_sort_moves_the_texts_with_their_rows():
    """SAV-10, UI-1: `text`, `tone` and `share_text` belong to a row; a value that is no number stays last."""
    data = VisualData(columns=["d", "m"], rows=[["a", 1], ["b", "hidden"], ["c", 3]],
                      text=[["a", "1"], ["b", "h"], ["c", "3"]], tone=[[None, "worse"], [None, None], [None, "better"]],
                      share_text=["25%", None, "75%"])
    out = ordered(data, "m", "desc")
    assert out.rows == [["c", 3], ["a", 1], ["b", "hidden"]]
    assert out.text == [["c", "3"], ["a", "1"], ["b", "h"]]
    assert out.tone == [[None, "better"], [None, "worse"], [None, None]]
    assert out.share_text == ["75%", "25%", None]


def test_the_served_app_has_a_value_source_without_more_wiring(world, cube, keys):
    """SAV-9: `build_app(engine=, llm=)` alone: a filter of a run is checked with the engine's gateway."""
    wired = serve.build_turn_deps(dbname=cube.pb_db, public_key=keys.pub, engine=cube.eng, llm=object(),
                                  embed_fn=lambda texts: [])
    v = views(world, cube, keys)
    v.deps = replace(v.deps, distinct_for=wired.distinct_for)
    res = v.get("/values", area="view_a", dimension=REGION)
    assert res.status_code == 200 and res.json()["values"], refused(res)


# ================================================================ period, filter, sort (SAV-9, 10, 13, 15, 16)
@pytest.mark.parametrize("time_range", [RELATIVE_30, JANUARY], ids=["relative", "fixed_dates"])
def test_period_days_means_the_last_complete_days(world, cube, keys, time_range):
    """SAV-15: `period_days: 7` also replaces fixed dates."""
    v = views(world, cube, keys, plan(world, time=time_range))
    block = v.run(v.pin("kpi_cards"), {"period_days": 7})
    assert numbers(block.kpi)[0] == close(total(world, LAST_7))


def two_sides(v, body) -> list[float]:
    """The two sides of a comparison: the turn shows one KPI card for each (card 0 and card 1), each is pinned."""
    assert len(v.turn.answers[0].kpi_cards) >= 2, v.turn.answers[0].kpi_cards
    out = []
    for index in (0, 1):
        block = v.run(v.pin("kpi_cards", index), body)
        assert block.status == "ok", block
        out.append(numbers(block.kpi)[0])
    return out


def test_the_previous_period_follows_the_new_days(world, cube, keys):
    """SAV-15: a previous-period comparison compares with the days before the new ones."""
    v = views(world, cube, keys, plan(world, time=JANUARY, compare=Compare(kind="previous_period")))
    current, previous = two_sides(v, {"period_days": 30})
    assert current == close(total(world, LAST_30)) and previous == close(total(world, PREVIOUS_30))


def test_period_days_leaves_two_named_periods(world, cube, keys):
    """SAV-15: not applied to a comparison of two named periods."""
    compare = Compare(kind="arbitrary_periods", period_a=JANUARY,
                      period_b=TimeRange(kind="absolute", start="2024-01-01", end="2024-02-01"))
    v = views(world, cube, keys, plan(world, time=None, compare=compare))
    current, previous = two_sides(v, {"period_days": 7})
    assert current == close(total(world, JAN)) and previous == close(total(world, ("2024-01-01", "2024-02-01")))
    assert v.run(v.pin("kpi_cards"), {"period_days": 7}).filters_not_used == ["Period"]


def test_period_days_uses_the_new_days_for_both_groups(world, cube, keys):
    """SAV-15: a comparison of two groups uses the new days for both sides."""
    sides = {f"filter_{side}": [Filter(member=REGION, op="eq", values=[code])]
             for side, code in (("left", "code_1"), ("right", "code_2"))}
    v = views(world, cube, keys, plan(world, time=JANUARY, compare=Compare(kind="segments", **sides)))
    left, right = two_sides(v, {"period_days": 7})
    assert left == close(total(world, LAST_7, where="e.region_code = 'code_1'"))
    assert right == close(total(world, LAST_7, where="e.region_code = 'code_2'"))


def test_a_filter_on_a_hidden_dimension_does_not_reveal_it(world, cube, keys):
    """SAV-16, UI-9: a dimension that this user may not see is refused like one that does not exist."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    assert v.run(view_id, role=LIMITED).status == "ok"
    res = v.post(f"/views/{view_id}/run", {"filters": [{"dimension": TIER, "value": "tier_1"}]}, role=LIMITED)
    assert refused(res) == (422, {"detail": "invalid_request"})
    assert GRADE.lower() not in res.text.lower()


def test_a_filter_replaces_the_filter_of_its_dimension(world, cube, keys):
    """SAV-16: "equals value" replaces each filter on the dimension; the other filters stay."""
    filters = [Filter(member=REGION, op="eq", values=["code_1"]), Filter(member=TIER, op="eq", values=["tier_1"])]
    v = views(world, cube, keys, plan(world, filters=filters))
    block = v.run(v.pin("kpi_cards"), {"filters": [{"dimension": REGION, "value": "code_2"}]})
    assert numbers(block.kpi)[0] == close(total(world, LAST_30, where="e.region_code = 'code_2' AND s.tier = 'tier_1'"))
    assert block.filters_not_used == []


def test_a_filter_that_cannot_be_applied_is_reported(world, cube, keys):
    """SAV-9, SAV-16: a comparison of two groups made by the dimension keeps its groups. Assumption:
    `filters_not_used` holds the label of the dimension."""
    sides = {f"filter_{side}": [Filter(member=REGION, op="eq", values=[code])]
             for side, code in (("left", "code_1"), ("right", "code_2"))}
    v = views(world, cube, keys, plan(world, compare=Compare(kind="segments", **sides)))
    left, right = two_sides(v, {"filters": [{"dimension": REGION, "value": "code_3"}]})
    assert left == close(total(world, LAST_30, where="e.region_code = 'code_1'"))
    assert right == close(total(world, LAST_30, where="e.region_code = 'code_2'"))
    block = v.run(v.pin("kpi_cards"), {"filters": [{"dimension": REGION, "value": "code_3"}]})
    assert block.status == "ok" and block.filters_not_used == ["Alpha Area"], block.filters_not_used


def test_a_forbidden_value_is_answered_as_an_unknown_one(world, cube, keys):
    """SAV-9, UI-9. Assumption: both are 422 `invalid_request`."""
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")

    def body(value):
        return {"filters": [{"dimension": REGION, "value": value}]}

    allowed = v.run(view_id, body("code_1"), role=GRANTS)
    assert numbers(allowed.kpi)[0] == close(total(world, LAST_30, where="e.region_code = 'code_1'"))
    before = len(v.statements())
    forbidden = v.post(f"/views/{view_id}/run", body("code_3"), role=GRANTS)
    unknown = v.post(f"/views/{view_id}/run", body("code_999"), role=GRANTS)
    assert refused(forbidden) == (422, {"detail": "invalid_request"}) == refused(unknown)
    assert len(v.statements()) == before


def test_a_sort_is_a_new_run(world, cube, keys):
    """SAV-10: the server sorts; SAV-13: `row_count` is the number of rows, and nothing is cut."""
    v = views(world, cube, keys, by_region(world))
    view_id = v.pin()
    expected = grouped(world, LAST_30)
    groups = len(ref(world.dsn, "SELECT DISTINCT region_code FROM wh_a.events_a WHERE date_a >= %s AND date_a < %s",
                     LAST_30))
    plain = v.run(view_id)
    assert (plain.row_count, plain.truncated) == (groups, False)
    column = next(c for c, x in zip(plain.chart.data.columns, plain.chart.data.rows[0]) if isinstance(x, (int, float)))
    for direction, reverse in (("asc", False), ("desc", True)):
        block = v.run(view_id, {"sort": {"column": column, "direction": direction}})
        visual = block.table or block.chart
        assert list(pairs(visual)) == sorted(expected, key=expected.get, reverse=reverse), direction
        assert pairs(visual) == close(expected)


def test_a_sort_of_a_cut_list_sorts_all_rows(world, cube, keys, monkeypatch):
    """SAV-10, SAV-13: a cut list sorted ascending is a new run: the smallest groups of all rows, and it says that it
    is cut. The row limit is made 3, so a list keeps 2 rows."""
    v = views(world, cube, keys, by_region(world))
    view_id = v.pin()
    monkeypatch.setattr(cube_engine, "LIMITS", replace(cube_engine.LIMITS, gateway_row_limit=3))
    plain = v.run(view_id)
    assert plain.truncated is True
    column = next(c for c, x in zip(plain.chart.data.columns, plain.chart.data.rows[0]) if isinstance(x, (int, float)))
    block = v.run(view_id, {"sort": {"column": column, "direction": "asc"}})
    smallest = ref(world.dsn, "SELECT region_code, SUM(amount_a) FROM wh_a.events_a WHERE date_a >= %s "
                              "AND date_a < %s GROUP BY 1 ORDER BY 2 LIMIT 2", LAST_30)
    visual = block.table or block.chart
    assert block.truncated is True and len(visual.data.rows) == 2 == block.row_count
    assert sorted(numbers(visual)) == close(sorted(float(x) for _, x in smallest))


# ================================================================ the same visual again (SAV-14)
def two_charts(world, cube, keys) -> Views:
    two = ui.sq(1, plans=[world.ir(time=RELATIVE_30, dimensions=[REGION], measures=[m]) for m in (A, B)])
    v = views(world, cube, keys, two)
    assert len(v.turn.answers[0].charts) >= 2, v.turn.answers[0].charts
    return v


def test_a_pinned_visual_is_found_by_its_names_not_its_position(world, cube, keys):
    """SAV-14: the stored answer has its charts in the other order than a run makes them."""
    v = two_charts(world, cube, keys)
    record, = v.deps.conversations.records()
    record.response["answers"][0]["charts"].reverse()
    v.deps.conversations.save(SimpleNamespace(tenant_id=world.tenant, user=SimpleNamespace(user_id="user_1")), record)
    first = record.response["answers"][0]["charts"][0]
    assert first["measure"] in (A, B)
    expr = SUM_B if first["measure"] == B else SUM_A
    block = v.run(v.pin("charts", 0))
    assert pairs(block.chart) == close(grouped(world, LAST_30, expr=expr))


def test_a_visual_without_a_match_gives_the_table_or_unavailable(world, cube, keys):
    """SAV-14: no visual of the run has these names."""
    v = views(world, cube, keys, by_region(world))
    record, = v.deps.conversations.records()
    record.response["answers"][0]["charts"][0]["dimension"] = SITE_AREA
    v.deps.conversations.save(SimpleNamespace(tenant_id=world.tenant, user=SimpleNamespace(user_id="user_1")), record)
    block = v.run(v.pin())
    assert block.chart is None
    if block.table is None:
        assert block.status == "unavailable" and block.message
    else:
        assert pairs(block.table) == close(grouped(world, LAST_30))


# ================================================================ standard views (SAV-11)
def test_the_metric_block(world, cube, keys):
    """SAV-11: `metric` fills kpi, previous, change and trend from the page settings. Assumption: `period_days`
    sets its period and the period before it."""
    v = views(world, cube, keys)
    block = v.run("std:view_a:metric", {"period_days": 30})
    now, before = total(world, LAST_30), total(world, PREVIOUS_30)
    assert block.status == "ok" and numbers(block.kpi)[0] == close(now)
    assert block.previous.value == close(before)
    assert block.change is not None and block.change.tone == ("better" if now > before else "worse")
    assert sum(numbers(block.trend)) == close(now)


def test_the_all_kpis_block(world, cube, keys):
    """SAV-11: `kpis` is a table of previous, current, difference and change of the default KPIs."""
    v = views(world, cube, keys)
    block = v.run("std:view_a:kpis", {"period_days": 30})
    now, before = total(world, LAST_30), total(world, PREVIOUS_30)
    found = numbers(block.table)
    for value in (now, before, now - before):
        assert any(x == close(value) for x in found), (value, found)


@pytest.mark.parametrize("kind, field, column", [
    ("ranking", "table", "e.region_code"), ("ranking", "chart", "e.region_code"), ("split", "chart", "s.tier")])
def test_ranking_and_split_use_the_page_dimensions(world, cube, keys, kind, field, column):
    """SAV-11, PAGE-3, PAGE-4."""
    v = views(world, cube, keys)
    block = v.run(f"std:view_a:{kind}", {"period_days": 30})
    assert pairs(getattr(block, field)) == close(grouped(world, LAST_30, column))


@pytest.mark.parametrize("kind", ["trend", "split_over_time"])
def test_the_time_blocks_add_up_to_the_total(world, cube, keys, kind):
    """SAV-11. Assumption: the points of the chart are all rows of the period."""
    v = views(world, cube, keys)
    block = v.run(f"std:view_a:{kind}", {"period_days": 30})
    assert block.status == "ok" and sum(numbers(block.chart)) == close(total(world, LAST_30))


def test_a_standard_view_is_made_without_storage(world, cube, keys):
    """SAV-11, 6.1 API: POST /views of a standard view gives the id `std:<area>:<kind>`."""
    v = views(world, cube, keys)
    res = v.post("/views", {"standard": "kpis", "area": "view_a"})
    assert res.status_code == 201 and res.json()["view_id"] == "std:view_a:kpis", refused(res)


def test_a_kind_without_its_setting_does_not_exist(cube, fixture_alpha, keys):
    """SAV-11: a model without page settings has no `ranking` and no `split`."""
    world = publish(cube, fixture_alpha, labels)
    v = views(world, cube, keys)
    assert v.run("std:view_a:kpis", {"period_days": 30}).status == "ok"      # default_kpis exists
    for kind in ("ranking", "split", "split_over_time"):
        assert refused(v.post(f"/views/std:view_a:{kind}/run", {})) == NOT_FOUND, kind


def test_a_standard_view_of_a_hidden_member_gives_no_name(world, cube, keys):
    """SAV-4, SAV-11: POST /views of a kind whose setting this user may not see is like a kind that is not there."""
    v = views(world, cube, keys)
    res = v.post("/views", {"standard": "split", "area": "view_a"}, role=LIMITED)
    assert refused(res) == NOT_FOUND, "no title with the name of the hidden dimension"
    assert v.run("std:view_a:split", role=LIMITED).status == "no_access"


def test_a_filtered_view_twice_sends_no_second_query(cube, fixture_alpha, keys):
    """SAV-7, HOM-9: also the check of the filter value comes from the cache on the second run."""
    world = publish(cube, fixture_alpha, paged)
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")

    def sent() -> int:
        with admin_conn_to(cube.pb_db) as conn:
            return conn.execute("SELECT count(*) FROM phase_b.gateway_audit WHERE tenant_id = %s "
                                "AND (sql LIKE %s OR sql LIKE %s)",
                                (world.tenant, "%DISTINCT%region_code%", "%amount_a%")).fetchone()[0]

    body = {"period_days": 7, "filters": [{"dimension": REGION, "value": "code_2"}]}
    before = sent()
    v.run(view_id, body)
    first = sent()
    v.run(view_id, body)
    assert first - before == 2 and sent() == first, (before, first, sent())


# ================================================================ extra blocks (SAV-12)
def extras(v: Views, card="sq_1") -> list:
    res = v.get(f"/turns/{v.turn.turn_id}/cards/{card}/extras")
    assert res.status_code == 200, refused(res)
    return ExtrasReply.model_validate(res.json()).blocks


def kinds(blocks) -> dict:
    return {b.view_id.rsplit(":", 1)[-1]: b.load for b in blocks}


def test_extra_blocks_of_a_data_card_with_one_plan(world, cube, keys):
    """SAV-12: `kpis` and `ranking` at once, `split_over_time` when opened; they use the filters and dates of the
    card."""
    tier_1 = [Filter(member=TIER, op="eq", values=["tier_1"])]
    v = views(world, cube, keys, plan(world, time=JANUARY, filters=tier_1))
    before = len(v.statements())
    blocks = extras(v)
    assert len(v.statements()) == before, "listing the blocks sends no query"
    assert kinds(blocks) == {"kpis": "now", "ranking": "now", "split_over_time": "on_open"}
    assert all(b.view_id.startswith(f"x:{v.turn.turn_id}:sq_1:") and b.title for b in blocks)
    ranking = next(b.view_id for b in blocks if b.view_id.endswith(":ranking"))
    block = v.run(ranking)
    assert pairs(block.table) == close(grouped(world, JAN, where="s.tier = 'tier_1'"))
    assert refused(v.post(f"/views/{ranking}/run", {}, uid="user_2")) == NOT_FOUND


def test_a_block_that_repeats_the_asked_visual_is_left_out(world, cube, keys):
    """SAV-12: the card already is the ranking."""
    v = views(world, cube, keys, by_region(world))
    assert "ranking" not in kinds(extras(v)) and "kpis" in kinds(extras(v))


def test_a_card_with_two_plans_has_no_extra_blocks(world, cube, keys):
    """SAV-12."""
    assert extras(two_charts(world, cube, keys)) == []


# ================================================================ values of the board filters (6.1 API, SAV-9)
def test_values_are_those_that_the_user_may_see(world, cube, keys):
    """6.1 API. Assumption: a dimension that is no page dimension is 422 `invalid_request`."""
    v = views(world, cube, keys)

    def listed(role=None):
        res = v.get("/values", role=role, area="view_a", dimension=REGION)
        assert res.status_code == 200, refused(res)
        reply = ValuesReply.model_validate(res.json())
        assert reply.label == "Alpha Area" and reply.truncated is False
        return sorted(x.value for x in reply.values)

    assert listed() == sorted(grouped(world, ("2024-01-01", "2026-01-01")))
    assert listed(GRANTS) == ["code_1", "code_2"]
    other = v.get("/values", area="view_a", dimension="segments_a.seg_name")
    assert refused(other) == (422, {"detail": "invalid_request"})


# ================================================================ decisions of the lead (24 Dec)
def three_kpis(doc):
    paged(doc)
    h.views(doc)[0]["ext"]["default_kpis"] = [A, B, "events_a.ratio_a"]


def test_ranking_detail_of_one_value(cube, fixture_alpha, keys):
    """SAV-11, HOM-6: `ranking_detail` takes the chosen value as a filter on the ranking dimension: current, change,
    trend, share of the total, and the other default KPIs of that value."""
    world = publish(cube, fixture_alpha, three_kpis)
    v = views(world, cube, keys)
    view_id = "std:view_a:ranking_detail"
    block = v.run(view_id, {"filters": [{"dimension": REGION, "value": "code_1"}]})
    one = "e.region_code = 'code_1'"
    now, before = total(world, LAST_30, where=one), total(world, PREVIOUS_30, where=one)
    assert block.status == "ok" and numbers(block.kpi)[0] == close(now)
    assert block.change.tone == ("better" if now > before else "worse")
    assert sum(numbers(block.trend)) == close(now)
    assert block.share.value == pytest.approx(now / total(world, LAST_30), abs=1e-6)
    ratio = "SUM(e.amount_a) / NULLIF(SUM(e.qty_a), 0)"
    assert [x.label for x in block.others] == ["Alpha Quantity", "Ratio a"]
    assert [x.value.value for x in block.others] == close([total(world, LAST_30, SUM_B, one),
                                                           total(world, LAST_30, ratio, one)])
    assert all(x.change is not None for x in block.others)
    assert refused(v.post(f"/views/{view_id}/run", {})) == (422, {"detail": "invalid_request"})


def test_the_all_kpis_block_of_several_measures(cube, fixture_alpha, keys):
    """SAV-11: one row for each default KPI, in their order."""
    world = publish(cube, fixture_alpha, three_kpis)
    v = views(world, cube, keys)
    rows = v.run("std:view_a:kpis").table.data.rows
    assert [r[0] for r in rows] == ["Alpha Amount", "Alpha Quantity", "Ratio a"]
    assert [r[2] for r in rows][:2] == close([total(world, LAST_30), total(world, LAST_30, SUM_B)])
    assert [r[1] for r in rows][:2] == close([total(world, PREVIOUS_30), total(world, PREVIOUS_30, SUM_B)])


def test_focus_waits_for_step_17(world, cube, keys):
    """SAV-11: `focus` is not built yet."""
    v = views(world, cube, keys)
    assert refused(v.post("/views/std:view_a:focus/run", {})) == NOT_FOUND


def test_a_period_on_fixed_dates_is_no_longer_fixed(world, cube, keys):
    """Decision 14: `period_days` replaced the fixed dates, so this result has `fixed_period: false`."""
    v = views(world, cube, keys, plan(world, time=JANUARY))
    view_id = v.pin("kpi_cards")
    assert v.run(view_id).fixed_period is True
    assert v.run(view_id, {"period_days": 7}).fixed_period is False


def test_plans_with_different_periods_keep_them(world, cube, keys):
    """SAV-15: not applied to a card whose plans have different periods."""
    card = ui.sq(1, plans=[world.ir(time=JANUARY, dimensions=[REGION]),
                           world.ir(time=RELATIVE_30, dimensions=[REGION], measures=[B])])
    v = views(world, cube, keys, card)
    first, second = v.pin("charts", 0), v.pin("charts", 1)
    one, two = v.run(first, {"period_days": 7}), v.run(second, {"period_days": 7})
    assert pairs(one.chart) == close(grouped(world, JAN))
    assert pairs(two.chart) == close(grouped(world, LAST_30, expr=SUM_B))
    assert one.filters_not_used == ["Period"] == two.filters_not_used


def two_areas(doc):
    """A second area that has no tier."""
    paged(doc)
    first = h.views(doc)[0]
    h.views(doc).append({"name": "view_s", "datasets": ["events_a"], "measures": [A], "dimensions": [REGION],
                         "time_dimensions": list(first["time_dimensions"]),
                         "ext": {"default_time_dim": "events_a.date_a"}})


def test_a_dimension_that_is_not_in_the_area_is_reported(cube, fixture_alpha, keys):
    """SAV-16: the user may see the dimension, but the area of the card has none: left out and named."""
    world = publish(cube, fixture_alpha, two_areas)
    v = views(world, cube, keys, ui.sq(1, plans=[world.ir(view="view_s", time=RELATIVE_30)]))
    block = v.run(v.pin("kpi_cards"), {"filters": [{"dimension": TIER, "value": "tier_1"}]})
    assert block.status == "ok" and block.filters_not_used == [GRADE]
    assert numbers(block.kpi)[0] == close(total(world, LAST_30))


def ratio_is_main(doc):
    paged(doc)
    h.views(doc)[0]["ext"]["page"]["main_measure"] = "events_a.ratio_a"


def test_a_measure_that_cannot_be_added_is_never_split_over_time(cube, fixture_alpha, keys):
    """HOM-3, CHT-4: one line, and no stacked columns: the parts of a ratio do not add up to it."""
    world = publish(cube, fixture_alpha, ratio_is_main)
    v = views(world, cube, keys)
    assert v.run("std:view_a:trend").chart.kind == "line"
    assert refused(v.post("/views/std:view_a:split_over_time/run", {})) == NOT_FOUND
    assert kinds(extras(v)) == {"kpis": "now", "ranking": "now"}


def one_area_role(doc):
    two_areas(doc)
    h.tenant(doc)["roles"].append({"name": "role_only_s", "access_scope": "all_rows", "allowed_views": ["view_s"]})


def test_a_forbidden_area_is_answered_as_an_unknown_one(cube, fixture_alpha, keys):
    """UI-9: the reply does not tell that the area exists."""
    world = publish(cube, fixture_alpha, one_area_role)
    v = views(world, cube, keys)
    assert v.run("std:view_a:kpis").status == "ok"                                              # control: it exists
    assert v.get("/me", role="role_only_s").status_code != 403                                  # control: a valid user
    for area in ("view_a", "no_such_area"):
        assert refused(v.post(f"/views/std:{area}:kpis/run", {}, role="role_only_s")) == NOT_FOUND, area


def without_region(code):
    def mutate(doc):
        paged(doc)
        h.views(doc)[0]["ext"]["default_filters"] = [
            {"filter": {"member": REGION, "op": "neq", "values": [code]}, "overridable": True}]
    return mutate


def test_defaults_are_applied_again(cube, fixture_alpha, keys):
    """SAV-5: the view holds no default of the day of the turn; a run takes the defaults of today's model."""
    world = publish(cube, fixture_alpha, without_region("code_5"))
    v = views(world, cube, keys)
    view_id = v.pin("kpi_cards")
    keep = "(e.region_code <> '{}' OR e.region_code IS NULL)"
    assert numbers(v.run(view_id).kpi)[0] == close(total(world, LAST_30, where=keep.format("code_5")))
    fx = SimpleNamespace(name="alpha", dsn=world.dsn, model=FIXTURES / "alpha" / "model.yaml")
    doc = w4.doc_of(fx)
    without_region("code_4")(doc)
    new = w4.publish_doc(fx, cube.pb_db, doc, tenant=world.tenant, index=True)
    w4.release_version(cube.pb_db, world.tenant, world.version, new.version)
    assert numbers(v.run(view_id).kpi)[0] == close(total(world, LAST_30, where=keep.format("code_4")))


def test_a_view_from_a_follow_up_has_fixed_dates(world, cube, keys):
    """SAV-5, CNV-13: a follow-up keeps the exact dates of the earlier answer."""
    v = views(world, cube, keys, real=True)
    edit = {"op": "replace_filter", "filter": {"member": REGION, "op": "eq", "values": ["code_1"]}}
    reply = {"tool_calls": [], "output": {"sub_questions": [], "overflow_clauses": [],
                                          "follow_up": {"edits": [edit]}}}
    v.turn = ui.ask(ui.with_llm(v.deps, reply), ui.token(world, keys), "and for code_1", session_id=v.session_id)
    assert v.turn.answers[0].status == "ok", v.turn.answers[0]
    res = v.post("/views", v.body("kpi_cards", card=v.turn.answers[0].sub_question_id))
    assert res.status_code == 201 and res.json()["fixed_period"] is True, refused(res)
    block = v.run(res.json()["view_id"], today=LATER)
    assert numbers(block.kpi)[0] == close(total(world, LAST_30, where="e.region_code = 'code_1'"))


def test_a_chart_kind_must_be_one_of_the_visual(world, cube, keys):
    """6.1 API: the kind of the chart, or one of its alternatives; anything else is 422."""
    v = views(world, cube, keys, by_region(world))
    kind = v.turn.answers[0].charts[0].kind
    assert v.run(v.pin(chart_kind=kind)).chart.kind == kind
    assert refused(v.post("/views", v.body(chart_kind="scatter"))) == (422, {"detail": "invalid_request"})
    assert refused(v.post("/views", v.body(index=9))) == (422, {"detail": "invalid_request"})


def test_a_stored_view_after_a_lost_column(world, cube, keys):
    """CNV-9, SAV-4, real store and real access: the old turn is hidden (nothing can be made from it), and the view
    that was stored before gives `no_access`."""
    v = views(world, cube, keys, plan(world, dimensions=[TIER]), real=True)
    view_id = v.pin()
    assert v.run(view_id).status == "ok"
    extras_path = f"/turns/{v.turn.turn_id}/cards/sq_1/extras"
    block_id = v.get(extras_path).json()["blocks"][0]["view_id"]
    assert refused(v.post("/views", v.body(), role=LIMITED)) == NOT_FOUND
    assert refused(v.get(extras_path, role=LIMITED)) == NOT_FOUND
    assert refused(v.post(f"/views/{block_id}/run", {}, role=LIMITED)) == NOT_FOUND
    assert v.run(view_id, role=LIMITED).status == "no_access"


def test_a_stored_view_after_lost_rows(world, cube, keys):
    """CNV-9, SAV-4: with new row rules the old turn is hidden; the stored view runs with today's rows."""
    v = views(world, cube, keys, by_region(world), real=True)
    view_id = v.pin()
    assert refused(v.post("/views", v.body(), role=GRANTS)) == NOT_FOUND
    expected = grouped(world, LAST_30)
    assert pairs(v.run(view_id, role=GRANTS).chart) == close({k: expected[k] for k in ("code_1", "code_2")})


# ================================================================ storage (UI-12, UI-13)
def test_delete_client_removes_the_saved_views(cube, fixture_alpha, keys):
    """UI-13: the rows of `saved_views` carry the tenant and go with the client."""
    world = publish(cube, fixture_alpha, paged)
    v = views(world, cube, keys)
    v.pin("kpi_cards")
    count = "SELECT count(*) FROM phase_b.saved_views WHERE tenant_id = %s AND user_id = 'user_1'"
    with admin_conn_to(cube.pb_db) as conn:
        assert conn.execute(count, (world.tenant,)).fetchone()[0] == 1
        dt.delete_tenant(conn, world.tenant, langfuse_delete=lambda tenant: None)
        assert conn.execute(count, (world.tenant,)).fetchone()[0] == 0
