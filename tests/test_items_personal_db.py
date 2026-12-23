"""Personal data (item 18), spec 5: loader, publish, value index, the SQL result of a masked split, small groups and
the marker test of 5.4, through run_turn with the real shape, visual, narrate, answer, session and trace steps, a real
Cube process, the throw-away store and new tables of invented people inside the throw-away databases of F-alpha and
F-beta. Only the LLM is a script. Expected numbers come from hand-written SQL on those tables.

Conventions these tests assume (each is a question or a proposal in the step report):
- the rows that B10 receives, and the data of tables and charts, hold the masked text in the column of the dimension;
  the person key is in no cell (a row number may be in a column of its own);
- a replaced protected count is the text "fewer than N" in the column of the measure;
- a refusal of spec 5 is a card not_covered whose not_covered_detail names the code of the spec."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace

import psycopg
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from psycopg import sql

from phase_b.contracts.ir import Compare, Filter, IRv1, Rank, TimeRange
from phase_b.contracts.plan import CrossFactCombine, DistinctValuesRequest, PlannedSubQuestion, PlanOutput
from phase_b.db import connect
from phase_b.engine.cube.process import CubeProcess
from phase_b.flow import b1_load, disclosures, routes, turn
from phase_b.flow.b0_auth import mint_test_token
from phase_b.flow.b14_answer import AnswerBuilder
from phase_b.flow.real_steps import real_steps
from phase_b.flow.s4_session import SessionStoreImpl
from phase_b.gateway.gateway import Gateway
from phase_b.index import s2
from phase_b.llm.fake_adapter import RecordedLLM
from phase_b.s1.loader import load
from phase_b.s1.runner import ReadOnlyRunner
from phase_b.trace.spans import DbTraceSink
from tests.fixtures import gen_alpha, gen_beta
from tests.fixtures import helpers as h
from tests.fixtures import world4a as w4
from tests.fixtures.fake_embed import fake_embed
from tests.step3b_common import admin_dsn_of, engine_for, ref
from tests.step3b_common import ctx as step_ctx
from tests.step3b_common import user as step_user
from tests.test_items_personal_contracts import N

NOW = datetime(2025, 3, 15, 12, 0, tzinfo=timezone.utc)
AUD, ISS = "aud_placeholder", "iss_placeholder"
CROWD = 137                  # people of one town: a count that no other number of these tests can be
BIG_SIZE = 200               # min_group_size of the client variant
ALL = TimeRange(kind="all_time")
_CROWD_NUMBER = re.compile(rf"(?<![\w.]){CROWD}(?:\.0+)?(?![\w])")

# ---------------------------------------------------------------- invented people
# towns in order: N people, N-1 people, 1 person, visits without a person, the crowd
PLACES = {
    "alpha": SimpleNamespace(
        reader=gen_alpha.READER, schema="wh_people_a", ds="visits_p", id="visit_id", key="client_ref",
        name="full_name", phone="contact_code", town="town", day="visit_day", amount="fee", prefix="PKA",
        tel="tel-551", towns=["Eastmere", "Northolt", "Wexcombe", "Ulverby", "Crowdford"],
        people=["Zorvina Quellmar", "Zorvina Quellmar", "Tobrek Aldane", "Tiverne Oskell", "Ulmara Fenwick",
                "Brannoch Yelland", "Cressida Vauntley", "Dorrian Mosswick", "Elowen Pikeford", "Ferelith Ongar"]),
    "beta": SimpleNamespace(
        reader=gen_beta.READER, schema="wh_people_b", ds="bookings_q", id="booking_id", key="member_ref",
        name="holder_name", phone="holder_line", town="city", day="booked_day", amount="price", prefix="MKB",
        tel="tel-662", towns=["Harrowby", "Lintwell", "Ravensdyke", "Osterfen", "Crowdham"],
        people=["Yorvik Stellane", "Yorvik Stellane", "Morwen Dask", "Maelor Quint", "Nerys Holloway",
                "Oriel Thackett", "Peregrin Voss", "Quillan Marsh", "Rosalind Ebbing", "Sunniva Krail"]),
}


def _rows(p) -> list[tuple]:
    out: list[tuple] = []

    def add(person, name, town, amount, month=1):
        key = phone = None
        if person is not None:
            key, phone = f"{p.prefix}-{person}-QX", f"{p.tel}-{person}"
        out.append((len(out) + 1, key, name, phone, town, date(2025, month, 10), amount))

    for i, name in enumerate(p.people):
        town = p.towns[0] if i < N else p.towns[1] if i < 2 * N - 1 else p.towns[2]
        add(f"Z{i:02d}", name, town, 100 + 13 * i)
        if i in (0, N):
            add(f"Z{i:02d}", name, town, 7, month=2)        # a second visit of the same person
    add(None, None, p.towns[3], 11)
    add(None, None, p.towns[3], 12)
    for i in range(CROWD):
        add(f"C{i:03d}", f"Crowdmember Nr{i:03d}", p.towns[4], 3)
    return out


def _doc(p) -> dict:
    def fld(col, dtype, **ext):
        f = {"name": col, "expression": {"sql": col}, "datatype": dtype}
        if "time" in ext:
            f["dimension"] = {"is_time": True}
            f["nonportable_extensions"] = [{"vendor_name": "CEPHEI", "data": {"time_dimension": {"grain": "day"}}}]
        elif "dim" in ext:
            f["dimension"] = {}
            f["nonportable_extensions"] = [{"vendor_name": "CEPHEI", "data": {"dimension": ext["dim"]}}]
        return f

    def met(name, expr, dtype, additivity):
        return {"name": name, "expression": {"sql": expr}, "datatype": dtype,
                "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"additivity": additivity}}]}

    dataset = {
        "name": p.ds, "source": {"kind": "table", "identifier": [p.schema, p.ds]}, "primary_key": [p.id],
        "fields": [fld(p.id, "Integer"), fld(p.key, "String"),
                   fld(p.name, "String", dim={"pii": "mask", "person_key": p.key}),
                   fld(p.phone, "String", dim={"pii": "allow_aggregate_only", "person_key": p.key}),
                   fld(p.town, "String", dim={}), fld(p.day, "Date", time=True), fld(p.amount, "Decimal")],
        "metrics": [met("amount_total", f"SUM({p.amount})", "Decimal", "additive"),
                    met("person_count", f"COUNT(DISTINCT {p.key})", "Integer", "non_additive"),
                    met("phone_count", f"COUNT(DISTINCT {p.phone})", "Integer", "non_additive")],
        "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {
            "ident": {"parts": [p.schema, p.ds]}, "grain_keys": [p.id],
            "freshness_source": "column_max", "freshness_column": p.day}}]}
    mid = lambda col: f"{p.ds}.{col}"                                   # noqa: E731
    return {"version": "0.3.0.dev0", "name": f"model_{p.ds}", "description": "invented people",
            "datasets": [dataset], "relationships": [],
            "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {
                "tenant": {"locale": {"babel_locale": "en_US", "decimal_places": 2},
                           "calendar": {"type": "gregorian", "fiscal_year_start_month": 1,
                                        "fiscal_year_label": "end_year", "week_start": "mon", "timezone": "UTC"},
                           "warehouse_policy": {"loader_query_budget": 200, "loader_sampling": False},
                           "roles": [{"name": "role_all", "access_scope": "all_rows", "can_view_sql": True}],
                           "row_grants": []},
                "views": [{"name": "view_people", "datasets": [p.ds],
                           "measures": [mid("amount_total"), mid("person_count"), mid("phone_count")],
                           "dimensions": [mid(p.name), mid(p.phone), mid(p.town)],
                           "time_dimensions": [mid(p.day)],
                           "ext": {"default_time_dim": mid(p.day)}}]}}]}


def _variant(p, name: str) -> dict:
    doc = _doc(p)
    if name == "first_letter":
        h.dim_ext(doc, p.ds, p.name)["mask_form"] = "first_letter"
    elif name == "client_size":
        h.tenant(doc)["min_group_size"] = BIG_SIZE
    elif name == "open":                                    # the control: no protected column
        for col in (p.name, p.phone):
            e = h.dim_ext(doc, p.ds, col)
            e.clear()
    elif name == "more":                                    # a second area, a ratio and numbers of the last day
        mid = lambda col: f"{p.ds}.{col}"                               # noqa: E731
        ds = h.dataset(doc, p.ds)

        def met(col, expr, **ext):
            ds["metrics"].append({"name": col, "expression": {"sql": expr}, "datatype": "Decimal",
                                  "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": ext}]})
        met("amount_per_person", f"SUM({p.amount}) / NULLIF(COUNT(DISTINCT {p.key}), 0)", additivity="non_additive")
        met("last_amount", f"SUM({p.amount})", additivity="semi_additive", semi_additive_rule="latest_snapshot")
        h.dim_ext(doc, p.ds, p.name)["mask_form"] = "first_letter"
        h.dim_ext(doc, p.ds, p.town)["shared_dimension_id"] = "sid_town"
        first = h.views(doc)[0]
        first["measures"] += [mid("amount_per_person"), mid("last_amount")]
        h.views(doc).append({**h.clone(first), "name": "view_guests"})
    return doc


# ---------------------------------------------------------------- the world
class Place:
    def __init__(self, kind: str, dsn: str, pb_db: str):
        self.p, self.dsn, self.pb_db = PLACES[kind], dsn, pb_db
        self.table = f"{self.p.schema}.{self.p.ds}"
        self._published: dict = {}
        self.proc = self.eng = self.runner = None

    def m(self, col: str) -> str:
        return f"{self.p.ds}.{getattr(self.p, col, col)}"

    def sql(self, query: str, *params) -> list[tuple]:
        p = self.p
        return ref(self.dsn, query.format(t=self.table, key=p.key, name=p.name, phone=p.phone, town=p.town,
                                          amount=p.amount), params or None)

    def pub(self, variant: str = "default", label: str = ""):
        """Loaded and published on first use, inside the test, so that a refused load fails the test itself. `label`:
        a tenant of its own, so that the stored rows of other tests are not in it."""
        if (variant, label) not in self._published:
            fx = SimpleNamespace(dsn=self.dsn)
            made = w4.publish_doc(fx, self.pb_db, _variant(self.p, variant), index=True)
            if self.proc is None:
                self.proc = CubeProcess(self.dsn, statement_log=True).start()
                self.eng, self.runner = engine_for(self.proc, self.dsn, self.pb_db)
            self.eng.register(made.tenant, made.version, made.manifest)
            self._published[variant, label] = made
        return self._published[variant, label]

    def close(self):
        if self.runner is not None:
            self.runner.close()
            self.proc.stop()


@pytest.fixture(scope="module")
def place(request, pb_db):
    kind = request.param
    dsn = request.getfixturevalue(f"fixture_{kind}")
    p = PLACES[kind]
    admin, s, t = admin_dsn_of(dsn), sql.Identifier(p.schema), sql.Identifier(p.schema, p.ds)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(s))
        conn.execute(sql.SQL("CREATE TABLE {} ({} int PRIMARY KEY, {} text, {} text, {} text, {} text, {} date, "
                             "{} numeric(12,2))").format(t, *map(sql.Identifier, (
                                 p.id, p.key, p.name, p.phone, p.town, p.day, p.amount))))
        with conn.cursor() as cur:
            cur.executemany(sql.SQL("INSERT INTO {} VALUES (%s,%s,%s,%s,%s,%s,%s)").format(t), _rows(p))
        r = sql.Identifier(p.reader)
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(s, r))
        conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(s, r))
    world = Place(kind, dsn, pb_db)
    try:
        yield world
    finally:
        world.close()
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(s))


BOTH = pytest.mark.parametrize("place", ["alpha", "beta"], indirect=True)
ONE = pytest.mark.parametrize("place", ["alpha"], indirect=True)


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    monkeypatch.setenv("PHASE_B_AUDIT_HMAC_KEY", "test-only-audit-hmac-key-placeholder")
    monkeypatch.setenv("PHASE_B_JWT_AUDIENCE", AUD)
    monkeypatch.setenv("PHASE_B_JWT_ISSUER", ISS)


@pytest.fixture(scope="module")
def keys():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return SimpleNamespace(
        priv=k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode(),
        pub=k.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode())


# ---------------------------------------------------------------- one turn
class ScriptLLM:
    """The planner answers with the script, the writer with a fixed text. Every prompt and tool output is kept."""
    llm_adapter = "recorded_fake"

    def __init__(self, plan: dict, why_calls=()):
        self.plan, self.why_calls, self.seen = plan, list(why_calls), []

    async def run(self, *, system_prompt, user_prompt, output_model, **kw):
        self.seen += [system_prompt, user_prompt]
        planner = "sub_questions" in output_model.model_fields
        script = self.plan if planner else {"llm_model": "m", "output": {
            "narrative": "Here is the result.", "headline": "Result", "summary": "Result"}}
        if "findings" in output_model.model_fields:
            script = {"llm_model": "m", "tool_calls": self.why_calls,
                      "output": {"findings": ["The count changed."]}}
        inner = RecordedLLM(script)
        try:
            return await inner.run(system_prompt=system_prompt, user_prompt=user_prompt, output_model=output_model,
                                   **kw)
        finally:
            self.seen += inner.seen_tool_outputs


class SpyShape:
    def __init__(self, inner):
        self.inner, self.calls = inner, []

    async def shape(self, ctx, gctx, run, rows, columns, resolved=None):
        self.calls.append((list(columns), [tuple(r) for r in rows]))
        return await self.inner.shape(ctx, gctx, run, rows, columns, resolved)


class SpyDistinct:
    def __init__(self):
        self.calls = []

    def fetch(self, **kw):
        self.calls.append(kw)
        return []


def ask(world: Place, keys, monkeypatch, sq: PlannedSubQuestion, *, variant="default", question=None,
        tool_calls=(), label="", why_calls=()):
    pub = world.pub(variant, label)
    store = lambda: connect.connect_app(world.pb_db)                    # noqa: E731
    out = PlanOutput(sub_questions=[sq], overflow_clauses=[])
    llm = ScriptLLM({"llm_model": "m", "tool_calls": list(tool_calls), "output": out.model_dump(mode="json")},
                    why_calls)
    live, distinct, statements, fetched = s2.StubLiveLookup(), SpyDistinct(), [], []
    steps = real_steps(engine=world.eng, llm=llm, store_connect=store)
    shape = steps["shape"] = SpyShape(steps["shape"])
    deps = turn.TurnDeps(public_key=keys.pub, store_connect=store, engine=world.eng, llm=llm, embed_fn=fake_embed,
                         live_for=lambda c, g: live, distinct_for=lambda c, g: distinct, answer=AnswerBuilder(),
                         session=SessionStoreImpl(store, now=lambda: NOW), trace=DbTraceSink(store),
                         now=lambda: NOW, **steps)
    token = mint_test_token(private_key=keys.priv, tenant_id=pub.tenant, user_id="user_1", roles=["role_all"],
                            audience=AUD, issuer=ISS)
    real = Gateway.run

    async def spy(gw, q, params, c, **kw):
        statements.append((q, params))
        result = await real(gw, q, params, c, **kw)
        fetched.extend(result.rows)                       # what the warehouse itself gave
        return result

    with monkeypatch.context() as mp:
        mp.setattr(Gateway, "run", spy)
        response = asyncio.run(turn.run_turn(
            token, question or f"What is the amount_total by {world.p.town}?", f"s_{uuid.uuid4().hex}", deps=deps))
    (card,) = response.answers
    return SimpleNamespace(card=card, response=response, shape=shape.calls, seen=llm.seen, live=live.calls,
                           distinct=distinct.calls, statements=statements, fetched=fetched, tenant=pub.tenant)


def _ir(world: Place, measure="amount_total", dims=(), towns=(0, 1, 2), **kw) -> IRv1:
    filters = [Filter(member=world.m("town"), op="in", values=[world.p.towns[i] for i in towns])] if towns else []
    return IRv1(**{"view": "view_people", "measures": [world.m(x) for x in measure.split()],
                   "dimensions": list(dims), "time": ALL, "filters": filters, **kw})


def _data(*plans, **kw) -> PlannedSubQuestion:
    return PlannedSubQuestion(sub_question_id="sq_1", question_span="the amounts", route="data",
                              query_plans=list(plans), purposes=["breakdown"] * len(plans), **kw)


def _data_sets(card) -> list:
    return [v.data for v in [*card.kpi_cards, *card.charts, *card.tables] if v.data is not None]


def _pairs(columns, rows, dim: str, measure: str) -> list[tuple]:
    a, b = columns.index(dim), columns.index(measure)
    return sorted(((r[a], r[b] if isinstance(r[b], str) or r[b] is None else float(r[b])) for r in rows), key=repr)


def _ok(obs) -> None:
    assert obs.card.status == "ok", (obs.card.status, obs.card.not_covered_detail, obs.card.narrative_notice)


# ---------------------------------------------------------------- everything that is kept or sent
STORE_TABLES = ("session_turns", "clarify_state", "gateway_audit", "result_cache", "value_index", "s2_routes",
                "member_cards", "trace_turn", "trace_span", "security_audit")


def _scrub(v):
    """Without the durations: they are numbers by chance, as is the running row number `id` (_stored)."""
    if isinstance(v, dict):
        return {k: _scrub(x) for k, x in v.items() if not re.search(r"(^|_)ms($|_)", str(k))}
    if isinstance(v, (list, tuple)):
        return [_scrub(x) for x in v]
    return v


def _stored(world: Place, tenant: str) -> dict[str, str]:
    conn = connect.connect_app(world.pb_db)
    try:
        out = {}
        for table in STORE_TABLES:
            with connect.tenant_scope(conn, tenant):
                cur = conn.execute(f"SELECT * FROM phase_b.{table} WHERE tenant_id = %s", (tenant,))
                names = [c.name for c in cur.description]
                rows = [{n: v for n, v in zip(names, r) if n not in ("embedding", "id") and not isinstance(v, datetime)}
                        for r in cur.fetchall()]
            out[table] = json.dumps(_scrub(rows), default=str) if rows else ""
        return out
    finally:
        conn.close()


def _places(world: Place, *observed) -> dict[str, str]:
    out = {"answer": "", "warehouse_rows": "", "ai_prompts": "", "statements": ""}
    for o in observed:
        out["answer"] += json.dumps(_scrub(o.response.model_dump(mode="json")))
        out["warehouse_rows"] += json.dumps(o.shape, default=str)
        out["ai_prompts"] += "\n".join(o.seen)
        out["statements"] += json.dumps(o.statements, default=str)
    for o in {o.tenant: o for o in observed}:
        for table, blob in _stored(world, o).items():
            out[table] = out.get(table, "") + blob
    return out


def _markers(p) -> list[str]:
    rows = _rows(p)
    words = {r[1] for r in rows} | {r[2] for r in rows} | {r[3] for r in rows}
    words |= {part for r in rows if r[2] and not r[2].startswith("Crowd") for part in r[2].split()}
    words.add("Crowdmember")
    return sorted(w.casefold() for w in words if w)


def _crowd_number(places: dict[str, str]) -> dict[str, str]:
    """The places that hold the hidden number, each with the text around it."""
    return {k: blob[max(0, m.start() - 40):m.end() + 20] for k, blob in places.items()
            if (m := _CROWD_NUMBER.search(blob))}


def _found(world: Place, places: dict[str, str]) -> dict[str, list[str]]:
    return {where: hits[:3] for where, blob in places.items()
            if (hits := [m for m in _markers(world.p) if m in blob.casefold()])}


# ================================================================ publish and index
@BOTH
def test_protected_columns_publish_and_enter_no_index(place):
    """PRV-2 PRV-11: the value index, the cards and the live search hold no protected value."""
    pub = place.pub()
    stored = _stored(place, pub.tenant)
    assert place.p.towns[0] in stored["value_index"], "the control: an open column is indexed"
    assert _found(place, {k: stored[k] for k in ("value_index", "member_cards")}) == {}
    ctx_user = w4.user(pub.tenant, "role_all")
    live = s2.StubLiveLookup()
    conn = connect.connect_app(place.pb_db)
    try:
        for col in ("name", "phone"):
            assert s2.route(pub.manifest, place.m(col)) == "excluded"
            with pytest.raises(s2.LookupRefused):
                s2.lookup_values(place.m(col), "a", pub.manifest, ctx_user, live, conn=conn,
                                 tenant_id=pub.tenant, version=pub.version)
    finally:
        conn.close()
    assert live.calls == []


@ONE
def test_a_person_key_with_several_names_is_a_report_line_with_a_count(place):
    """PRV-5: the town stands in for a key that does not name one person."""
    doc = _doc(place.p)
    h.dim_ext(doc, place.p.ds, place.p.name)["person_key"] = place.p.town
    report = load(doc, ReadOnlyRunner(place.dsn, budget=500))
    want = place.sql("SELECT COUNT(*) FROM (SELECT {town} FROM {t} WHERE {town} IS NOT NULL AND {name} IS NOT NULL "
                     "GROUP BY {town} HAVING COUNT(DISTINCT {name}) > 1) g")[0][0]
    (item,) = [i for i in report.items if i.name == f"person_key_not_unique:{place.m('name')}"]
    assert str(want) in re.findall(r"\d+", json.dumps(vars(item), default=str).replace(item.name, ""))
    assert _found(place, {"report": json.dumps([vars(i) for i in report.items], default=str)}) == {}


# ================================================================ masked split
@pytest.mark.parametrize("variant, label", [
    ("default", "'•••'"),
    ("first_letter", "substr(min({name}), 1, 1) || '•••'"),
], ids=["full", "first_letter"])
@BOTH
def test_a_masked_split_gives_one_row_for_each_person(place, keys, monkeypatch, variant, label):
    """PRV-1 PRV-6 PRV-7: the database groups by the key; equal names and equal masks stay separate rows."""
    want = sorted(((text, float(total)) for text, total in place.sql(
        "SELECT " + label + ", SUM({amount}) FROM {t} WHERE {town} = ANY(%s) GROUP BY {key}",
        place.p.towns[:3])), key=repr)
    assert len(want) == len(place.p.people)
    dim, total = place.m("name"), place.m("amount_total")
    obs = ask(place, keys, monkeypatch, _data(_ir(place, dims=[dim])), variant=variant)
    _ok(obs)
    ((columns, rows),) = [(c, r) for c, r in obs.shape if dim in c]
    assert _pairs(columns, rows, dim, total) == want
    shown = [_pairs(d.columns, d.rows, dim, total) for d in _data_sets(obs.card) if dim in d.columns]
    assert want in shown, shown
    assert _found(place, {"rows": json.dumps(rows, default=str),
                          "answer": obs.response.model_dump_json()}) == {}
    fetched = json.dumps(obs.fetched, default=str)                          # PRV-7: masked in the SQL itself
    assert obs.fetched and [n for n in place.p.people if n in fetched] == []


@ONE
def test_a_masked_top_3_keeps_one_row_for_each_person(place, keys, monkeypatch):
    """PRV-10: three people with the same masked text are three rows."""
    want = sorted((("•••", float(v)) for _, v in place.sql(
        "SELECT {key}, SUM({amount}) FROM {t} WHERE {town} = ANY(%s) GROUP BY 1 ORDER BY 2 DESC LIMIT 3",
        place.p.towns[:3])), key=repr)
    dim, total = place.m("name"), place.m("amount_total")
    obs = ask(place, keys, monkeypatch, _data(_ir(place, dims=[dim], rank=Rank(by=total, n=3))))
    _ok(obs)
    shown = [_pairs(d.columns, d.rows, dim, total) for d in _data_sets(obs.card) if dim in d.columns]
    assert want in shown, shown
    assert _found(place, {"answer": obs.response.model_dump_json()}) == {}


# ================================================================ small groups
def _counts(place: Place, column: str, size: int, towns) -> list[tuple]:
    got = place.sql("SELECT {town}, COUNT(DISTINCT {" + column + "}) FROM {t} WHERE {town} = ANY(%s) GROUP BY 1",
                    [place.p.towns[i] for i in towns])
    return sorted(((town, f"fewer than {size}" if 0 < n < size else float(n)) for town, n in got), key=repr)


@pytest.mark.parametrize("measure, column", [("person_count", "key"), ("phone_count", "phone")],
                         ids=["count_of_the_person_key", "count_of_a_protected_column"])
@BOTH
def test_a_small_protected_count_is_replaced_and_zero_stays(place, keys, monkeypatch, measure, column):
    """PRV-13 PRV-14 PRV-15 PRV-18: towns with N, N-1, 1 and 0 people."""
    towns = (0, 1, 2, 3)
    want = _counts(place, column, N, towns)
    assert [v for _, v in want].count(f"fewer than {N}") == 2 and 0.0 in [v for _, v in want]
    dim, count = place.m("town"), place.m(measure)
    obs = ask(place, keys, monkeypatch, _data(_ir(place, measure, dims=[dim], towns=towns)))
    _ok(obs)
    ((columns, rows),) = [(c, r) for c, r in obs.shape if dim in c]
    assert _pairs(columns, rows, dim, count) == want
    hidden = {town for town, v in want if isinstance(v, str)}
    for data in _data_sets(obs.card):                       # a chart shows no point for a hidden count
        if dim in data.columns and count in data.columns:
            points = dict(_pairs(data.columns, data.rows, dim, count))
            assert all(not isinstance(points.get(t), float) for t in hidden), points
    cells = [r for t in obs.card.tables for r in t.data.rows]               # PRV-27: the text is in its cell
    assert [[town, f"fewer than {N}"] for town in sorted(hidden)] == sorted(r for r in cells if r[0] in hidden), cells
    assert _note(obs, N)


@ONE
def test_without_a_protected_column_every_count_is_shown(place, keys, monkeypatch):
    """PRV-14: N is 1, as today (passes today)."""
    dim, count = place.m("town"), place.m("person_count")
    obs = ask(place, keys, monkeypatch, _data(_ir(place, "person_count", dims=[dim], towns=(0, 1, 2, 3))),
              variant="open")
    _ok(obs)
    ((columns, rows),) = [(c, r) for c, r in obs.shape if dim in c]
    assert _pairs(columns, rows, dim, count) == _counts(place, "key", 1, (0, 1, 2, 3))


def _crowd_card(place: Place, path: str) -> tuple[PlannedSubQuestion, list]:
    """(card, tool calls of the why loop) for a question whose answer holds the count of the crowd."""
    count = place.m("person_count")
    if path == "split":
        return _data(_ir(place, "person_count", dims=[place.m("town")], towns=(4,))), []
    if path == "single_number":
        return _data(_ir(place, "person_count", towns=(4,))), []
    if path == "two_query_plans":
        return _data(_ir(place, "person_count", towns=(4,)), _ir(place, "person_count", towns=(0,)),
                     combine=CrossFactCombine(side_indices=[0, 1], ops=["diff"])), []
    base = _ir(place, "person_count", towns=(4,), compare=Compare(kind="previous_period"),
               time=TimeRange(kind="relative", unit="month", n=1, anchor="completed"))
    card = PlannedSubQuestion(sub_question_id="sq_1", question_span="why", route="why", query_plans=[base],
                              purposes=["comparison"])
    return card, [{"name": "compare_periods", "args": {"measure": count}}]          # January holds the crowd


@pytest.mark.parametrize("path", ["split", "single_number", "two_query_plans", "why"])
@ONE
def test_the_hidden_number_is_nowhere(place, keys, monkeypatch, caplog, path):
    """PRV-14 PRV-15 PRV-18: the client's own size; the count of the crowd is in no answer, store, log or prompt."""
    assert place.sql("SELECT COUNT(DISTINCT {key}) FROM {t} WHERE {town} = %s", place.p.towns[4])[0][0] == CROWD
    card, why_calls = _crowd_card(place, path)
    with caplog.at_level(logging.DEBUG, logger="phase_b"):
        obs = ask(place, keys, monkeypatch, card, variant="client_size", label=path, why_calls=why_calls)
    _ok(obs)
    places = _places(place, obs) | {"log": caplog.text}
    assert f"fewer than {BIG_SIZE}" in places["ai_prompts"]
    if path != "why":                                   # the findings of "why" are the AI's own words
        assert f"fewer than {BIG_SIZE}" in json.dumps([d.rows for d in _data_sets(obs.card)])
    assert _note(obs, BIG_SIZE)
    assert _crowd_number(places) == {}


