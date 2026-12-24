"""Step 16 (server), boards (spec block EF, 6.2): DSH-1 to DSH-4, DSH-6, DSH-7, UI-8, UI-9, UI-12 (at the API),
UI-13 to UI-15. Also row security in the database, simultaneous saves and "delete a client". Synthetic names only."""
from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import psycopg
import pytest

from phase_b.db import connect
from phase_b.db.user_scope import user_scope
from tests import ui_common as ui
from tests.fixtures import helpers as h

ROLE_UNKNOWN = "role_not_in_the_model"       # B1 refuses it: zero grant roles
UNKNOWN = "00000000-0000-0000-0000-000000000000"
TITLES = {"v_a": "First view", "v_b": "Second view", "v_c": "Third view", "std:kpi": "Standard view"}
KINDS = ["kpi_card", "line", "bar_h", "bar_grouped", "bar_diverging", "donut", "stacked_bar", "treemap", "heatmap",
         "scatter"]
ROUTES = {          # name: (method, path, body or None, status of success)
    "list": ("GET", "/boards", None, 200),
    "create": ("POST", "/boards", {"title": "Another"}, 201),
    "open": ("GET", "/boards/{id}", None, 200),
    "save": ("PUT", "/boards/{id}", {"title": "Renamed", "tiles": [], "revision": 1}, 200),
    "pin": ("PUT", "/boards/{id}/pin", {"pinned": True}, 200),
    "start": ("PUT", "/preferences/start-page", {"board_id": "{id}"}, 200),
    "delete": ("DELETE", "/boards/{id}", None, 204),
}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(autouse=True)
def views(monkeypatch):
    """The hook titles_of: the views of TITLES and one own view "own_<user id>" per user. `calls` holds the ids of each
    call; an id in `gone` is a view that no longer exists."""
    seen = SimpleNamespace(calls=[], gone=set())

    def titles_of(api, ctx, view_ids):
        seen.calls.append(list(view_ids))
        known = TITLES | {f"own_{ctx.user.user_id}": "Own view"}
        return {v: known[v] for v in view_ids if v in known and v not in seen.gone}

    monkeypatch.setattr("phase_b.api.routes_boards.titles_of", titles_of)
    return seen


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


@pytest.fixture(scope="module")
def world(pb_db, fixture_alpha):
    """UTC, en_US."""
    return ui.make_world(fixture_alpha, pb_db)


@pytest.fixture(scope="module")
def other_world(pb_db, fixture_alpha):
    """Another tenant: Asia/Tokyo, de_DE."""
    def mutate(doc):
        tenant = h.tenant(doc)
        tenant["calendar"]["timezone"] = "Asia/Tokyo"
        tenant["locale"]["babel_locale"] = "de_DE"

    return ui.make_world(fixture_alpha, pb_db, mutate)


@pytest.fixture
def client(world, pb_db, keys):
    script = ui.plan_script(ui.sq(1, plans=[world.ir()]))
    return ui.served(pb_db, keys.pub, ui.make_deps(world, pb_db, keys.pub, script))


class User:
    """One user of one tenant at the API."""

    def __init__(self, client, world, keys, uid: str | None = None, role: str | None = None):
        self.client, self.uid = client, uid or f"u_{uuid.uuid4().hex[:12]}"
        self.headers = {"Authorization": f"Bearer {ui.token(world, keys, role=role, uid=self.uid)}"}

    def call(self, method, path, body=None, raw=None):
        kw = {"content": raw} if raw is not None else {} if body is None else {"json": body}
        return self.client.request(method, path, headers=self.headers, **kw)

    def create(self, title="Board", tiles=None) -> dict:
        return ok(self.call("POST", "/boards", {"title": title} | ({} if tiles is None else {"tiles": tiles})), 201)

    def get(self, board_id) -> dict:
        return ok(self.call("GET", f"/boards/{board_id}"))

    def save(self, board_id, revision, tiles, title="Board"):
        return self.call("PUT", f"/boards/{board_id}", {"title": title, "tiles": tiles, "revision": revision})

    def boards(self) -> list:
        return ok(self.call("GET", "/boards"))["boards"]

    def pin(self, board_id, pinned=True):
        return self.call("PUT", f"/boards/{board_id}/pin", {"pinned": pinned})

    def delete(self, board_id):
        return self.call("DELETE", f"/boards/{board_id}")

    def start(self, board_id):
        return self.call("PUT", "/preferences/start-page", {"board_id": board_id})

    def flags(self) -> dict:
        """title -> (pinned, start_page)."""
        return {b["title"]: (b["pinned"], b["start_page"]) for b in self.boards()}


