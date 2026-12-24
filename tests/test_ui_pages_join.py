"""Steps 15 and 16 together: the boards and the watchlist with the REAL saved views, standard views and plan runner (the
tests of each step use fakes for these). Expected numbers are hand-written SQL on fixture alpha. Synthetic names only."""
from __future__ import annotations

from decimal import Decimal

import pytest

from phase_b.flow import saved_views
from tests import ui_common as ui
from tests.conftest import admin_conn_to
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.test_ui_views import (A, GRANTS, LAST_30, REGION, SITE_AREA, TIER, Views, by_region, cube, keys, paged,  # noqa: F401
                                 publish, total)

UNKNOWN = {"detail": "invalid_request"}
STD = "std:view_a:ranking"
BLIND, NO_TIER = "role_no_measure_a", "role_no_tier"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


def _mutate(doc):
    paged(doc)
    h.views(doc)[0]["ext"]["default_kpis"] = [A]
    h.tenant(doc)["roles"] += [{"name": BLIND, "access_scope": "all_rows", "column_blocks": [A]},
                               {"name": NO_TIER, "access_scope": "all_rows", "column_blocks": [TIER]}]


@pytest.fixture(scope="module")
def world(cube, fixture_alpha):      # noqa: F811
    return publish(cube, fixture_alpha, _mutate)


@pytest.fixture
def v(world, cube, keys):      # noqa: F811
    """A turn in the real store of conversations, with one pinned chart per test."""
    made = Views(world, cube, keys, by_region(world), real=True)
    assert made.turn.answers[0].status == "ok"
    return made


def call(v, method, path, body=None, *, role=None, uid="user_1"):
    return v.client().request(method, path, json=body, headers=v.auth(role, uid))


def board(v, *view_ids, title="Board", **kw):
    return call(v, "POST", "/boards", {"title": title, "tiles": [{"view_id": x} for x in view_ids]}, **kw)


def made_board(v, *view_ids, **kw) -> dict:
    res = board(v, *view_ids, **kw)
    assert res.status_code == 201, (res.status_code, res.text)
    return res.json()


def preview(v, board_id, **kw) -> dict:
    found = call(v, "GET", "/boards", **kw).json()["boards"]
    return {t["view_id"]: t["title"] for b in found if b["board_id"] == board_id for t in b["preview"]}


def stored(v, view_id) -> int:
    with admin_conn_to(v.cube.pb_db) as conn:
        return conn.execute("SELECT count(*) FROM phase_b.saved_views WHERE tenant_id = %s AND view_id = %s",
                            (v.world.tenant, view_id)).fetchone()[0]


# ================================================================ boards
def test_a_board_shows_the_titles_of_a_pinned_and_a_standard_view(v):
    view_id = v.pin()
    title = v.run(view_id).title
    made = made_board(v, view_id, STD)
    shown = preview(v, made["board_id"])
    assert shown[view_id] == title != "" and shown[STD] == v.run(STD).title != ""


@pytest.mark.parametrize("bad", ["no_such_view", "std:view_a:no_kind", "std:no_area:ranking", "std:view_a:ranking_detail",
                                 "std:view_a:main", "std:view_a:metric:events_a.no_such",
                                 "x:t:c:ranking", "std:view_a"])
def test_a_view_that_does_not_exist_is_refused(v, bad):
    assert board(v, v.pin()).status_code == 201                                            # control
    res = board(v, bad)
    assert (res.status_code, res.json()) == (422, UNKNOWN)


def test_the_view_of_another_user_is_refused_as_an_unknown_one(v):
    view_id = v.pin()
    assert board(v, view_id).status_code == 201                                            # control
    res = board(v, view_id, uid="user_2")
    assert (res.status_code, res.json()) == (422, UNKNOWN)


def test_a_title_with_a_hidden_member_is_not_shown(v):
    """SAV-4: the stored title can name a member that this user may not see now."""
    view_id = v.pin()
    made = made_board(v, view_id, STD)
    title = preview(v, made["board_id"])[view_id]
    assert title != saved_views.NEUTRAL_TITLE                                              # control
    shown = preview(v, made["board_id"], role=BLIND)
    assert shown == {view_id: saved_views.NEUTRAL_TITLE, STD: ""}
    res = board(v, STD, role=BLIND)
    assert (res.status_code, res.json()) == (422, UNKNOWN)


def test_a_deleted_board_takes_only_its_own_views(v):
    """Q-4, on the real table: a view of two boards stays until the last one goes."""
    both, one = v.pin(), v.pin()
    first, second = made_board(v, both, one, STD), made_board(v, both)
    assert (stored(v, both), stored(v, one)) == (1, 1)                                      # control
    assert call(v, "DELETE", f"/boards/{first['board_id']}").status_code == 204
    assert (stored(v, both), stored(v, one)) == (1, 0)
    assert v.run(both).status == "ok"
    assert call(v, "DELETE", f"/boards/{second['board_id']}").status_code == 204
    assert stored(v, both) == 0


def test_a_delete_never_takes_the_view_of_another_user(v):
    """The same view id can be named by the board of another user only when it was stored so; row rights stop it."""
    from types import SimpleNamespace

    from phase_b.api import routes_boards
    from phase_b.db import connect
    from phase_b.db.user_scope import user_scope

    view_id = v.pin()
    for uid, left in (("user_2", 1), ("user_1", 0)):                                        # the second is the control
        ctx = SimpleNamespace(tenant_id=v.world.tenant, user=SimpleNamespace(user_id=uid))
        conn = connect.connect_app(v.cube.pb_db)
        try:
            with user_scope(conn, ctx.tenant_id, uid):
                routes_boards.drop_views(conn, ctx, [view_id])
        finally:
            conn.close()
        assert stored(v, view_id) == left, uid