@ONE
def test_the_result_cache_holds_no_key_name_or_hidden_number(place):
    """PRV-7 PRV-15, question Q1. A turn passes no data freshness today, so nothing is cached: run the engine as a
    caller that does."""
    pub = place.pub("client_size", "cache")
    who = step_user(pub.tenant, "role_all")

    def run(ir):
        gctx = step_ctx(pub.tenant, pub.version, policy_hash="p", freshness="fresh_1")
        return asyncio.run(place.eng.run(ir, who, gctx))

    run(_ir(place, towns=()).model_copy(update={"dimensions": [place.m("town")]}))
    assert _stored(place, pub.tenant)["result_cache"], "the control: a result is cached"
    run(_ir(place, dims=[place.m("name")]))
    run(_ir(place, "person_count", towns=(4,)))
    blob = _stored(place, pub.tenant)["result_cache"]
    assert _found(place, {"result_cache": blob}) == {}
    assert not _CROWD_NUMBER.search(blob)

@ONE
def test_values_calculated_from_a_hidden_count_are_hidden_too(place, keys, monkeypatch):
    """PRV-16: N-1 people against N people: no difference, % change or ratio."""
    town = place.m("town")
    side = lambda i: [Filter(member=town, op="eq", values=[place.p.towns[i]])]          # noqa: E731
    left, right = (float(place.sql("SELECT COUNT(DISTINCT {key}) FROM {t} WHERE {town} = %s",
                                   place.p.towns[i])[0][0]) for i in (1, 0))
    compare = Compare(kind="segments", filter_left=side(1), filter_right=side(0),
                      ops=["diff", "pct_diff", "ratio"])
    obs = ask(place, keys, monkeypatch, _data(_ir(place, "person_count", towns=(), compare=compare)))
    _ok(obs)
    cells = [c for _, rows in obs.shape for r in rows for c in r]
    assert f"fewer than {N}" in cells and left not in [float(c) for c in cells if not isinstance(c, str)
                                                       and c is not None]
    derived = {float(left - right), float((left - right) / right * 100), (left - right) / right, left / right}
    shown = [c for c in cells if not isinstance(c, str) and c is not None]
    shown += [c for d in _data_sets(obs.card) for r in d.rows for c in r if isinstance(c, (int, float))]
    assert derived.isdisjoint(float(c) for c in shown), shown