@pytest.fixture
def user(client, world, keys):
    return User(client, world, keys)


@pytest.fixture
def user2(client, world, keys):
    return User(client, world, keys)


def ok(resp, status=200):
    assert resp.status_code == status, resp.text
    if status == 204:
        assert resp.content == b""
        return None
    return resp.json()


def refused(resp, status, code):
    assert resp.status_code == status, resp.text
    assert resp.json() == {"detail": code}


def tile(view_id="v_a", **kw) -> dict:
    return {"view_id": view_id, **kw}


def fill(value, board_id):
    """Put the board id in the place of "{id}" in a path or a body."""
    if isinstance(value, dict):
        return {k: fill(v, board_id) for k, v in value.items()}
    return value.replace("{id}", board_id) if isinstance(value, str) else value


# ================================================================ create, open, list
def test_a_new_board_has_revision_1_and_can_be_opened(user):
    """DSH-1: create without tiles and open."""
    board = user.create("My board")
    bid = board["board_id"]
    assert isinstance(bid, str) and bid
    assert board == {"board_id": bid, "title": "My board", "revision": 1, "pinned": False, "start_page": False,
                     "tiles": []}
    assert user.get(bid) == board


def test_tiles_keep_order_and_defaults_and_get_ids(user):
    """DSH-3, DSH-4: tiles keep their order; wide false, chart_kind null; a missing or empty tile_id is made by the
    server, a given one is kept."""
    board = user.create(tiles=[tile("v_c"), tile("v_a", tile_id="", wide=True, chart_kind="line"),
                               tile("v_b", tile_id="mine"), tile(f"own_{user.uid}")])
    tiles = board["tiles"]
    ids = [t.pop("tile_id") for t in tiles]
    assert tiles == [{"view_id": "v_c", "chart_kind": None, "wide": False},
                     {"view_id": "v_a", "chart_kind": "line", "wide": True},
                     {"view_id": "v_b", "chart_kind": None, "wide": False},
                     {"view_id": f"own_{user.uid}", "chart_kind": None, "wide": False}]
    assert ids[2] == "mine" and all(isinstance(i, str) and i for i in ids) and len(set(ids)) == 4
    assert [t["tile_id"] for t in user.get(board["board_id"])["tiles"]] == ids


def test_every_chart_kind_of_a_visual_is_accepted(user):
    """DSH-3: chart_kind is a VisualSpec kind."""
    board = user.create(tiles=[tile(chart_kind=k) for k in KINDS])
    assert [t["chart_kind"] for t in user.get(board["board_id"])["tiles"]] == KINDS


def test_each_save_adds_one_revision_add_move_resize_remove(user):
    """DSH-2, DSH-4: add, move, resize and remove are saves; the revision grows by 1 each time."""
    bid = user.create()["board_id"]
    a = {"tile_id": "a", "view_id": "v_a", "chart_kind": None, "wide": False}
    b = {"tile_id": "b", "view_id": "v_b", "chart_kind": "bar_h", "wide": False}
    steps = [[a], [a, b], [b, a], [b, a | {"wide": True}], [b]]
    for revision, tiles in enumerate(steps, 1):
        saved = ok(user.save(bid, revision, tiles, title=f"Title {revision}"))
        assert saved == {"board_id": bid, "title": f"Title {revision}", "revision": revision + 1, "pinned": False,
                         "start_page": False, "tiles": tiles}
        assert user.get(bid) == saved


