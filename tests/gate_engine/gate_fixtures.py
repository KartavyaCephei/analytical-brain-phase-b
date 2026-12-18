"""Gate G (O4): what the gate scripts know about F-alpha and F-beta. Synthetic names only; gate-only additions are
labelled "gate-only" everywhere they show up. Nothing here is product code.

Gate-only users (the fixtures have no such users): user_1 / user_2 with grants on one shared dimension.
  F-alpha: segments_a.seg_name = segment_1 / segment_2                      (grant)
  F-beta : entities_b.entity_label = entity_1 / entity_2 (both views), plus role_b's deny rule on view_c
           (ledger_b.zone_b eq zone_3)                                       (grant + deny)
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field
from datetime import date, timedelta

from phase_b import config
from tests.fixtures import gen_alpha, gen_beta

from tests.gate_engine import gate_common as gc


# ---------------------------------------------------------------- Ossie fragments for gate-only tables
def _ds(name: str, schema: str, pk: list[str], fields: list[tuple], metrics: list[tuple]) -> dict:
    """fields: (name, datatype, kind) kind in {None, 'dim', 'time'}; metrics: (name, sql)."""
    fs = []
    for n, dtype, kind in fields:
        f = {"name": n, "expression": {"sql": n}, "datatype": dtype}
        if kind == "dim":
            f["dimension"] = {}
        elif kind == "time":
            f["dimension"] = {"is_time": True}
        fs.append(f)
    d = {"name": name, "source": {"kind": "table", "identifier": [schema, name]}, "primary_key": pk, "fields": fs,
         "metrics": [{"name": m, "expression": {"sql": s}, "datatype": "Decimal"} for m, s in metrics],
         "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"ident": {"parts": [schema, name]}}}]}
    if not d["metrics"]:
        del d["metrics"]
    return d


def _view_ext(doc: dict) -> list[dict]:
    for e in doc["nonportable_extensions"]:
        if e["vendor_name"] == "CEPHEI":
            return e["data"]["views"]
    raise KeyError("views")


# ---------------------------------------------------------------- reference SQL pieces
@dataclass
class Part:
    member: str       # Cube member, e.g. view_a.measure_c
    agg: str          # SQL aggregate, e.g. SUM(i.item_qty)
    frm: str          # FROM clause that carries every alias the conditions use


@dataclass
class Side:
    label: str
    view: str
    parts: list[Part]
    key_member: str                  # shared key member (drill-across key)
    key_expr: str
    p1_key_member: str               # key for Part 1 (one view)
    p1_key_expr: str
    range_member: str
    range_expr: str
    range_: tuple[str, str]
    opt_filter: tuple[dict, str]     # (Cube filter, SQL fragment): a filter only this side has
    grants: dict                     # user -> (Cube row_filter dict, SQL fragment)
    deny: tuple[dict, str] | None    # (Cube row_filter dict, SQL fragment) or None
    gate_only: bool = False
    note: str = ""
    opt_col: str = ""                # column name of the side-only filter (must not show in the other side's SQL)
    opt_lit: str | None = None       # literal of the side-only filter, if it has one
    naive: str = ""                  # SQL of the naive one-to-many join (fan-out) for the first measure
    tables: tuple = ()               # fact/child tables of this side (for reading a single native SQL)
    nat_filter: dict = field(default_factory=dict)   # the side-only filter on the CUBE member (native query)
    nat_range_member: str = ""       # time dimension of the CUBE (native query)

    def cube_query(self, key_member: str, flt=False, rng=False, extra=None) -> dict:
        q: dict = {"measures": [p.member for p in self.parts], "dimensions": [key_member], "limit": 50000}
        if rng:
            q["timeDimensions"] = [{"dimension": self.range_member, "dateRange": list(self.range_)}]
        if flt:
            q["filters"] = [self.opt_filter[0]]
        return q

    def conds(self, flt=False, rng=False, user=None) -> list[str]:
        c = []
        if rng:
            c.append(f"{self.range_expr} >= DATE '{self.range_[0]}' AND {self.range_expr} <= DATE '{self.range_[1]}'")
        if flt:
            c.append(self.opt_filter[1])
        if user:
            c.append(self.grants[user][1])
            if self.deny:
                c.append(self.deny[1])
        return c

    def ref_sql(self, key_expr: str, flt=False, rng=False, user=None) -> str:
        """Each part is aggregated on its own table chain to the key, then FULL OUTER JOINed (NULL key = NULL key)."""
        where = " AND ".join(f"({x})" for x in self.conds(flt, rng, user)) or "TRUE"
        subs = [f"SELECT {key_expr} AS k, {p.agg} AS m FROM {p.frm} WHERE {where} GROUP BY 1" for p in self.parts]
        if len(subs) == 1:
            return f"SELECT k, m AS m0 FROM ({subs[0]}) x"
        return (f"SELECT COALESCE(l.k, r.k) AS k, l.m AS m0, r.m AS m1 FROM "
                + gc.nullsafe_full_join(subs[0], subs[1]))

    def row_filters(self, user) -> list[dict]:
        out = [self.grants[user][0]]
        if self.deny:
            out.append(self.deny[0])
        return out


@dataclass
class Fx:
    name: str
    mod: object
    schema: str
    model: str
    sides: tuple = ()
    cache: dict = field(default_factory=dict)
    reader_dsn: str = ""
    dbname: str = ""
    only_a_key: object = None
    only_b_key: object = None
    drill_key_label: str = ""
    nat_key: str = ""                # shared dimension member for a native cube query
    only_a_native: object = None
    only_b_native: object = None
    gate_notes: list = field(default_factory=list)

    # ---- lifecycle
    def build(self) -> str:
        self.reader_dsn = self.mod.build(config.ADMIN_DSN)
        self.dbname = self.mod.DBNAME
        return self.reader_dsn

    def drop(self) -> None:
        self.mod.drop(config.ADMIN_DSN)

    def admin(self):
        return gc.admin_conn(self.dbname)

    def doc(self, gate_only: bool = False) -> dict:
        d = copy.deepcopy(gc.load_doc(self.name))
        if gate_only:
            getattr(self, "_extend_doc")(d)
        return d

    # ---- users
    def user_filters(self, user: str) -> list[dict]:
        out = []
        for s in self.sides:
            out += s.row_filters(user)
        return out


# ================================================================ F-alpha
ALPHA_E = "wh_a.events_a e LEFT JOIN wh_a.segments_a s ON s.seg_id = e.seg_id"
ALPHA_I = ("wh_a.event_items_a i JOIN wh_a.events_a e ON e.event_id = i.event_id "
           "LEFT JOIN wh_a.segments_a s ON s.seg_id = e.seg_id")
ALPHA_V = "wh_a.visits_a v LEFT JOIN wh_a.segments_a s ON s.seg_id = v.seg_id"
ALPHA_N = ("wh_a.visit_notes_a n JOIN wh_a.visits_a v ON v.visit_id = n.visit_id "
           "LEFT JOIN wh_a.segments_a s ON s.seg_id = v.seg_id")


def _alpha_grants(view: str) -> dict:
    return {u: ({"member": f"{view}.seg_name", "operator": "equals", "values": [seg]}, f"s.seg_name = '{seg}'")
            for u, seg in (("user_1", "segment_1"), ("user_2", "segment_2"))}


def _alpha_extend_doc(doc: dict) -> None:
    doc["datasets"].append(_ds("visits_a", "wh_a", ["visit_id"],
                               [("visit_id", "Integer", None), ("visit_date", "Date", "time"),
                                ("seg_id", "Integer", "dim"), ("visit_kind", "String", "dim"),
                                ("visit_qty", "Integer", None)], [("measure_v", "SUM(visit_qty)")]))
    doc["datasets"].append(_ds("visit_notes_a", "wh_a", ["note_id"],
                               [("note_id", "Integer", None), ("visit_id", "Integer", None),
                                ("note_qty", "Integer", None)], [("measure_w", "SUM(note_qty)")]))
    doc["relationships"] += [
        {"name": "visits_to_segments", "from": "visits_a", "to": "segments_a", "from_columns": ["seg_id"],
         "to_columns": ["seg_id"], "cardinality": "ManyToOne"},
        {"name": "visits_to_notes", "from": "visits_a", "to": "visit_notes_a", "from_columns": ["visit_id"],
         "to_columns": ["visit_id"], "cardinality": "OneToMany"}]
    _view_ext(doc).append({"name": "view_g", "datasets": ["visits_a", "visit_notes_a", "segments_a"],
                           "measures": ["visits_a.measure_v", "visit_notes_a.measure_w"],
                           "dimensions": ["segments_a.seg_name", "visits_a.visit_kind"],
                           "time_dimensions": ["visits_a.visit_date"]})


def _alpha_extend_db(fx: Fx) -> None:
    """gate-only: a second fact table with its own one-to-many child, plus one key on each side only."""
    rnd = random.Random(4242)
    with fx.admin() as c:
        c.execute("""
          CREATE TABLE wh_a.visits_a (visit_id int PRIMARY KEY, visit_date date NOT NULL, seg_id int,
                                      visit_kind text NOT NULL, visit_qty int NOT NULL);
          CREATE TABLE wh_a.visit_notes_a (note_id int PRIMARY KEY, visit_id int NOT NULL, note_qty int NOT NULL);
          INSERT INTO wh_a.segments_a VALUES (91, 'only_a_seg', 'tier_1'), (92, 'only_b_seg', 'tier_1');
          INSERT INTO wh_a.events_a VALUES (900001, DATE '2024-06-15', 91, 1, 'code_3', 123.45, 3, 900001);
          INSERT INTO wh_a.event_items_a VALUES (900001, 900001, 2), (900002, 900001, 4);""")
        visits, notes, nid = [], [], 0
        for v in range(1, 601):
            seg = None if rnd.random() < 0.05 else rnd.randint(1, 5)
            visits.append((v, date(2024, 1, 1) + timedelta(days=rnd.randint(0, 729)), seg,
                           f"kind_{rnd.randint(1, 2)}", rnd.randint(1, 9)))
            if v <= 300:
                for _ in range(rnd.randint(1, 3)):
                    nid += 1
                    notes.append((nid, v, rnd.randint(1, 6)))
        visits += [(900001, date(2024, 6, 20), 92, "kind_1", 7), (900002, date(2024, 6, 21), 92, "kind_2", 3)]
        notes += [(900001, 900001, 5), (900002, 900001, 1), (900003, 900002, 2)]
        with c.cursor() as cur:
            cur.executemany("INSERT INTO wh_a.visits_a VALUES (%s,%s,%s,%s,%s)", visits)
            cur.executemany("INSERT INTO wh_a.visit_notes_a VALUES (%s,%s,%s)", notes)
        c.execute(f"GRANT SELECT ON wh_a.visits_a, wh_a.visit_notes_a TO {gen_alpha.READER}")


def make_alpha() -> Fx:
    side_a = Side(
        "A", "view_a",
        [Part("view_a.measure_a", "SUM(e.amount_a)", ALPHA_E), Part("view_a.measure_c", "SUM(i.item_qty)", ALPHA_I)],
        "view_a.seg_name", "s.seg_name", "view_a.seg_name", "s.seg_name",
        "view_a.date_a", "e.date_a", ("2024-03-01", "2024-08-31"),
        ({"member": "view_a.region_code", "operator": "set"}, "e.region_code IS NOT NULL"),
        _alpha_grants("view_a"), None,
        note="measure_a on events_a (fact) and measure_c on event_items_a (one-to-many child)",
        opt_col="region_code",
        naive="SELECT s.seg_name AS k, SUM(e.amount_a) AS m0 FROM wh_a.events_a e "
              "JOIN wh_a.event_items_a i ON i.event_id = e.event_id "
              "LEFT JOIN wh_a.segments_a s ON s.seg_id = e.seg_id GROUP BY 1")
    side_b = Side(
        "B", "view_g",
        [Part("view_g.measure_v", "SUM(v.visit_qty)", ALPHA_V), Part("view_g.measure_w", "SUM(n.note_qty)", ALPHA_N)],
        "view_g.seg_name", "s.seg_name", "view_g.seg_name", "s.seg_name",
        "view_g.visit_date", "v.visit_date", ("2024-06-01", "2024-12-31"),
        ({"member": "view_g.visit_kind", "operator": "equals", "values": ["kind_1"]}, "v.visit_kind = 'kind_1'"),
        _alpha_grants("view_g"), None, gate_only=True,
        note="GATE-ONLY view_g: made-up fact visits_a + one-to-many child visit_notes_a (not in the fixture model)",
        opt_col="visit_kind", opt_lit="kind_1",
        naive="SELECT s.seg_name AS k, SUM(v.visit_qty) AS m0 FROM wh_a.visits_a v "
              "JOIN wh_a.visit_notes_a n ON n.visit_id = v.visit_id "
              "LEFT JOIN wh_a.segments_a s ON s.seg_id = v.seg_id GROUP BY 1")
    side_a.tables, side_b.tables = ("events_a", "event_items_a"), ("visits_a", "visit_notes_a")
    side_a.nat_filter = {"member": "events_a.region_code", "operator": "set"}
    side_a.nat_range_member = "events_a.date_a"
    side_b.nat_filter = {"member": "visits_a.visit_kind", "operator": "equals", "values": ["kind_1"]}
    side_b.nat_range_member = "visits_a.visit_date"
    fx = Fx("alpha", gen_alpha, "wh_a", "alpha", (side_a, side_b), only_a_key="only_a_seg",
            only_b_key="only_b_seg", drill_key_label="seg_name", nat_key="segments_a.seg_name",
            only_a_native="only_a_seg", only_b_native="only_b_seg")
    fx.cache = dict(
        measure="view_a.measure_a", key_member="view_a.seg_name", key_expr="s.seg_name",
        agg="SUM(e.amount_a)", frm=ALPHA_E, grants=side_a.grants,
        filt_member="view_a.region_code", filt_expr="e.region_code", filt_vals=("code_1", "code_2"))
    fx._extend_doc = _alpha_extend_doc
    fx.extend_db = lambda: _alpha_extend_db(fx)

    def load(conn, n):
        conn.execute("INSERT INTO wh_a.events_a VALUES (%s, DATE '2024-07-01', 1, 1, 'code_1', %s, 1, %s)",
                     (800000 + n, 1000 + n, 800000 + n))
    fx.cache_load = load
    return fx


# ================================================================ F-beta
BETA_F = "wh_b.flows_b f LEFT JOIN wh_b.entities_b en ON en.entity_key = f.entity_key"
BETA_L = ("wh_b.flow_lines_b l JOIN wh_b.flows_b f ON f.flow_id = l.flow_id "
          "LEFT JOIN wh_b.entities_b en ON en.entity_key = f.entity_key")
BETA_G = "wh_b.ledger_b g LEFT JOIN wh_b.entities_b en ON en.entity_key = g.entity_key"
BETA_K = ("wh_b.ledger_lines_b k JOIN wh_b.ledger_b g ON g.ledger_id = k.ledger_id "
          "LEFT JOIN wh_b.entities_b en ON en.entity_key = g.entity_key")


def _beta_grants(view: str) -> dict:
    return {u: ({"member": f"{view}.entity_label", "operator": "equals", "values": [lab]},
                f"en.entity_label = '{lab}'") for u, lab in (("user_1", "entity_1"), ("user_2", "entity_2"))}


def _beta_extend_doc(doc: dict) -> None:
    doc["datasets"].append(_ds("ledger_lines_b", "wh_b", ["line_id"],
                               [("line_id", "Integer", None), ("ledger_id", "Integer", None),
                                ("line_value", "Decimal", None)], [("measure_k", "SUM(line_value)")]))
    doc["relationships"].append({"name": "ledger_to_lines", "from": "ledger_b", "to": "ledger_lines_b",
                                 "from_columns": ["ledger_id"], "to_columns": ["ledger_id"],
                                 "cardinality": "OneToMany"})
    for v in _view_ext(doc):
        if v["name"] == "view_c":
            v["datasets"].append("ledger_lines_b")
            v["measures"].append("ledger_lines_b.measure_k")


def _beta_extend_db(fx: Fx) -> None:
    """gate-only: a one-to-many child for ledger_b (so both sides have one), plus one key on each side only."""
    rnd = random.Random(4343)
    with fx.admin() as c:
        c.execute("""
          CREATE TABLE wh_b.ledger_lines_b (line_id int PRIMARY KEY, ledger_id int NOT NULL, line_value numeric(12,2) NOT NULL);
          INSERT INTO wh_b.entities_b VALUES (901, 'entity_901', 'kind_1'), (902, 'entity_902', 'kind_2');
          INSERT INTO wh_b.flows_b VALUES (900001, DATE '2024-06-10', 901, 'chan_1', 77.70, 5, 900001);
          INSERT INTO wh_b.flow_lines_b VALUES (900001, 900001, 2), (900002, 900001, 3);
          INSERT INTO wh_b.ledger_b VALUES (900001, DATE '2024-06-10', 902, 'zone_1', 55.50);""")
        rows, lid = [], 0
        for led in list(range(1, 1001)) + [900001]:
            for _ in range(rnd.randint(1, 3)):
                lid += 1
                rows.append((lid, led, round(rnd.uniform(-50, 300), 2)))
        with c.cursor() as cur:
            cur.executemany("INSERT INTO wh_b.ledger_lines_b VALUES (%s,%s,%s)", rows)
        c.execute(f"GRANT SELECT ON wh_b.ledger_lines_b TO {gen_beta.READER}")


def make_beta() -> Fx:
    side_a = Side(
        "A", "view_b",
        [Part("view_b.measure_d", "SUM(f.amount_b)", BETA_F), Part("view_b.measure_f", "SUM(l.line_units)", BETA_L)],
        "view_b.entity_key", "f.entity_key", "view_b.entity_label", "en.entity_label",
        "view_b.date_b", "f.date_b", ("2023-10-01", "2024-03-31"),
        ({"member": "view_b.channel_b", "operator": "set"}, "f.channel_b IS NOT NULL"),
        _beta_grants("view_b"), None,
        note="measure_d on flows_b (fact) and measure_f on flow_lines_b (one-to-many child); the view's default "
             "filter 'channel_b is not null' is passed as an explicit Cube filter (Cube views have no default filters)",
        opt_col="channel_b",
        naive="SELECT en.entity_label AS k, SUM(f.amount_b) AS m0 FROM wh_b.flows_b f "
              "JOIN wh_b.flow_lines_b l ON l.flow_id = f.flow_id "
              "LEFT JOIN wh_b.entities_b en ON en.entity_key = f.entity_key GROUP BY 1")
    side_b = Side(
        "B", "view_c",
        [Part("view_c.measure_g", "SUM(g.value_c)", BETA_G), Part("view_c.measure_k", "SUM(k.line_value)", BETA_K)],
        "view_c.entity_key", "g.entity_key", "view_c.entity_label", "en.entity_label",
        "view_c.date_c", "g.date_c", ("2024-02-01", "2024-09-30"),
        ({"member": "view_c.zone_b", "operator": "equals", "values": ["zone_1"]}, "g.zone_b = 'zone_1'"),
        _beta_grants("view_c"),
        ({"member": "view_c.zone_b", "operator": "notEquals", "values": ["zone_3"]},
         "g.zone_b IS DISTINCT FROM 'zone_3'"),
        note="view_c plus a GATE-ONLY child table ledger_lines_b (measure_k) so that both sides are one-to-many; "
             "deny rule of role_b: ledger_b.zone_b eq zone_3 (NULL zone kept)",
        opt_col="zone_b", opt_lit="zone_1",
        naive="SELECT en.entity_label AS k, SUM(g.value_c) AS m0 FROM wh_b.ledger_b g "
              "JOIN wh_b.ledger_lines_b k ON k.ledger_id = g.ledger_id "
              "LEFT JOIN wh_b.entities_b en ON en.entity_key = g.entity_key GROUP BY 1")
    side_b.gate_only = True      # view_c itself is in the fixture; its child table ledger_lines_b is gate-only
    side_a.tables, side_b.tables = ("flows_b", "flow_lines_b"), ("ledger_b", "ledger_lines_b")
    side_a.nat_filter = {"member": "flows_b.channel_b", "operator": "set"}
    side_a.nat_range_member = "flows_b.date_b"
    side_b.nat_filter = {"member": "ledger_b.zone_b", "operator": "equals", "values": ["zone_1"]}
    side_b.nat_range_member = "ledger_b.date_c"
    fx = Fx("beta", gen_beta, "wh_b", "beta", (side_a, side_b), only_a_key=901, only_b_key=902,
            drill_key_label="entity_key", nat_key="entities_b.entity_label",
            only_a_native="entity_901", only_b_native="entity_902")
    fx.cache = dict(
        measure="view_b.measure_d", key_member="view_b.entity_label", key_expr="en.entity_label",
        agg="SUM(f.amount_b)", frm=BETA_F, grants=side_a.grants,
        filt_member="view_b.channel_b", filt_expr="f.channel_b", filt_vals=("chan_1", "chan_2"))
    fx._extend_doc = _beta_extend_doc
    fx.extend_db = lambda: _beta_extend_db(fx)

    def load(conn, n):
        conn.execute("INSERT INTO wh_b.flows_b VALUES (%s, DATE '2024-07-01', 1, 'chan_1', %s, 1, %s)",
                     (800000 + n, 1000 + n, 800000 + n))
    fx.cache_load = load
    return fx


FIXTURES = {"alpha": make_alpha, "beta": make_beta}