# ================================================================ filter, search, list of values
@pytest.mark.parametrize("column, op", [("name", "eq"), ("name", "contains"), ("phone", "eq")])
@ONE
def test_a_protected_value_is_never_looked_up(place, keys, monkeypatch, column, op):
    """PRV-9: no statement and no search, and the same card for a person who exists and one who does not."""
    real = place.sql("SELECT {" + column + "} FROM {t} WHERE {" + column + "} IS NOT NULL ORDER BY 1 LIMIT 1")[0][0]
    seen = []
    for value in (real, "Nobody Atall"):
        flt = Filter(member=place.m(column), op=op, values=[value])
        obs = ask(place, keys, monkeypatch, _data(_ir(place, towns=(), filters=[flt])))
        assert obs.card.status == "not_covered", obs.card.status
        assert "personal_data_no_filter" in (obs.card.not_covered_detail or ""), obs.card.not_covered_detail
        assert obs.statements == [] and obs.live == [] and obs.shape == []
        seen.append(obs.card.model_dump(exclude={"verdict_target_id"}))
    assert seen[0] == seen[1]


@pytest.mark.parametrize("column", ["name", "phone"])
@ONE
def test_the_list_route_itself_never_asks_for_protected_values(place, column):
    """PRV-9: routes.distinct_values, behind B7."""
    pub = place.pub()
    conn = connect.connect_app(place.pb_db)
    try:
        ctx = b1_load.load(conn, w4.user(pub.tenant, "role_all"))
        source = SpyDistinct()
        req = DistinctValuesRequest(view="view_people", dimension=place.m(column), filters=[])
        result = routes.distinct_values(conn, ctx, req, source)
    finally:
        conn.close()
    assert source.calls == [] and result.values == []
    assert result.card.status in ("not_covered", "policy_denied")