def test_a_save_with_an_old_revision_is_a_conflict_and_changes_nothing(user, user2):
    """DSH-2: 409; DSH-7: another user with the same old revision gets 404, not 409."""
    bid = user.create()["board_id"]
    current = ok(user.save(bid, 1, [tile(tile_id="a")], title="Second"))
    refused(user.save(bid, 1, [tile("v_b")], title="Stale"), 409, "conflict")
    refused(user2.save(bid, 1, [tile("v_b")], title="Stale"), 404, "not_found")
    assert user.get(bid) == current
    assert ok(user.save(bid, 2, [], title="Third"))["revision"] == 3


def test_the_list_shows_count_and_the_first_two_views(user):
    """DSH-1: block_count and preview (first two tiles, titles from titles_of); no board gives an empty list."""
    assert user.boards() == []
    full = user.create("Full", [tile("v_c"), tile(f"own_{user.uid}"), tile("v_a")])
    empty = user.create("Empty")
    rows = {b["title"]: b for b in user.boards()}
    for row in rows.values():
        assert isinstance(row.pop("edited_text"), str)
    assert rows == {
        "Full": {"board_id": full["board_id"], "title": "Full", "block_count": 3, "pinned": False,
                 "start_page": False, "preview": [{"view_id": "v_c", "title": "Third view"},
                                                  {"view_id": f"own_{user.uid}", "title": "Own view"}]},
        "Empty": {"board_id": empty["board_id"], "title": "Empty", "block_count": 0, "pinned": False,
                  "start_page": False, "preview": []},
    }


def test_the_list_has_the_newest_edit_first(user):
    """DSH-1: order by last save."""
    old = user.create("Old")["board_id"]
    user.create("Middle")
    user.create("New")
    assert [b["title"] for b in user.boards()] == ["New", "Middle", "Old"]
    ok(user.save(old, 1, [], title="Old"))
    assert [b["title"] for b in user.boards()] == ["Old", "New", "Middle"]


@pytest.mark.parametrize("which, expected", [("world", "Edited Mar 10, 2025"),
                                             ("other_world", "Edited 11.03.2025")])
def test_edited_text_is_a_date_of_the_tenant(request, client, keys, admin_conn, which, expected):
    """DSH-1, UI-1: medium date of the tenant's locale, in the tenant's time zone."""
    user = User(client, request.getfixturevalue(which), keys)
    bid = user.create()["board_id"]
    done = admin_conn.execute("UPDATE phase_b.boards SET updated_at = '2025-03-10 23:30:00+00' "
                              "WHERE board_id::text = %s", (bid,))
    assert done.rowcount == 1
    assert [b["edited_text"] for b in user.boards()] == [expected]


def test_the_titles_are_asked_once_for_the_whole_list(user, views):
    """DSH-1: one call of titles_of for a request, with each preview view once (not once per board or tile)."""
    user.create("One", [tile("v_a"), tile("v_b"), tile(f"own_{user.uid}")])
    user.create("Two", [tile("v_b"), tile("v_a")])
    user.create("Three", [tile("v_c")])
    views.calls.clear()
    assert len(user.boards()) == 3
    assert [sorted(c) for c in views.calls] == [["v_a", "v_b", "v_c"]]


def test_a_tile_whose_view_is_gone_may_stay_but_cannot_be_added(user, views):
    """DSH-3, DSH-7: a stored tile (same tile_id and view_id) is saved again; a new tile needs a view."""
    old = {"tile_id": "a", "view_id": "v_a", "chart_kind": None, "wide": False}
    bid = user.create("Has it", [old])["board_id"]
    other = user.create("Other")["board_id"]
    views.gone.add("v_a")
    assert [b["preview"] for b in user.boards() if b["board_id"] == bid] == [[{"view_id": "v_a", "title": ""}]]
    kept = ok(user.save(bid, 1, [old | {"wide": True}, tile("v_b")]))
    assert kept["tiles"][0] == old | {"wide": True} and kept["revision"] == 2
    for added in ([old, tile("v_a", tile_id="new")], [old, tile("v_a")], [old | {"view_id": "v_missing"}]):
        refused(user.save(bid, 2, added), 422, "invalid_request")
    refused(user.save(other, 1, [old]), 422, "invalid_request")
    refused(user.call("POST", "/boards", {"title": "New", "tiles": [old]}), 422, "invalid_request")
    assert user.get(bid) == kept and user.get(other)["tiles"] == []
    views.gone.clear()                                        # control: the same requests succeed with the view
    ok(user.save(other, 1, [old]))
    ok(user.call("POST", "/boards", {"title": "New", "tiles": [old]}), 201)


