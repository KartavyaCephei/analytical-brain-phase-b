"""Step 13 "Progress" (spec block EF 5.3): POST /ask/stream and /clarify/stream, over HTTP only (how lines leave
StreamProgress is not part of the spec). The requests are sent to the ASGI app directly, because Starlette's
TestClient holds the whole reply back and cannot show a browser that leaves. Every wait has a time limit."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from phase_b.api import routes_progress
from phase_b.api.app import create_app
from phase_b.contracts import ui as lines_contract
from phase_b.contracts.plan import ClarifyOption
from phase_b.contracts.run import VisualData, VisualSpec
from phase_b.engine.base import EngineResult
from phase_b.flow import turn, viewer
from tests import ui_common as ui
from tests.test_items_personal_db import (BIG_SIZE, ScriptLLM, _crowd_card, _crowd_number, _data, _ir,  # noqa: F401
                                          _markers, keys as people_keys, place, ONE)
from tests.test_ui_evidence import (AREA, FILTER_MARK, GRADE, HIDDEN_WORDS, JANUARY, LIMITED, MEASURE, PARAM_MARK, ROW_MARK, Check,
                                    Engine, MemoryStore, MemoryAccess, labels, limited, script)

VALUE, RAW = 737373.0, "ZZRAWROW"
TEXT = "The total is shown."
MODELS = {"accepted": lines_contract.AcceptedLine, "interpreted": lines_contract.InterpretedLine,
          "records": lines_contract.RecordsLine, "chart": lines_contract.ChartLine,
          "checking": lines_contract.CheckingLine, "checked": lines_contract.CheckedLine,
          "done": lines_contract.DoneLine, "error": lines_contract.ErrorLine}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    ui.auth_env(monkeypatch)


@pytest.fixture(scope="module")
def keys():
    return ui.make_keys()


@pytest.fixture(scope="module")
def world(pb_db, fixture_alpha):
    return ui.make_world(fixture_alpha, pb_db, labels)


class RowsEngine:
    """Two rows: the first is shown by the visuals below, the second is a raw row that no line may hold. `gate`: the
    query waits for it, at most 10 s."""
    dialect = "postgres"

    def __init__(self, gate: threading.Event | None = None, together: int = 1):
        self.gate, self.together, self.calls = gate, together, 0

    async def run(self, ir, user, gctx, today=None):
        self.calls += 1
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and (self.calls < self.together or (self.gate and not self.gate.is_set())):
            await asyncio.sleep(0.01)
        value = VALUE if ir.measures[0] == "events_a.measure_a" else 848484.0
        columns = [*ir.dimensions, *ir.measures]
        first = tuple(["north"] * len(ir.dimensions) + [value] * len(ir.measures))
        raw = tuple([RAW] * len(ir.dimensions) + [VALUE + 1] * len(ir.measures))
        return EngineResult([first, raw], columns, "ok", None, "SELECT fake WHERE x = %s", [PARAM_MARK, ROW_MARK])


class Visuals:
    """A chart of the first row only; with `dates`, a time series."""

    def __init__(self, dates: bool = False):
        self.dates = dates

    def build(self, ctx, card, shaped):
        charts = []
        for key, s in shaped.items():
            if self.dates:
                rows = [[f"2025-0{m}-01", m * 1.5] for m in range(1, 7)]
                data = VisualData(columns=["date_a", "measure_a"], rows=rows,
                                  text=[[d, f"value {m}"] for m, (d, _) in enumerate(rows, 1)])
                charts.append(VisualSpec(kind="line", run_ids=[key], title="t", subtitle="s",
                                         measure="events_a.measure_a", dimension="events_a.date_a", priority=1,
                                         data=data))
            else:
                value = next(iter(reversed(list(s.rows[0].values()))))
                charts.append(VisualSpec(kind="bar_h", run_ids=[key], title="t", subtitle="s", measure="m",
                                         priority=1, data=VisualData(columns=["v"], rows=[[value]])))
        return card.model_copy(update={"charts": charts})


def build(world, pb_db, keys, plan=None, *, engine=None, **change):
    deps = ui.make_deps(world, pb_db, keys.pub, plan or script(ui.sq(1, plans=[world.ir()])),
                        engine=engine or RowsEngine(), conversations=MemoryStore(), access=MemoryAccess())
    deps.card_visuals = Visuals()
    return replace(deps, **change) if change else deps


def app_of(pb_db, keys, deps):
    return create_app(dbname=pb_db, public_key=keys.pub, turn_deps=deps, span_exporter=lambda s: None)


# ---------------------------------------------------------------- the ASGI harness
async def call(app, path: str, body, token: str | None, *, leave=None, chunks: list | None = None):
    """One POST. Returns (status, headers, body). `leave`: a function; after the first line the browser leaves (the
    app gets http.disconnect and each further send fails) and `leave()` is called. `chunks` gets each piece."""
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
             "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
             "root_path": "", "headers": headers, "client": ("test", 1), "server": ("test", 80)}
    out = {"status": None, "headers": {}, "body": b""}
    chunks = [] if chunks is None else chunks
    sent_body, gone, done = False, asyncio.Event(), asyncio.Event()

    async def receive():
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": raw, "more_body": False}
        waits = [asyncio.ensure_future(gone.wait()), asyncio.ensure_future(done.wait())]
        _, pending = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        for p in pending:
            p.cancel()
        return {"type": "http.disconnect"}

    async def send(message):
        if gone.is_set():
            raise OSError("the browser left")
        if message["type"] == "http.response.start":
            out["status"] = message["status"]
            out["headers"] = {k.decode(): v.decode() for k, v in message["headers"]}
            return
        piece = message.get("body", b"")
        if piece:
            out["body"] += piece
            chunks.append(piece)
            if leave is not None and b"\n" in out["body"]:
                gone.set()
                leave()
        if not message.get("more_body"):
            done.set()

    try:
        await asyncio.wait_for(app(scope, receive, send), 40)
    except Exception as e:      # noqa: BLE001 - a send that fails after the browser left is expected
        if not gone.is_set():
            raise AssertionError(f"the app raised {type(e).__name__}") from e
    return out["status"], out["headers"], out["body"]


def parsed(body: bytes) -> list[dict]:
    out = [json.loads(line) for line in body.decode("utf-8").split("\n") if line.strip()]
    for line in out:
        MODELS[line["type"]].model_validate(line)
    return out


def stream(pb_db, keys, deps, token, body=None, path="/ask/stream") -> list[dict]:
    status, headers, raw = asyncio.run(call(app_of(pb_db, keys, deps), path, body or {"question": ui.QUESTION}, token))
    assert status == 200, (status, raw)
    assert headers["content-type"].startswith("application/x-ndjson")
    assert raw.endswith(b"\n")
    return parsed(raw)


def types(lines) -> list[str]:
    return [line["type"] for line in lines]


def of(lines, type_) -> dict:
    found, = [line for line in lines if line["type"] == type_]
    return found


def plain(response: dict) -> dict:
    """A response without the ids and times of one run."""
    text = json.dumps(response).replace(response["turn_id"], "T").replace(response["trace_id"], "R")
    doc = json.loads(text)
    doc["metrics"].pop("latency_ms")
    doc["metrics"].pop("per_step_ms")
    for card in doc["answers"]:
        card.pop("clarify_state_id", None)
        card.pop("clarify_expires_at", None)
    return doc


def clarify_plan(world):
    patch = world.ir().model_dump(mode="json")
    return script(ui.sq(1, route="clarify", clarify_question="Which one?",
                        clarify_options=[ClarifyOption(label="first one", ir_patch=patch),
                                         ClarifyOption(label="second one", ir_patch=patch)]))


# ================================================================ the helpers (passes today)
def test_helpers_of_this_file_work(world, pb_db, keys):
    """Helpers: the ASGI harness, the fake engine and the fake visuals against the /ask of today."""
    deps = build(world, pb_db, keys)
    status, _, raw = asyncio.run(call(app_of(pb_db, keys, deps), "/ask", {"question": ui.QUESTION},
                                      ui.token(world, keys)))
    doc = json.loads(raw)
    assert status == 200 and doc["answers"][0]["status"] == "ok", raw
    assert doc["answers"][0]["charts"][0]["data"]["rows"] == [[VALUE]]
    assert RAW not in raw.decode() and deps.conversations.saved.is_set()


# ================================================================ the lines
def test_the_lines_come_in_order(world, pb_db, keys):
    """PRG-1, PRG-8: a bar chart is no time series, so there is no "records" line."""
    lines = stream(pb_db, keys, build(world, pb_db, keys), ui.token(world, keys),
                   {"question": ui.QUESTION, "session_id": "chat_1"})
    assert types(lines) == ["accepted", "interpreted", "chart", "checking", "checked", "done"]
    accepted, response = of(lines, "accepted"), of(lines, "done")["response"]
    assert (accepted["turn_id"], accepted["conversation_id"]) == (response["turn_id"], "chat_1")
    assert accepted["asked_at_text"].replace("\u202f", " ") == "Mar 15, 2025, 12:00\u202fPM".replace("\u202f", " ")
    assert {line["card"] for line in lines[1:-1]} == {"sq_1"}
    assert of(lines, "checked")["passed"] is True and of(lines, "checked")["text"].strip()
    assert of(lines, "chart")["visual"]["data"]["rows"] == [[VALUE]]


def test_without_a_session_the_conversation_is_the_turn(world, pb_db, keys):
    """PRG-1."""
    accepted = stream(pb_db, keys, build(world, pb_db, keys), ui.token(world, keys))[0]
    assert accepted["type"] == "accepted" and accepted["conversation_id"] == accepted["turn_id"]


def test_the_chips_are_display_names(world, pb_db, keys):
    """PRG-4, line "interpreted": metric, split, filters and dates, never a member id."""
    from phase_b.contracts.ir import Filter
    from phase_b.index.s2 import StubLiveLookup

    ir = world.ir(dimensions=["events_a.region_code"], time=JANUARY,
                  filters=[Filter(member="events_a.region_code", op="eq", values=["code_1"])])
    deps = build(world, pb_db, keys, script(ui.sq(1, plans=[ir])))
    deps.live_for = lambda ctx, gctx: StubLiveLookup({"events_a.region_code": ["code_1"]})
    chips = of(stream(pb_db, keys, deps, ui.token(world, keys)), "interpreted")["chips"]
    assert MEASURE in chips and AREA in chips
    assert any("code_1" in c for c in chips) and any("2025" in c for c in chips)
    assert not any("events_a" in c for c in chips)


def test_a_time_series_gives_the_last_four_records(world, pb_db, keys):
    """PRG-4, line "records": the last four dates, with the ready texts of the visual."""
    lines = stream(pb_db, keys, build(world, pb_db, keys, card_visuals=Visuals(dates=True)), ui.token(world, keys))
    assert types(lines) == ["accepted", "interpreted", "records", "chart", "checking", "checked", "done"]
    assert of(lines, "records")["rows"] == [
        {"label": "2025-03-01", "value_text": "value 3"}, {"label": "2025-04-01", "value_text": "value 4"},
        {"label": "2025-05-01", "value_text": "value 5"}, {"label": "2025-06-01", "value_text": "value 6"}]


def test_no_value_before_the_shape_step_and_never_a_raw_row(world, pb_db, keys):
    """PRG-4: values only in "records", "chart" and "done"; the second (raw) row is in no line."""
    lines = stream(pb_db, keys, build(world, pb_db, keys), ui.token(world, keys))
    assert "737373" in json.dumps(of(lines, "chart"))
    early = lines[:types(lines).index("chart")]
    assert "737373" not in json.dumps(early)
    text = json.dumps(lines)
    for marker in (RAW, "737374", PARAM_MARK, ROW_MARK):
        assert marker not in text, marker


def test_the_text_is_only_in_done(world, pb_db, keys):
    """PRG-5."""
    lines = stream(pb_db, keys, build(world, pb_db, keys), ui.token(world, keys))
    assert of(lines, "done")["response"]["answers"][0]["narrative"] == TEXT
    assert TEXT not in json.dumps(lines[:-1])


def test_a_failed_check_sends_no_text(world, pb_db, keys):
    """PRG-5."""
    lines = stream(pb_db, keys, build(world, pb_db, keys, number_check=Check(False)), ui.token(world, keys))
    assert of(lines, "checked")["passed"] is False
    card = of(lines, "done")["response"]["answers"][0]
    assert card["narrative"] is None and card["narrative_notice"] == turn.NOTICE_NUMBER_CHECK
    assert TEXT not in json.dumps(lines)


@pytest.mark.parametrize("kind", ["data", "clarify"])
def test_done_has_the_reply_of_ask(world, pb_db, keys, kind):
    """PRG-6, PRG-8: the same fake turn; a clarify card has no phase but "accepted" and "done"."""
    plan = None if kind == "data" else clarify_plan(world)
    deps, token = build(world, pb_db, keys, plan), ui.token(world, keys)
    lines = stream(pb_db, keys, deps, token)
    status, _, raw = asyncio.run(call(app_of(pb_db, keys, deps), "/ask", {"question": ui.QUESTION}, token))
    assert status == 200
    assert plain(of(lines, "done")["response"]) == plain(json.loads(raw))
    assert types(lines)[-1] == "done"
    if kind == "clarify":
        assert types(lines) == ["accepted", "done"]


def test_done_goes_through_for_viewer(world, pb_db, keys, monkeypatch):
    """PRG-6, UI-11."""
    seen = []
    monkeypatch.setattr(viewer, "for_viewer", lambda response, user: seen.append(user.user_id) or response)
    lines = stream(pb_db, keys, build(world, pb_db, keys), ui.token(world, keys))
    assert types(lines)[-1] == "done" and seen == ["user_1"]


def test_clarify_stream_runs_the_chosen_option(world, pb_db, keys):
    """PRG-1, PRG-6."""
    deps, token = build(world, pb_db, keys, clarify_plan(world)), ui.token(world, keys)
    state = of(stream(pb_db, keys, deps, token), "done")["response"]["answers"][0]["clarify_state_id"]
    lines = stream(pb_db, keys, deps, token, {"clarify_state_id": state, "option_index": 0}, "/clarify/stream")
    assert types(lines) == ["accepted", "interpreted", "chart", "checking", "checked", "done"]
    assert of(lines, "done")["response"]["answers"][0]["status"] == "ok"


# ================================================================ errors
@pytest.mark.parametrize("path", ["/ask/stream", "/clarify/stream"])
def test_auth_and_body_errors_come_before_the_stream(world, pb_db, keys, path):
    """PRG-2: 401 before any line, also with a bad body; 422 after auth."""
    app = app_of(pb_db, keys, build(world, pb_db, keys))
    for token, body, want in ((None, b"{}", (401, "unauthorized")), ("not.a.token", b"nonsense", (401, "unauthorized")),
                              (ui.token(world, keys), b'{"unknown": 1}', (422, "invalid_request"))):
        status, headers, raw = asyncio.run(call(app, path, body, token))
        assert (status, json.loads(raw)) == (want[0], {"detail": want[1]})
        assert headers["content-type"].startswith("application/json")


def test_zero_grants_are_refused_before_any_line(world, pb_db, keys):
    """PRG-2: 403 no_access on both stream routes."""
    app, token = app_of(pb_db, keys, build(world, pb_db, keys)), ui.token(world, keys, "role_nobody")
    for path, body in (("/ask/stream", {"question": ui.QUESTION}),
                       ("/clarify/stream", {"clarify_state_id": "s", "option_index": 0})):
        status, _, raw = asyncio.run(call(app, path, body, token))
        assert (status, json.loads(raw)) == (403, {"detail": "no_access"})


def test_progress_keeps_nothing_without_a_listener_or_after_the_browser_left():
    """PRG-7: bounded memory."""
    from phase_b.flow.progress import MAX_LINES, StreamProgress

    event = {"type": "checking", "card": "sq_1"}
    idle = StreamProgress()
    idle.emit("t", event)
    assert idle.take() is None
    live = StreamProgress(listen=True)
    for _ in range(MAX_LINES + 20):
        live.emit("t", event)
    assert len(live._lines) == MAX_LINES
    live.close()
    live.emit("t", event)
    assert live.take() is None
    broken = StreamProgress(listen=True)
    broken.emit("t", {"type": "chart", "card": "sq_1", "visual": "not a visual"})       # never raises
    assert broken.take() is None


def test_an_error_after_the_start_is_the_last_line(world, pb_db, keys, caplog):
    """PRG-2, PRG-3: a code only; the message of the error is nowhere."""
    class Broken:
        async def build(self, **kw):
            raise RuntimeError("ZZSECRETMESSAGE")

    with caplog.at_level(logging.DEBUG, logger="phase_b"):
        lines = stream(pb_db, keys, build(world, pb_db, keys, answer=Broken()), ui.token(world, keys))
    assert types(lines)[0] == "accepted" and lines[-1] == {"type": "error", "code": "internal_error"}
    assert "done" not in types(lines)
    assert "ZZSECRETMESSAGE" not in json.dumps(lines) and "ZZSECRETMESSAGE" not in caplog.text


def test_a_used_clarify_state_is_refused(world, pb_db, keys):
    """PRG-2, PRG-6: the refusal of /clarify is the last line: it is not an auth or body error."""
    deps, token = build(world, pb_db, keys, clarify_plan(world)), ui.token(world, keys)
    state = of(stream(pb_db, keys, deps, token), "done")["response"]["answers"][0]["clarify_state_id"]
    body = {"clarify_state_id": state, "option_index": 0}
    stream(pb_db, keys, deps, token, body, "/clarify/stream")
    status, _, raw = asyncio.run(call(app_of(pb_db, keys, deps), "/clarify/stream", body, token))
    assert status == 200, (status, raw)
    assert types(parsed(raw)) == ["accepted", "error"]
    assert parsed(raw)[-1] == {"type": "error", "code": "invalid_clarify_state"}


# ================================================================ live, separate, and after the browser left
def test_lines_arrive_while_the_turn_runs(world, pb_db, keys):
    """PRG-1, PRG-8: the first line is there while the query still waits."""
    gate, chunks, token = threading.Event(), [], ui.token(world, keys)
    app = app_of(pb_db, keys, build(world, pb_db, keys, engine=RowsEngine(gate)))

    async def watch():
        task = asyncio.ensure_future(call(app, "/ask/stream", {"question": ui.QUESTION}, token, chunks=chunks))
        deadline = time.monotonic() + 8
        while b"\n" not in b"".join(chunks) and not task.done() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        early = b"".join(chunks)
        gate.set()
        return early, await task

    early, (status, _, raw) = asyncio.run(watch())
    assert status == 200, (status, raw)
    complete = types(parsed(early[:early.rfind(b"\n") + 1]))       # a piece may end inside a line
    assert complete[:1] == ["accepted"] and set(complete) <= {"accepted", "interpreted"}, early
    assert types(parsed(raw))[-1] == "done"


def test_the_turn_runs_to_its_end_when_the_browser_leaves(world, pb_db, keys):
    """PRG-7: the browser leaves after the first line, while the query waits; the turn is still stored."""
    gate, token = threading.Event(), ui.token(world, keys)
    deps = build(world, pb_db, keys, engine=RowsEngine(gate))
    store = deps.conversations
    stored_at_leave = []

    def leave():
        stored_at_leave.append(store.saved.is_set())
        threading.Timer(0.5, gate.set).start()

    async def run():
        status, _, raw = await call(app_of(pb_db, keys, deps), "/ask/stream", {"question": ui.QUESTION}, token,
                                    leave=leave)
        assert status == 200, (status, raw)
        return await asyncio.to_thread(store.saved.wait, 15), raw       # the loop stays alive until the turn is stored

    stored, raw = asyncio.run(run())
    assert stored_at_leave == [False], "the first line came only after the turn had ended"
    assert stored, "the turn was not stored"
    record, = store.records()
    card = record.response["answers"][0]
    assert (card["status"], card["narrative"]) == ("ok", TEXT)
    assert parsed(raw)[0]["turn_id"] == record.turn_id


def test_a_turn_waits_for_a_free_thread(world, pb_db, keys, monkeypatch):
    """PRG-1, PRG-7: with a pool of one, the second turn sends nothing until the first has ended."""
    pool = ThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr(routes_progress, "_TURNS", pool)
    gate, token = threading.Event(), ui.token(world, keys)
    engine = RowsEngine(gate)
    app = app_of(pb_db, keys, build(world, pb_db, keys, engine=engine))
    second: list = []

    async def both():
        a = asyncio.ensure_future(call(app, "/ask/stream", {"question": ui.QUESTION}, token))
        deadline = time.monotonic() + 8
        while not engine.calls and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        b = asyncio.ensure_future(call(app, "/ask/stream", {"question": ui.QUESTION}, token, chunks=second))
        await asyncio.sleep(1.0)
        waiting = (engine.calls, list(second))
        gate.set()
        return waiting, await asyncio.gather(a, b)

    try:
        waiting, replies = asyncio.run(both())
    finally:
        gate.set()
        pool.shutdown()
    assert waiting == (1, [])
    assert [types(parsed(raw))[-1] for _, _, raw in replies] == ["done", "done"]


def test_a_turn_that_cannot_start_is_500_before_the_stream(world, pb_db, keys, monkeypatch):
    """PRG-2."""
    pool = ThreadPoolExecutor(max_workers=1)
    pool.shutdown()
    monkeypatch.setattr(routes_progress, "_TURNS", pool)
    app = app_of(pb_db, keys, build(world, pb_db, keys))
    status, _, raw = asyncio.run(call(app, "/ask/stream", {"question": ui.QUESTION}, ui.token(world, keys)))
    assert (status, json.loads(raw)) == (500, {"detail": "internal_error"})


def test_the_lines_of_two_cards_do_not_mix(world, pb_db, keys):
    """PRG-1, PRG-4: two cards at the same time; each line holds the values of its own card."""
    plan = script(ui.sq(1, plans=[world.ir()]), ui.sq(2, plans=[world.ir(measures=["events_a.measure_b"])]))
    lines = stream(pb_db, keys, build(world, pb_db, keys, plan, engine=RowsEngine(together=2)), ui.token(world, keys))
    charts = {line["card"]: line["visual"]["data"]["rows"] for line in lines if line["type"] == "chart"}
    assert charts == {"sq_1": [[737373.0]], "sq_2": [[848484.0]]}
    for card in ("sq_1", "sq_2"):
        assert [l["type"] for l in lines if l.get("card") == card] == ["interpreted", "chart", "checking", "checked"]


def test_two_streams_at_the_same_time_do_not_mix(world, pb_db, keys):
    """PRG-1: one app, two requests; each stream holds only its own turn."""
    deps, token = build(world, pb_db, keys, engine=RowsEngine(together=2)), ui.token(world, keys)
    app = app_of(pb_db, keys, deps)

    async def both():
        return await asyncio.gather(*[call(app, "/ask/stream", {"question": ui.QUESTION, "session_id": s}, token)
                                      for s in ("chat_a", "chat_b")])

    for chat, (status, _, raw) in zip(("chat_a", "chat_b"), asyncio.run(both())):
        assert status == 200, (status, raw)
        lines = parsed(raw)
        assert types(lines) == ["accepted", "interpreted", "chart", "checking", "checked", "done"]
        assert lines[0]["conversation_id"] == chat
        assert lines[0]["turn_id"] == lines[-1]["response"]["turn_id"]


# ================================================================ what must never be in a line or a log
def test_no_line_and_no_log_holds_a_row_right_or_a_value(world, pb_db, keys, caplog):
    """PRG-3, PRG-4: nothing of an event is logged."""
    with caplog.at_level(logging.DEBUG, logger="phase_b"):
        lines = stream(pb_db, keys, build(world, pb_db, keys), ui.token(world, keys))
    assert "737373" in json.dumps(lines)
    for marker in ("737373", TEXT, RAW, PARAM_MARK, ROW_MARK):
        assert marker not in caplog.text, marker


def test_a_hidden_default_filter_is_in_no_line(pb_db, fixture_alpha, keys, monkeypatch):
    """PRG-4, EVI-11: not named in the chips. B6 and B7 refuse such a card today; they are switched off here."""
    from types import SimpleNamespace

    async def allowed(t, sq, clarify_base):
        return SimpleNamespace(status="ok")

    monkeypatch.setattr(turn, "_validate", allowed)
    monkeypatch.setattr(turn, "_refusal", lambda sq, vr: None)
    monkeypatch.setattr(turn, "_resolve_all", lambda conn, live, ctx, irs: [[] for _ in irs])
    world = ui.make_world(fixture_alpha, pb_db, limited(default_filter=True), role=LIMITED)
    deps = build(world, pb_db, keys)
    lines = stream(pb_db, keys, deps, ui.token(world, keys), {"question": "What is the total?"})
    how = deps.conversations.records()[0].response["answers"][0]["how_made"]
    assert HIDDEN_WORDS in how["filters_applied"], "the query of the turn holds the hidden filter"
    assert MEASURE in of(lines, "interpreted")["chips"]
    text = json.dumps(lines[:-1])
    for marker in (FILTER_MARK, GRADE, "tier"):
        assert marker not in text, marker


# ================================================================ personal data, real engine
def people_stream(place, people_keys, monkeypatch, pb_db, sq, variant, label):
    """/ask/stream with the real engine and the real steps on the invented people of tests/test_items_personal_db."""
    from phase_b.contracts.plan import PlanOutput
    from phase_b.db import connect
    from phase_b.flow.b0_auth import mint_test_token
    from phase_b.flow.b14_answer import AnswerBuilder
    from phase_b.flow.real_steps import real_steps
    from phase_b.flow.s4_session import SessionStoreImpl
    from phase_b.index import s2
    from phase_b.trace.spans import DbTraceSink
    from tests.fixtures.fake_embed import fake_embed
    from tests.test_items_personal_db import SpyDistinct

    pub = place.pub(variant, label)
    store = lambda: connect.connect_app(pb_db)                              # noqa: E731
    out = PlanOutput(sub_questions=[sq], overflow_clauses=[])
    llm = ScriptLLM({"llm_model": "m", "tool_calls": [], "output": out.model_dump(mode="json")})
    deps = turn.TurnDeps(public_key=people_keys.pub, store_connect=store, engine=place.eng, llm=llm,
                         embed_fn=fake_embed, live_for=lambda c, g: s2.StubLiveLookup(),
                         distinct_for=lambda c, g: SpyDistinct(), answer=AnswerBuilder(),
                         session=SessionStoreImpl(store), trace=DbTraceSink(store),
                         conversations=MemoryStore(), access=MemoryAccess(), **real_steps(
                             engine=place.eng, llm=llm, store_connect=store))
    token = mint_test_token(private_key=people_keys.priv, tenant_id=pub.tenant, user_id="user_1", roles=["role_all"],
                            audience=ui.AUD, issuer=ui.ISS)
    lines = stream(pb_db, people_keys, deps, token, {"question": f"What is the amount_total by {place.p.town}?"})
    done = of(lines, "done")["response"]
    assert done["answers"][0]["status"] == "ok", done["answers"][0]
    done.pop("metrics")                     # a time of 137 ms is not the hidden number
    return lines


@ONE
def test_a_small_group_number_is_in_no_line(place, people_keys, monkeypatch, pb_db):
    """PRG-4: "fewer than N" in the chart; the real number is in no line."""
    card, _ = _crowd_card(place, "split")
    lines = people_stream(place, people_keys, monkeypatch, pb_db, card, "client_size", "progress_small")
    assert f"fewer than {BIG_SIZE}" in json.dumps(of(lines, "chart"))
    assert _crowd_number({"lines": json.dumps(lines, ensure_ascii=False)}) == {}


@ONE
def test_a_masked_name_is_in_no_line(place, people_keys, monkeypatch, pb_db):
    """PRG-4: masked text only."""
    card = _data(_ir(place, dims=[place.m("name")]))
    lines = people_stream(place, people_keys, monkeypatch, pb_db, card, "default", "progress_mask")
    assert "•••" in json.dumps(of(lines, "chart"), ensure_ascii=False)
    text = json.dumps(lines, ensure_ascii=False)
    assert [m for m in _markers(place.p) if m in text] == []