# ================================================================ spec 5.4: the marker test
def _walk(place: Place, keys, monkeypatch) -> list:
    """Questions without any personal value: a list by name, counts, and a planner that searches the columns."""
    search = [{"name": "get_dimension_values", "args": {"dimension_id": place.m(c), "search_term": "a"}}
              for c in ("name", "phone")]
    town = place.m("town")
    plans = [_ir(place, dims=[place.m("name")]),
             _ir(place, "phone_count person_count", dims=[town]),
             _ir(place, "person_count", towns=())]
    return [ask(place, keys, monkeypatch, _data(ir), label="marker", tool_calls=search) for ir in plans]


SEARCHED = ("answer", "warehouse_rows", "ai_prompts", "statements", "session_turns", "gateway_audit",
            "value_index", "member_cards", "trace_span")


@BOTH
def test_marker_no_real_name_or_key_is_kept_or_sent(place, keys, monkeypatch, caplog):
    """Spec 5.4, PRV-7 PRV-11: invented names, phones and keys in no answer, stored row, query log, trace or
    AI prompt."""
    with caplog.at_level(logging.DEBUG, logger="phase_b"):
        observed = _walk(place, keys, monkeypatch)
    for obs in observed:
        _ok(obs)
    places = _places(place, *observed) | {"log": caplog.text}
    assert [k for k in SEARCHED if not places.get(k)] == [], "a searched place is empty: the test proves nothing"
    assert _found(place, places) == {}