def test_a_new_view_is_checked_while_the_boards_of_the_user_are_locked(user, world, pb_db, monkeypatch):
    """DSH-7: the check is in the transaction of the revision, so a delete of the view cannot come between them."""
    free = []

    def titles_of(api, ctx, view_ids):
        with connect.connect_app(pb_db) as conn:
            free.append(conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))",
                                     (f"boards:{world.tenant}:{user.uid}",)).fetchone()[0])
        return dict.fromkeys(view_ids, "View")

    monkeypatch.setattr("phase_b.api.routes_boards.titles_of", titles_of)
    bid = user.create(tiles=[tile("v_a")])["board_id"]
    ok(user.save(bid, 1, [tile("v_b")]))
    assert free == [False, False]
    user.boards()
    assert free == [False, False, True]                       # control: a list holds no lock


@pytest.mark.parametrize("name", ["open", "save", "pin", "delete"])
def test_a_nul_character_in_an_id_is_an_unknown_board(user, name):
    """Spec 2.2: 404, not 500. In a body: 422 (BAD_BOARDS)."""
    method, path, body, status = ROUTES[name]
    refused(user.call(method, path.replace("{id}", "a%00b"), body), 404, "not_found")
    bid = user.create()["board_id"]
    ok(user.call(method, fill(path, bid), body), status)


# ================================================================ delete
@pytest.fixture
def dropped(monkeypatch):
    """A fake of the hook drop_views: (user id, ids) of each call."""
    calls = []
    monkeypatch.setattr("phase_b.api.routes_boards.drop_views",
                        lambda conn, ctx, view_ids: calls.append((ctx.user.user_id, list(view_ids))))
    return calls


def test_a_deleted_board_is_gone(user):
    """Q-4: 204 with an empty body; then 404, as for an unknown board; the other boards stay."""
    bid, stays = user.create("Gone")["board_id"], user.create("Stays")["board_id"]
    ok(user.delete(bid), 204)
    refused(user.call("GET", f"/boards/{bid}"), 404, "not_found")
    refused(user.delete(bid), 404, "not_found")
    refused(user.delete(UNKNOWN), 404, "not_found")
    assert [b["board_id"] for b in user.boards()] == [stays]


def test_delete_resets_only_the_pin_and_start_page_of_that_board(user, world, admin_conn):
    """Q-4: the pin and the start page are reset when they point to the deleted board, not otherwise."""
    def stored():
        return admin_conn.execute("SELECT pinned_board_id, start_board_id FROM phase_b.user_preferences "
                                  "WHERE tenant_id = %s AND user_id = %s", (world.tenant, user.uid)).fetchone()

    a, b, c = (user.create(t)["board_id"] for t in "ABC")
    ok(user.pin(a))
    ok(user.start(b))
    ok(user.delete(c), 204)
    assert stored() == (a, b) and user.flags() == {"A": (True, False), "B": (False, True)}
    ok(user.delete(a), 204)
    assert stored() == (None, b) and user.flags() == {"B": (False, True)}
    ok(user.delete(b), 204)
    assert stored() == (None, None)


def test_delete_drops_the_views_that_no_other_board_of_the_user_uses(user, user2, dropped):
    """Q-4: each view once; not a view of another board of this user, never a "std:" view; a board of another user does
    not count."""
    own = f"own_{user.uid}"
    bid = user.create("Gone", [tile("v_a"), tile("v_b"), tile("v_b"), tile("std:kpi"), tile(own)])["board_id"]
    user.create("Stays", [tile("v_a")])
    user2.create("Theirs", [tile("v_b")])
    ok(user.delete(bid), 204)
    assert [(uid, sorted(ids)) for uid, ids in dropped] == [(user.uid, sorted([own, "v_b"]))]