def options(v, **kw) -> list[dict]:
    return call(v, "GET", "/boards", **kw).json()["options"]["areas"]


def test_the_offered_blocks_and_filters_follow_the_settings_and_the_rights(v):
    """DSH-3, DSH-5. Each offered kind can be made and run; each offered filter has its values."""
    area, = options(v)
    assert area["area"] == "view_a" and area["label"]
    kinds = {k["kind"]: k["label"] for k in area["kinds"]}
    dims = {f["dimension"]: f["label"] for f in area["filters"]}
    assert list(kinds) == ["metric", "trend", "split", "kpis", "ranking"] and list(dims) == [REGION, SITE_AREA]
    assert (kinds["metric"], kinds["trend"], kinds["kpis"]) == ("Metric", "Trend", "Performance")
    assert kinds["ranking"] == dims[REGION] and kinds["split"] not in ("", kinds["ranking"])
    for kind in kinds:
        res = call(v, "POST", "/views", {"standard": kind, "area": "view_a"})
        assert res.status_code == 201 and v.run(res.json()["view_id"]).status == "ok", kind
    for dimension in dims:
        assert v.get("/values", area="view_a", dimension=dimension).status_code == 200, dimension


def test_nothing_is_offered_that_the_user_may_not_see(v):
    """UI-9. Without the only KPI no kind is left; a hidden split dimension gives no kind and no name of it."""
    full, = options(v)
    assert "split" in [k["kind"] for k in full["kinds"]]                                    # control
    split = next(k["label"] for k in full["kinds"] if k["kind"] == "split")
    blind, = options(v, role=BLIND)
    assert blind["kinds"] == [] and [f["dimension"] for f in blind["filters"]] == [REGION, SITE_AREA]
    no_tier, = options(v, role=NO_TIER)
    assert [k["kind"] for k in no_tier["kinds"]] == ["metric", "trend", "kpis", "ranking"]
    assert split not in str(no_tier)


def test_an_area_without_page_settings_offers_nothing(cube, fixture_alpha, keys):      # noqa: F811
    def bare(doc):
        _mutate(doc)
        del h.views(doc)[0]["ext"]["page"], h.views(doc)[0]["ext"]["default_kpis"]

    made = Views(publish(cube, fixture_alpha, bare), cube, keys, real=True)
    assert options(made) == []


def test_a_kpi_card_of_home_can_be_a_tile(v):
    view_id = f"std:view_a:metric:{A}"
    shown = preview(v, made_board(v, view_id)["board_id"])
    assert shown == {view_id: v.run(view_id).title} and shown[view_id]
    res = board(v, view_id, role=BLIND)
    assert (res.status_code, res.json()) == (422, UNKNOWN)


# ================================================================ watchlist
def rule(v, limit, *, scope=None, above=True, role=None, uid="user_1"):
    body = {"area": "view_a", "measure": A, "above": above, "limit": limit, "enabled": True}
    res = call(v, "POST", "/watch-rules", body if scope is None else {**body, "scope_value": scope}, role=role, uid=uid)
    assert res.status_code == 201, (res.status_code, res.text)
    return res.json()


def checked(v, *, role=None, uid="user_1") -> list[dict]:
    res = call(v, "POST", "/watch-rules/check", role=role, uid=uid)
    assert res.status_code == 200, (res.status_code, res.text)
    return res.json()["rules"]


def text(value) -> str:
    return f"{Decimal(str(value)).quantize(Decimal('0.01')).normalize():,f} unit_a"


def test_a_rule_is_checked_with_the_rights_of_the_user(v):
    """DSH-10, DSH-11. All rows, one value, and a user with fewer rows; no AI."""
    every, limited = total(v.world, LAST_30), total(v.world, LAST_30, where="e.region_code IN ('code_1', 'code_2')")
    one = total(v.world, LAST_30, where="e.region_code = 'code_1'")
    assert 0 < one < limited < every                                                       # control
    limit = round((limited + every) / 2, 2)
    rule(v, limit, uid="w_1")
    rule(v, limit, scope="code_1", uid="w_1")
    a, b = checked(v, uid="w_1")
    assert (a["state"], a["value_text"]) == ("triggered", text(every))
    assert (b["state"], b["value_text"]) == ("within", text(one))
    low, _ = checked(v, uid="w_1", role=GRANTS)
    assert (low["state"], low["value_text"]) == ("within", text(limited))
    assert v.no_ai.calls == 0


def test_a_second_check_of_the_same_data_asks_no_second_query(v):
    """SAV-7, HOM-9 for the watchlist: the runner gives the freshness to the gateway."""
    rule(v, 1, uid="w_2")
    checked(v, uid="w_2")
    before = len(v.statements())
    assert before and checked(v, uid="w_2")[0]["state"] == "triggered"
    assert len(v.statements()) == before


def test_no_rows_is_no_data_and_a_failed_engine_is_unavailable(v, monkeypatch):
    from datetime import datetime, timezone

    rule(v, 1, uid="w_3")
    assert checked(v, uid="w_3")[0]["state"] == "triggered"                                # control
    late = v.client(datetime(2031, 1, 1, tzinfo=timezone.utc)).post("/watch-rules/check", headers=v.auth(uid="w_3"))
    assert late.json()["rules"][0]["state"] == "no_data"

    async def broken(*a, **kw):
        raise RuntimeError("ZZMARKER")

    monkeypatch.setattr("phase_b.flow.turn._data_card", broken)
    got = checked(v, uid="w_3")[0]
    assert got["state"] == "unavailable" and "ZZMARKER" not in str(got)