@ONE
def test_marker_control_an_open_column_is_found(place, keys, monkeypatch):
    """Spec 5.4: the same search finds the names when the column is open (passes today)."""
    obs = ask(place, keys, monkeypatch, _data(_ir(place, dims=[place.m("name")])), variant="open")
    _ok(obs)
    places = _places(place, obs)
    hits = _found(place, places)
    assert {"answer", "warehouse_rows", "value_index"} <= set(hits), hits
    # the searches of the other tests work on what the product really returns
    dim, total = place.m("name"), place.m("amount_total")
    want = sorted(((n, float(v)) for n, v in place.sql(
        "SELECT {name}, SUM({amount}) FROM {t} WHERE {town} = ANY(%s) GROUP BY 1", place.p.towns[:3])), key=repr)
    assert want in [_pairs(d.columns, d.rows, dim, total) for d in _data_sets(obs.card) if dim in d.columns]
    assert obs.fetched
    top = ask(place, keys, monkeypatch, _data(_ir(place, dims=[dim], rank=Rank(by=total, n=3))), variant="open")
    _ok(top)
    best = sorted(sorted(want, key=lambda r: -r[1])[:3], key=repr)
    assert best in [_pairs(d.columns, d.rows, dim, total) for d in _data_sets(top.card) if dim in d.columns]
    assert _crowd_number(places) == {}