def test_when_the_views_cannot_be_dropped_nothing_is_deleted(user, monkeypatch):
    """Q-4: drop_views runs in the transaction of the delete."""
    def fail(conn, ctx, view_ids):
        raise RuntimeError("no")

    bid = user.create("Kept", [tile(tile_id="a")])["board_id"]
    ok(user.pin(bid))
    ok(user.start(bid))
    before = user.get(bid)
    with monkeypatch.context() as broken:
        broken.setattr("phase_b.api.routes_boards.drop_views", fail)
        refused(user.delete(bid), 500, "internal_error")
    assert user.get(bid) == before and user.flags() == {"Kept": (True, True)}
    ok(user.delete(bid), 204)                                 # control


# ================================================================ pin and start page
def test_one_board_is_pinned_per_user(user, user2):
    """DSH-1: pin B unpins A; un-pinning a board that is not pinned changes nothing; other users keep their pin."""
    a, b = user.create("A")["board_id"], user.create("B")["board_id"]
    theirs = user2.create("T")["board_id"]
    assert ok(user2.pin(theirs)) == {"pinned": True}
    assert ok(user.pin(a)) == {"pinned": True}
    assert user.flags() == {"A": (True, False), "B": (False, False)} and user.get(a)["pinned"] is True
    assert ok(user.pin(b)) == {"pinned": True}
    assert user.flags() == {"A": (False, False), "B": (True, False)} and user.get(a)["pinned"] is False
    assert ok(user.pin(a, False)) == {"pinned": False}
    assert user.flags() == {"A": (False, False), "B": (True, False)}
    assert ok(user.pin(b, False)) == {"pinned": False}
    assert user.flags() == {"A": (False, False), "B": (False, False)}
    assert user2.flags() == {"T": (True, False)}


def test_the_start_page_is_set_replaced_and_reset(user):
    """DSH-1, DSH-6: one start page; null resets it; it is independent of the pin."""
    a, b = user.create("A")["board_id"], user.create("B")["board_id"]
    ok(user.pin(a))
    assert ok(user.start(b)) == {"board_id": b}
    assert user.flags() == {"A": (True, False), "B": (False, True)} and user.get(b)["start_page"] is True
    assert ok(user.start(a)) == {"board_id": a}
    assert user.flags() == {"A": (True, True), "B": (False, False)}
    ok(user.pin(a, False))
    assert user.flags() == {"A": (False, True), "B": (False, False)}
    ok(user.pin(b))
    assert ok(user.start(None)) == {"board_id": None}
    assert user.flags() == {"A": (False, False), "B": (True, False)}


# ================================================================ rights
@pytest.mark.parametrize("name", ["open", "save", "pin", "unpin", "start", "delete"])
def test_another_user_gets_the_same_404_as_for_an_unknown_board(user, user2, name):
    """DSH-7, UI-12: every route with a board id; nothing of the owner changes."""
    method, path, body, status = ROUTES["pin" if name == "unpin" else name]
    if name == "unpin":
        body = {"pinned": False}
    bid = user.create("Owned", [tile(tile_id="a")])["board_id"]
    ok(user.pin(bid))
    ok(user.start(bid))
    before = user.get(bid)
    theirs = user2.call(method, fill(path, bid), fill(body, bid))
    unknown = user2.call(method, fill(path, UNKNOWN), fill(body, UNKNOWN))
    refused(theirs, 404, "not_found")
    refused(unknown, 404, "not_found")
    assert theirs.content == unknown.content
    assert user.get(bid) == before and (before["pinned"], before["start_page"]) == (True, True)
    assert user.flags() == {"Owned": (True, True)}
    assert user2.boards() == []
    ok(user.call(method, fill(path, bid), fill(body, bid)), status)


def test_a_user_of_another_tenant_with_the_same_user_id_sees_nothing(client, world, other_world, keys):
    """DSH-7, UI-12: tenant and user both come from the token."""
    mine = User(client, world, keys)
    twin = User(client, other_world, keys, uid=mine.uid)
    bid = mine.create("Mine")["board_id"]
    ok(mine.pin(bid))
    before = mine.get(bid)
    assert twin.boards() == []
    for resp in (twin.call("GET", f"/boards/{bid}"), twin.save(bid, 1, []), twin.pin(bid, False), twin.start(bid),
                 twin.delete(bid)):
        refused(resp, 404, "not_found")
    ok(twin.pin(twin.create("Twin")["board_id"]))
    assert mine.get(bid) == before and mine.flags() == {"Mine": (True, False)}
    assert twin.flags() == {"Twin": (True, False)}
    ok(mine.pin(bid, False))                                  # control: the same requests succeed for the owner
    ok(mine.start(bid))
    ok(mine.save(bid, 1, []))