# ================================================================ PRV-19 to PRV-27
def _two_areas(place: Place, ops=("diff", "pct_diff", "ratio"), towns=(0, 1), **kw) -> PlannedSubQuestion:
    town = place.m("town")
    return _data(*(_ir(place, "person_count", dims=[town], towns=towns, view=v, **kw)
                   for v in ("view_people", "view_guests")),
                 combine=CrossFactCombine(side_indices=[0, 1], shared_dimensions=["sid_town"], ops=list(ops)))


@ONE
def test_two_areas_side_by_side_show_no_small_count(place, keys, monkeypatch, caplog):
    """PRV-15 PRV-16, 7A Form C: N people and N-1 people in each area, joined by town in one statement or two."""
    p, town = place.p, place.m("town")
    with caplog.at_level(logging.DEBUG, logger="phase_b"):
        obs = ask(place, keys, monkeypatch, _two_areas(place), variant="more", label="two_areas")
    _ok(obs)
    ((columns, rows),) = [(c, r) for c, r in obs.shape if town in c]
    by_town = {r[columns.index(town)]: dict(zip(columns, r)) for r in rows}
    sides = [c for c in columns if c.endswith("person_count") and c[1] == ":" and c[0] in "ab"]
    assert len(sides) == 2 and set(by_town) == set(p.towns[:2])
    assert [float(by_town[p.towns[0]][c]) for c in sides] == [N, N]
    assert [by_town[p.towns[1]][c] for c in sides] == [f"fewer than {N}"] * 2
    ops = [c for c in columns if c in ("diff", "pct_diff", "ratio")]
    assert [by_town[p.towns[0]][c] for c in ops] == [0.0, 0.0, 1.0]
    assert [by_town[p.towns[1]][c] for c in ops] == ["not shown"] * 3
    (table,) = obs.card.tables
    (small,) = [r for r in table.data.rows if r[0] == p.towns[1]]
    assert [small[table.data.columns.index(c)] for c in (*sides, *ops)] == [f"fewer than {N}"] * 2 + ["not shown"] * 3
    assert _note(obs, N)


@ONE
def test_two_areas_with_a_large_client_size_hold_the_number_nowhere(place, keys, monkeypatch, caplog):
    """PRV-14 PRV-15: as test_the_hidden_number_is_nowhere, on the path with two areas."""
    with monkeypatch.context() as mp:
        mp.setitem(globals(), "_variant", _sized(_variant))
        with caplog.at_level(logging.DEBUG, logger="phase_b"):
            obs = ask(place, keys, monkeypatch, _two_areas(place, ops=("diff",), towns=(4,)), variant="more",
                      label="two_areas_size")
    _ok(obs)
    places = _places(place, obs) | {"log": caplog.text}
    assert f"fewer than {BIG_SIZE}" in places["answer"] and f"fewer than {BIG_SIZE}" in places["ai_prompts"]
    assert _crowd_number(places) == {}


def _sized(variant):
    def make(p, name):
        doc = variant(p, name)
        h.tenant(doc)["min_group_size"] = BIG_SIZE
        return doc
    return make


@ONE
def test_a_ratio_with_a_small_count_is_not_shown(place, keys, monkeypatch):
    """PRV-25 PRV-27: amount for each person: the town with N people has a number, the others have none."""
    town, m = place.m("town"), place.m("amount_per_person")
    obs = ask(place, keys, monkeypatch, _data(_ir(place, "amount_per_person", dims=[town])), variant="more")
    _ok(obs)
    want = {t: float(a) / n for t, a, n in place.sql(
        "SELECT {town}, SUM({amount}), COUNT(DISTINCT {key}) FROM {t} WHERE {town} = ANY(%s) GROUP BY 1",
        place.p.towns[:3])}
    ((columns, rows),) = [(c, r) for c, r in obs.shape if town in c]
    assert m in columns and len(columns) == 2, "the count that hides the value is not a column of its own"
    got = dict(_pairs(columns, rows, town, m))
    assert got[place.p.towns[0]] == pytest.approx(want[place.p.towns[0]])
    assert [got[t] for t in place.p.towns[1:3]] == ["not shown"] * 2
    for data in _data_sets(obs.card):
        for t in place.p.towns[1:3]:
            assert all(not isinstance(c, (int, float)) for r in data.rows if t in r for c in r), data
    cells = {r[0]: r[1] for t in obs.card.tables for r in t.data.rows}
    assert [cells[t] for t in place.p.towns[1:3]] == ["not shown"] * 2 and _note(obs, N)


def _note(obs, size: int) -> bool:
    """PRV-18: the answer says that small groups are not shown."""
    return any(f"fewer than {size} people are not shown" in x for x in disclosures.shown(obs.card.how_made))


def _insert(place: Place, rows):
    """Rows of one test; the returned function takes them away."""
    t = sql.Identifier(place.p.schema, place.p.ds)
    ids = [r[0] for r in rows]
    with psycopg.connect(admin_dsn_of(place.dsn), autocommit=True) as conn, conn.cursor() as cur:
        cur.executemany(sql.SQL("INSERT INTO {} VALUES (%s,%s,%s,%s,%s,%s,%s)").format(t), rows)

    def undo():
        with psycopg.connect(admin_dsn_of(place.dsn), autocommit=True) as conn:
            conn.execute(sql.SQL("DELETE FROM {} WHERE {} = ANY(%s)").format(t, sql.Identifier(place.p.id)), (ids,))
    return undo


@ONE
def test_a_blank_name_is_shown_as_no_value(place, keys, monkeypatch, request):
    """PRV-26: a person without a name, one with spaces for a name, and visits without a person."""
    p, dim, total = place.p, place.m("name"), place.m("amount_total")
    request.addfinalizer(_insert(place, [
        (9001, "PKA-B1-QX", None, None, p.towns[3], date(2025, 1, 10), 41),
        (9002, "PKA-B2-QX", "   ", None, p.towns[3], date(2025, 1, 10), 43)]))
    obs = ask(place, keys, monkeypatch, _data(_ir(place, dims=[dim], towns=(3,))), variant="first_letter")
    _ok(obs)
    ((columns, rows),) = [(c, r) for c, r in obs.shape if dim in c]
    assert _pairs(columns, rows, dim, total) == [(None, 23.0), (None, 41.0), (None, 43.0)]
    assert "(no value)" in obs.response.model_dump_json() and "•••" not in repr(rows)


@ONE
def test_masked_rows_with_equal_numbers_have_no_fixed_order(place, request):
    """PRV-26: eight people with one amount; neither the order of the names nor of the keys comes back."""
    p, dim = place.p, place.m("name")
    request.addfinalizer(_insert(place, [
        (9100 + i, f"PKA-E{i}-QX", f"{letter}quil Even{i}", None, "Evenford", date(2025, 1, 10), 50)
        for i, letter in enumerate("ABCDEFGH")]))
    pub = place.pub("first_letter")
    who = step_user(pub.tenant, "role_all")
    ir = _ir(place, dims=[dim], towns=()).model_copy(update={
        "filters": [Filter(member=place.m("town"), op="eq", values=["Evenford"])]})
    seen = []
    for _ in range(6):
        res = asyncio.run(place.eng.run(ir, who, step_ctx(pub.tenant, pub.version)))
        seen.append("".join(r[res.columns.index(dim)][0] for r in res.rows))
    assert {"".join(sorted(x)) for x in seen} == {"ABCDEFGH"}
    assert len(set(seen)) > 1, seen


@ONE
def test_a_masked_split_with_a_number_of_the_last_day(place, keys, monkeypatch):
    """PRV-6 PRV-7 with a stock measure: one row for each person, no key and no name, also not in the rows of the
    warehouse for the name."""
    dim = place.m("name")
    obs = ask(place, keys, monkeypatch, _data(_ir(place, "last_amount", dims=[dim])), variant="more")
    _ok(obs)
    ((columns, rows),) = [(c, r) for c, r in obs.shape if dim in c]
    assert columns == [dim, place.m("last_amount")] and rows
    assert all(re.fullmatch(".•••", r[0]) for r in rows), rows
    assert _found(place, {"rows": json.dumps(rows, default=str), "answer": obs.response.model_dump_json(),
                          "prompts": "\n".join(obs.seen)}) == {}
    fetched = json.dumps(obs.fetched, default=str)
    assert [n for n in place.p.people if n in fetched] == []


@pytest.mark.parametrize("key_in_view", [True, False])
@ONE
def test_a_stock_measure_of_each_person_never_gives_the_key(place, key_in_view):
    """PRV-7 PRV-21: the rule "last" needs the key of the daily rows, which is the person key. Straight on the engine:
    the loader would refuse this grain for the visits without a person."""
    p, doc, pub = place.p, _variant(place.p, "more"), place.pub("more")
    h.ext_data(h.dataset(doc, p.ds))["grain_keys"] = [p.key, p.day]
    h.ext_data(h.metric(doc, p.ds, "last_amount"))["semi_additive_rule"] = "last"
    if key_in_view:
        h.views(doc)[0]["dimensions"].append(place.m("key"))
        h.field(doc, p.ds, p.key)["dimension"] = {}
        h.dim_ext(doc, p.ds, p.key)
    place.eng.register(pub.tenant, 77, doc)
    ir = _ir(place, "last_amount", dims=[place.m("name")])
    res = asyncio.run(place.eng.run(ir, step_user(pub.tenant, "role_all"), step_ctx(pub.tenant, 77)))
    if not key_in_view:
        assert res.status == "error" and res.error_code == "semi_additive_entity_key_not_in_view"
        return
    want = sorted(float(v) for (v,) in place.sql(
        "SELECT SUM({amount}) FROM {t} v WHERE {town} = ANY(%s) AND visit_day = (SELECT MAX(visit_day) FROM {t} x "
        "WHERE x.{key} = v.{key}) GROUP BY {key}", p.towns[:3]))
    assert res.status == "ok" and res.columns == [place.m("name"), place.m("last_amount")], res
    assert sorted(float(r[1]) for r in res.rows) == want and all(re.fullmatch(".•••", r[0]) for r in res.rows)