def test_rows_hold_the_tenant_user_and_schema_version_of_the_save(user, world, admin_conn):
    """UI-12, UI-14: the stored row has the tenant and user of the token, and a schema_version."""
    bid = user.create(tiles=[tile()])["board_id"]
    rows = admin_conn.execute("SELECT tenant_id, user_id, row_to_json(b)::text FROM phase_b.boards b "
                              "WHERE board_id::text = %s", (bid,)).fetchall()
    assert [r[:2] for r in rows] == [(world.tenant, user.uid)]
    assert "schema_version" in rows[0][2]


@pytest.mark.parametrize("name", list(ROUTES))
def test_each_route_needs_a_token_and_a_grant(client, world, keys, user, name):
    """UI-8, UI-12 (spec 2.2): 401 without or with a bad token, 403 with zero grants."""
    method, path, body, status = ROUTES[name]
    bid = user.create()["board_id"]
    path, body = fill(path, bid), fill(body, bid)
    for headers in ({}, {"Authorization": "Bearer not-a-token"}):
        refused(client.request(method, path, headers=headers, **({} if body is None else {"json": body})),
                401, "unauthorized")
    none = User(client, world, keys, uid=user.uid, role=ROLE_UNKNOWN)
    refused(none.call(method, path, body), 403, "no_access")
    ok(user.call(method, path, body), status)


def test_the_body_is_read_only_after_the_token(client, user):
    """UI-8: an anonymous caller with a bad body learns nothing."""
    refused(client.post("/boards", content=b"{not json"), 401, "unauthorized")
    refused(user.call("POST", "/boards", raw=b"{not json"), 422, "invalid_request")
    ok(user.call("POST", "/boards", {"title": "Valid"}), 201)


# ================================================================ bad bodies
BAD_BOARDS = {          # name: change of the valid body {title, tiles}
    "no_title": {"title": None},
    "empty_title": {"title": ""},
    "blank_title": {"title": "   "},
    "title_51": {"title": "x" * 51},
    "tenant_key": {"tenant_id": "t_other"},
    "user_key": {"user_id": "u_other"},
    "filters_key": {"filters": {}},                                    # DSH-5: filters are not kept on the server
    "tile_extra_key": {"tiles": [tile(plan={})]},
    "tile_no_view": {"tiles": [{"wide": True}]},
    "unknown_view": {"tiles": [tile("v_missing")]},
    "view_of_another_user": {"tiles": [tile("own_somebody_else")]},
    "repeated_tile_id": {"tiles": [tile("v_a", tile_id="same"), tile("v_b", tile_id="same")]},
    "nul_title": {"title": "a\x00b"},
    "nul_tile_id": {"tiles": [tile(tile_id="a\x00b")]},
    "bad_chart_kind": {"tiles": [tile(chart_kind="pie")]},
}


@pytest.mark.parametrize("name", list(BAD_BOARDS))
def test_a_bad_board_is_refused_on_create_and_save(user, name):
    """DSH-7, UI-8, UI-9, UI-15: 422 invalid_request; nothing is made or changed."""
    valid = {"title": "Good", "tiles": [tile(tile_id="a")]}
    bad = {k: v for k, v in (valid | BAD_BOARDS[name]).items() if v is not None}
    refused(user.call("POST", "/boards", bad), 422, "invalid_request")
    assert user.boards() == []
    board = ok(user.call("POST", "/boards", valid), 201)
    path = f"/boards/{board['board_id']}"
    refused(user.call("PUT", path, bad | {"revision": 1}), 422, "invalid_request")
    assert user.get(board["board_id"]) == board
    assert ok(user.call("PUT", path, valid | {"revision": 1}))["revision"] == 2