@pytest.mark.parametrize("variant", ["default", "more"], ids=["full", "first_letter"])
@ONE
def test_a_masked_split_over_time_keeps_people_apart(place, keys, monkeypatch, variant):
    """PRV-6: people with the same masked text have months of their own; no month of one is filled for another."""
    dim, total = place.m("name"), place.m("amount_total")
    want = sorted(float(v) for _, _, v in place.sql(
        "SELECT {key}, date_trunc('month', visit_day), SUM({amount}) FROM {t} WHERE {town} = ANY(%s) GROUP BY 1, 2",
        place.p.towns[:3]))
    time = TimeRange(kind="absolute", start=date(2025, 1, 1), end=date(2025, 4, 1))
    obs = ask(place, keys, monkeypatch, _data(_ir(place, dims=[dim], time_grain="month", time=time)), variant=variant)
    _ok(obs)
    ((columns, rows),) = [(c, r) for c, r in obs.shape if dim in c]
    assert sorted(float(r[columns.index(total)]) for r in rows) == want
    shown = [sorted(float(r[d.columns.index(total)]) for r in d.rows) for d in _data_sets(obs.card)
             if dim in d.columns and total in d.columns]
    assert want in shown, shown
    assert _found(place, {"answer": obs.response.model_dump_json(), "prompts": "\n".join(obs.seen)}) == {}


@ONE
def test_a_top_1_by_a_ratio_keeps_the_note_and_the_shown_number(place):
    """PRV-16 PRV-18: the limit cuts the hidden rows, that are last, not a number that is shown."""
    pub, town, m = place.pub("more"), place.m("town"), place.m("amount_per_person")
    ir = _ir(place, "amount_per_person", dims=[town], order_by=[(m, "desc")], limit=2)
    res = asyncio.run(place.eng.run(ir, step_user(pub.tenant, "role_all"), step_ctx(pub.tenant, pub.version)))
    assert res.truncated and [isinstance(r[1], str) for r in res.rows] == [False, True], res.rows
    assert res.rows[0][0] == place.p.towns[0] and res.rows[1][1] == "not shown"


@ONE
def test_a_display_only_follow_up_of_a_protected_card_runs_again(place, keys, monkeypatch):
    """PRV-19: "as a table" finds no stored rows, so the question runs again, protected."""
    count, town = place.m("person_count"), place.m("town")
    pub, store = place.pub("default", "again"), SessionStoreImpl(
        lambda: connect.connect_app(place.pb_db), now=lambda: NOW)
    obs = ask(place, keys, monkeypatch, _data(_ir(place, "person_count", dims=[town])), label="again")
    _ok(obs)
    conn = connect.connect_app(place.pb_db)
    try:
        with connect.tenant_scope(conn, pub.tenant):
            (session,) = conn.execute("SELECT DISTINCT session_id FROM phase_b.session_turns WHERE tenant_id = %s",
                                      (pub.tenant,)).fetchone()
        ctx = b1_load.load(conn, w4.user(pub.tenant, "role_all"), session_id=session)
    finally:
        conn.close()
    assert store.follow_up_target(ctx) is not None
    assert store.rerender_from_cache(ctx, "sq_1", turn_id="t9", data_freshness=None) is None
    again = asyncio.run(place.eng.run(store.last_ir(ctx, "sq_1"), step_user(pub.tenant, "role_all"),
                                      step_ctx(pub.tenant, pub.version)))
    assert f"fewer than {N}" in {r[again.columns.index(count)] for r in again.rows}


@pytest.fixture(scope="module")
def mssql_proc():
    p = CubeProcess(engine="mssql").start()
    try:
        yield p
    finally:
        p.stop()


@pytest.mark.parametrize("form, shown", [("full", "N'•••'"), ("first_letter", "+ N'•••'")])
def test_the_t_sql_text_groups_by_the_key_and_masks_the_name(mssql_proc, form, shown):
    """PRV-6 PRV-7 in T-SQL (text only: no T-SQL server): the name is only inside the masked text."""
    from pathlib import Path

    from phase_b.engine import rls
    from phase_b.engine.cube import translate
    from phase_b.engine.cube.client import CubeClient
    from phase_b.engine.sql_checks import check_policy_sql
    from phase_b.index import policy

    doc = h.read_doc(str(Path(__file__).parent / "fixtures/companies/hospital/model_items.yaml"))
    h.dim_ext(doc, "hosp_patients", "full_name")["mask_form"] = form
    role = next(r for r in h.tenant(doc)["roles"] if r["name"] == "bed_manager")
    role["deny_rules"] = [{"role": "bed_manager", "dataset": {"parts": ["wh_hosp", "hosp_patients"]},
                           "column": "town", "op": "eq", "value_source": "literal", "values": ["x"]}]
    tenant = f"tenant_{form}"
    mssql_proc.register_model(tenant, 1, translate.to_cube_model(doc, "tsql"))
    usr = step_user(tenant, "bed_manager")
    ir = IRv1(view="patient_visits", measures=["hosp_visits2.visit_count"], dimensions=["hosp_patients.full_name"],
              time=ALL)
    from phase_b.engine import personal_rows
    from phase_b.s1 import personal
    info = policy.get_model(doc)
    plan = personal_rows.plan_of(personal.of(info._m), ir)
    query = translate.ir_to_cube_query(ir, doc, dialect="tsql")
    query["measures"] += [f"patient_visits.{m}" for m in plan.hidden_measures]
    out = CubeClient(mssql_proc).sql(query, mssql_proc.token(rls.security_context(doc, usr, ["patient_visits"],
                                                                                  tenant, 1)))
    policies = rls.view_policies(doc, usr, "patient_visits", tenant)
    check_policy_sql(out.sql, out.params, "tsql", policies,
                     {ds: ".".join(info._m.ds_ext[ds].ident.parts) for ds in policies})
    text = re.sub(r"\s+", " ", out.sql)
    group = text.split("GROUP BY", 1)[1]
    assert "person_id" in group and "full_name" not in group
    assert shown in text and "MIN(CASE WHEN" in text.replace("min(", "MIN(").replace("MIN( ", "MIN(")
    # every use of the name is inside the MIN of the masked text
    inside = re.search(r"MIN\((CASE WHEN.*? END)\)", text.replace("min(", "MIN("), re.S).group(1)
    assert text.count("[full_name]") == inside.count("[full_name]") > 0