@pytest.mark.parametrize("name, extra", [("save", {"revision": None}), ("pin", {"pinned": None}),
                                         ("pin", {"user_id": "u_other"}), ("pin", {"tenant_id": "t_other"}),
                                         ("start", {"board_id": "drop"}), ("start", {"user_id": "u_other"}),
                                         ("start", {"tenant_id": "t_other"}), ("save", "raw"), ("pin", "raw"),
                                         ("start", "raw")])
def test_bad_save_pin_and_start_bodies_are_refused(user, name, extra):
    """UI-8: unknown, missing or broken bodies. "drop" and a null of save or pin remove the required key."""
    method, path, body, status = ROUTES[name]
    bid = user.create()["board_id"]
    path, body = fill(path, bid), fill(body, bid)
    before = user.get(bid)
    if extra == "raw":
        refused(user.call(method, path, raw=b"{not json"), 422, "invalid_request")
    else:
        bad = {k: v for k, v in (body | extra).items() if v is not None and v != "drop"}
        refused(user.call(method, path, bad), 422, "invalid_request")
    assert user.get(bid) == before
    ok(user.call(method, path, body), status)


# ================================================================ limits
def test_a_title_of_50_characters_is_accepted(user):
    """UI-15, DSH-1: 1 and 50 characters are valid titles."""
    assert user.create("x" * 50)["title"] == "x" * 50
    assert user.create("y")["title"] == "y"


def test_a_board_holds_12_tiles_and_not_13(user):
    """UI-15: max_blocks_per_board on create and on save."""
    twelve, thirteen = [tile() for _ in range(12)], [tile() for _ in range(13)]
    refused(user.call("POST", "/boards", {"title": "Big", "tiles": thirteen}), 422, "limit_reached")
    assert user.boards() == []
    board = user.create("Big", twelve)
    assert len(board["tiles"]) == 12
    refused(user.save(board["board_id"], 1, thirteen), 422, "limit_reached")
    assert user.get(board["board_id"]) == board
    assert len(ok(user.save(board["board_id"], 1, twelve))["tiles"]) == 12


def test_the_51st_board_is_refused(user, user2):
    """UI-15: max_boards is per user."""
    for i in range(50):
        user.create(f"Board {i}")
    refused(user.call("POST", "/boards", {"title": "One too many"}), 422, "limit_reached")
    assert len(user.boards()) == 50
    user2.create("One too many")
    ok(user.delete(user.boards()[0]["board_id"]), 204)          # a delete frees a place
    user.create("One more")
    assert len(user.boards()) == 50


# ================================================================ the database itself: row security, two saves at once
def _need_table(conn, table: str) -> None:
    if conn.execute("SELECT to_regclass(%s)", (f"phase_b.{table}",)).fetchone()[0] is None:
        pytest.fail(f"table phase_b.{table} is absent")


ROWS = {"boards": ("board_id, title, tiles, revision", "'b_1', 'Board one', '[]'::jsonb, 1", "title = 'taken'"),
        "user_preferences": ("pinned_board_id", "'b_1'", "pinned_board_id = 'taken'")}


@pytest.mark.parametrize("table", sorted(ROWS))
def test_the_database_refuses_the_row_of_another_user(pb_db, admin_conn, table):
    """UI-12: row security checks the tenant AND the user, also for a query that names neither."""
    _need_table(admin_conn, table)
    columns, values, change = ROWS[table]
    ten, one, two = f"t_{uuid.uuid4().hex[:8]}", "user_one", "user_two"
    insert = f"INSERT INTO phase_b.{table} (tenant_id, user_id, {columns}) VALUES (%s, %s, {values})"
    count = f"SELECT count(*) FROM phase_b.{table}"
    with connect.connect_app(pb_db) as conn:
        with user_scope(conn, ten, one):
            conn.execute(insert, (ten, one))
        for tenant, uid in ((ten, two), (f"{ten}_x", one)):         # another user; the same user id of another tenant
            with user_scope(conn, tenant, uid):
                assert conn.execute(count).fetchone()[0] == 0
                assert conn.execute(f"UPDATE phase_b.{table} SET {change}").rowcount == 0
                assert conn.execute(f"DELETE FROM phase_b.{table}").rowcount == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with user_scope(conn, tenant, uid):
                    conn.execute(insert, (ten, one))
        with connect.tenant_scope(conn, ten):                       # the tenant alone is not enough
            assert conn.execute(count).fetchone()[0] == 0
        with user_scope(conn, ten, one):                            # control: the owner sees, changes and deletes it
            assert conn.execute(count).fetchone()[0] == 1
            assert conn.execute(f"UPDATE phase_b.{table} SET {change}").rowcount == 1
            assert conn.execute(f"DELETE FROM phase_b.{table}").rowcount == 1


@pytest.mark.parametrize("table", sorted(ROWS))
def test_row_security_is_forced(pb_db, admin_conn, table):
    """UI-12: enabled and forced, and a user cannot give a row to another user."""
    _need_table(admin_conn, table)
    assert admin_conn.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass",
                              (f"phase_b.{table}",)).fetchone() == (True, True)
    columns, values, _ = ROWS[table]
    ten = f"t_{uuid.uuid4().hex[:8]}"
    with connect.connect_app(pb_db) as conn:
        with user_scope(conn, ten, "user_one"):
            conn.execute(f"INSERT INTO phase_b.{table} (tenant_id, user_id, {columns}) VALUES (%s, %s, {values})",
                         (ten, "user_one"))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with user_scope(conn, ten, "user_one"):
                conn.execute(f"UPDATE phase_b.{table} SET user_id = 'user_two'")


def _at_once(calls):
    """Run the calls at the same time; the replies in the order of the calls."""
    gate = threading.Barrier(len(calls))

    def one(call):
        gate.wait(timeout=20)
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return [f.result(timeout=60) for f in [pool.submit(one, c) for c in calls]]


def test_two_saves_with_one_revision_have_one_winner(user):
    """DSH-2: exactly one save wins, the others get 409, and the board holds the winner's title. Several rounds, because
    one round can run in sequence by chance."""
    bid = user.create("Start")["board_id"]
    for revision in range(1, 6):
        titles = [f"Round {revision} save {n}" for n in range(4)]
        replies = _at_once([lambda t=t: user.save(bid, revision, [], title=t) for t in titles])
        assert sorted(r.status_code for r in replies) == [200, 409, 409, 409]
        assert all(r.json() == {"detail": "conflict"} for r in replies if r.status_code == 409)
        won = titles[[r.status_code for r in replies].index(200)]
        now = user.get(bid)
        assert (now["title"], now["revision"]) == (won, revision + 1)


def test_creates_at_the_same_time_do_not_pass_the_limit(user):
    """UI-15: with one place left of 50, one of four creates wins."""
    for n in range(49):
        user.create(f"Board {n}")
    replies = _at_once([lambda n=n: user.call("POST", "/boards", {"title": f"Last {n}"}) for n in range(4)])
    assert sorted(r.status_code for r in replies) == [201, 422, 422, 422]
    assert all(r.json() == {"detail": "limit_reached"} for r in replies if r.status_code == 422)
    assert len(user.boards()) == 50


def test_delete_a_client_removes_boards_and_preferences(pb_db, admin_conn):
    """UI-13: the rows of the deleted client go, those of another client stay."""
    from phase_b.admin.delete_tenant import delete_tenant

    for table in ROWS:
        _need_table(admin_conn, table)
    gone, kept = f"t_{uuid.uuid4().hex[:8]}", f"t_{uuid.uuid4().hex[:8]}"
    with connect.connect_app(pb_db) as conn:
        for tenant in (gone, kept):
            for table, (columns, values, _) in ROWS.items():
                with user_scope(conn, tenant, "user_one"):
                    conn.execute(f"INSERT INTO phase_b.{table} (tenant_id, user_id, {columns}) "
                                 f"VALUES (%s, %s, {values})", (tenant, "user_one"))
    delete_tenant(admin_conn, gone, langfuse_delete=lambda t: None)
    for table in ROWS:
        left = {t: admin_conn.execute(f"SELECT count(*) FROM phase_b.{table} WHERE tenant_id = %s", (t,)).fetchone()[0]
                for t in (gone, kept)}
        assert left == {gone: 0, kept: 1}, table
