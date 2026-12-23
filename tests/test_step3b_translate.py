"""Step 3b: translator (manifest -> Cube model, IR -> Cube query), bind form, and the Cube process.
No warehouse and no Cube request here, except the start-up failure tests (they start a fake node server)."""
from __future__ import annotations

import os
from datetime import date

import pytest
import yaml

from phase_b.contracts.ir import Filter, IRv1, TimeRange
from phase_b.engine.cube import translate as t
from phase_b.engine.cube.bind import gateway_form
from phase_b.engine.cube.process import CubeProcess, CubeStartError, ENV_ALLOWLIST
from tests.fixtures import helpers as h
from tests.step3b_common import doc


def _model(name: str, dialect="postgres") -> dict:
    return yaml.safe_load(t.to_cube_model(doc(name), dialect))


def _cube(m: dict, name: str) -> dict:
    return next(c for c in m["cubes"] if c["name"] == name)


def _view(m: dict, name: str) -> dict:
    return next(v for v in m["views"] if v["name"] == name)


def _included(view: dict) -> dict[str, str]:
    return {i["alias"]: f"{c['join_path']}:{i['name']}" for c in view["cubes"] for i in c["includes"]}


# ---------------------------------------------------------------- the Cube model
def test_one_cube_per_dataset_and_views_by_join_path():
    m = _model("alpha")
    assert [c["name"] for c in m["cubes"]] == ["events_a", "segments_a", "sites_a", "event_items_a"]
    inc = _included(_view(m, "view_a"))
    assert inc["segments_a__seg_name"] == "events_a.segments_a:seg_name"
    assert inc["event_items_a__measure_c"] == "events_a.event_items_a:measure_c"
    assert inc["events_a__measure_a"] == "events_a:measure_a"


def test_a_ratio_is_a_number_measure_over_hidden_aggregates_never_resummed():
    ev = _cube(_model("alpha"), "events_a")
    ratio = next(x for x in ev["measures"] if x["name"] == "ratio_a")
    assert ratio["type"] == "number" and ratio["meta"]["additivity"] == "non_additive"
    assert "NULLIF" in ratio["sql"]
    helpers = [x for x in ev["measures"] if x["name"].startswith("agg__ratio_a__")]
    assert len(helpers) == 2 and all(x["public"] is False and x["type"] == "sum" for x in helpers)


def test_a_latest_snapshot_measure_is_translated_and_not_skipped():
    beta = doc("beta")
    assert "snap_b.measure_h" not in [m for m, _ in t.model_skipped(beta)]
    ir = IRv1(view="view_d", measures=["snap_b.measure_h"])
    query = t.ir_to_cube_query(ir, beta)
    assert "measure_h" in str(query)


def test_count_variants_keep_their_column():
    d = doc("alpha")
    ds = h.dataset(d, "events_a")
    # COUNT(DISTINCT) is never additive (owner 19 Dec 2026: additivity_contradicts_aggregate is refused)
    for name, expr, add in (("n_rows", "COUNT(*)", "additive"), ("n_site", "COUNT(site_id)", "additive"),
                            ("n_seg", "COUNT(DISTINCT seg_id)", "non_additive")):
        ds["metrics"].append({"name": name, "expression": {"sql": expr}, "datatype": "Integer",
                              "nonportable_extensions": [{"vendor_name": "CEPHEI", "data": {"additivity": add}}]})
        h.views(d)[0]["measures"].append(f"events_a.{name}")
    ev = _cube(yaml.safe_load(t.to_cube_model(d)), "events_a")
    by = {x["name"]: x for x in ev["measures"]}
    assert by["n_rows"]["type"] == "count" and "sql" not in by["n_rows"] and "filters" not in by["n_rows"]
    assert by["n_site"]["type"] == "count" and by["n_site"]["filters"] == [{"sql": '{CUBE}."site_id" IS NOT NULL'}]
    assert by["n_seg"]["type"] == "count_distinct" and by["n_seg"]["sql"] == '{CUBE}."seg_id"'


def test_rls_dimensions_are_hidden_and_in_every_view_of_the_dataset():
    d = doc("alpha")
    other = h.clone(h.views(d)[0])
    other["name"] = "view_a2"
    other["datasets"] = ["events_a", "segments_a"]
    other["measures"], other["dimensions"] = ["events_a.measure_a"], ["segments_a.seg_name"]
    other["time_dimensions"] = []
    other["ext"]["default_kpis"] = ["events_a.measure_a"]
    h.views(d).append(other)
    m = yaml.safe_load(t.to_cube_model(d))
    dim = next(x for x in _cube(m, "events_a")["dimensions"] if x["name"] == "rls__events_a__region_code")
    assert dim["public"] is False
    for v in ("view_a", "view_a2"):
        assert "rls__events_a__region_code" in _included(_view(m, v))
    assert not any(n.startswith("rls__") for c in m["cubes"] if c["name"] != "events_a"
                   for n in (x["name"] for x in c["dimensions"]))


def test_a_deny_column_also_gets_an_rls_dimension():
    m = _model("beta")
    assert any(x["name"] == "rls__ledger_b__zone_b" and x["public"] is False
               for x in _cube(m, "ledger_b")["dimensions"])
    assert "rls__ledger_b__zone_b" in _included(_view(m, "view_c"))


def test_tsql_model_quotes_with_brackets():
    m = _model("beta", "tsql")
    assert _cube(m, "flows_b")["sql_table"] == "[wh_b].[flows_b]"
    assert _cube(m, "flows_b")["joins"][0]["sql"].startswith("{CUBE}.[")


# ---------------------------------------------------------------- IR -> Cube query
def _q(**kw):
    return t.ir_to_cube_query(IRv1(view="view_a", measures=["events_a.measure_a"], **kw), doc("alpha"),
                              today=date(2025, 3, 15))


def test_members_use_the_view_and_the_dataset_prefix():
    q = _q(dimensions=["segments_a.seg_name"], time_grain="week",
           time=TimeRange(kind="relative", unit="month", n=1, anchor="completed"),
           order_by=[("events_a.measure_a", "desc")], limit=7)
    assert q["measures"] == ["view_a.events_a__measure_a"] and q["dimensions"] == ["view_a.segments_a__seg_name"]
    assert q["timeDimensions"] == [{"dimension": "view_a.events_a__date_a", "granularity": "week",
                                    "dateRange": ["2025-02-01", "2025-02-28"]}]
    assert q["order"] == [["view_a.events_a__measure_a", "desc"]] and q["limit"] == 7


@pytest.mark.parametrize("tr,expected", [
    (TimeRange(kind="absolute", start=date(2024, 1, 1), end=date(2024, 2, 1)), ("2024-01-01", "2024-01-31")),
    (TimeRange(kind="relative", unit="quarter", n=1, anchor="completed"), ("2024-10-01", "2024-12-31")),
    (TimeRange(kind="relative", unit="month", n=2, anchor="completed", offset=1), ("2024-12-01", "2025-01-31")),
    (TimeRange(kind="relative", unit="month", n=1, anchor="to_date"), ("2025-03-01", "2025-03-15")),
    (TimeRange(kind="relative", unit="day", n=7, anchor="rolling"), ("2025-03-09", "2025-03-15")),
    (TimeRange(kind="relative", unit="year", n=1, anchor="completed"), ("2024-01-01", "2024-12-31")),
])
def test_time_range_resolution(tr, expected):
    q = _q(time=tr)
    assert tuple(q["timeDimensions"][0]["dateRange"]) == expected


def test_all_time_has_no_date_range():
    assert "timeDimensions" not in _q(time=TimeRange(kind="all_time"))


def test_fiscal_quarter_uses_the_tenant_fiscal_year_start():
    b = doc("beta")                            # fiscal_month, year starts in April
    ir = IRv1(view="view_b", measures=["flows_b.measure_d"],
              time=TimeRange(kind="relative", unit="quarter", n=1, anchor="completed", calendar="fiscal"))
    q = t.ir_to_cube_query(ir, b, today=date(2025, 5, 20))
    assert q["timeDimensions"][0]["dateRange"] == ["2025-01-01", "2025-03-31"]


def test_the_view_default_time_range_and_filters_apply_and_an_overridable_one_can_be_replaced():
    b = doc("beta")
    ir = IRv1(view="view_b", measures=["flows_b.measure_d"])
    q = t.ir_to_cube_query(ir, b, today=date(2025, 5, 20))
    assert q["timeDimensions"][0]["dateRange"] == ["2025-01-01", "2025-03-31"]
    assert {"member": "view_b.flows_b__channel_b", "operator": "set"} in q["filters"]
    over = IRv1(view="view_b", measures=["flows_b.measure_d"],
                filters=[Filter(member="flows_b.channel_b", op="eq", values=["chan_1"])])
    q = t.ir_to_cube_query(over, b, today=date(2025, 5, 20))
    assert q["filters"] == [{"member": "view_b.flows_b__channel_b", "operator": "equals", "values": ["chan_1"]}]


def test_a_non_overridable_default_filter_stays_and_slice_filters_can_be_dropped():
    d = doc("alpha")
    h.views(d)[0]["ext"]["default_filters"] = [
        {"filter": {"member": "events_a.region_code", "op": "is_not_null"}, "overridable": False}]
    ir = IRv1(view="view_a", measures=["events_a.measure_a"],
              filters=[Filter(member="events_a.region_code", op="eq", values=["code_1"])])
    with_slice = t.ir_to_cube_query(ir, d)
    no_slice = t.ir_to_cube_query(ir, d, slice_filters=False)
    assert {"member": "view_a.events_a__region_code", "operator": "equals", "values": ["code_1"]} in with_slice["filters"]
    assert no_slice["filters"] == [{"member": "view_a.events_a__region_code", "operator": "set"}]


@pytest.mark.parametrize("op,values,expected", [
    ("eq", ["a"], [("equals", ["a"])]),
    ("in", ["a", "b"], [("equals", ["a", "b"])]),
    ("neq", ["a"], [("notEquals", ["a"])]),
    ("gte", [3], [("gte", ["3"])]),
    ("between", [1, 5], [("gte", ["1"]), ("lte", ["5"])]),
    ("contains", ["x"], [("contains", ["x"])]),
])
def test_filter_operators(op, values, expected):
    q = _q(filters=[Filter(member="events_a.region_code", op=op, values=values)])
    assert [(f["operator"], f.get("values")) for f in q["filters"]] == expected


def test_null_is_stripped_from_not_in_and_neq_and_exclude_adds_a_set_filter():
    for op in ("not_in", "neq"):
        f = Filter.model_construct(member="events_a.region_code", op=op, values=["a", None], null_policy=None)
        assert _q(filters=[f])["filters"] == [
            {"member": "view_a.events_a__region_code", "operator": "notEquals", "values": ["a"]}]
        f = Filter.model_construct(member="events_a.region_code", op=op, values=["a", None], null_policy="exclude")
        assert [x["operator"] for x in _q(filters=[f])["filters"]] == ["notEquals", "set"]
    only_null = Filter.model_construct(member="events_a.region_code", op="not_in", values=[None], null_policy="include")
    assert "filters" not in _q(filters=[only_null])


def test_time_member_filters_use_date_operators():
    q = _q(filters=[Filter(member="events_a.date_a", op="gte", values=[date(2024, 5, 1)])])
    assert q["filters"] == [{"member": "view_a.events_a__date_a", "operator": "afterOrOnDate", "values": ["2024-05-01"]}]


def test_unknown_member_view_or_measure_is_schema_drift():
    for kw in ({"measures": ["events_a.nope"]}, {"measures": ["events_a.measure_a"], "dimensions": ["sites_a.nope"]}):
        with pytest.raises(t.SchemaDrift):
            t.ir_to_cube_query(IRv1(view="view_a", **kw), doc("alpha"))
    with pytest.raises(t.SchemaDrift):
        t.ir_to_cube_query(IRv1(view="no_view", measures=["events_a.measure_a"]), doc("alpha"))


def test_retail_calendar_is_refused():
    d = doc("alpha")
    h.tenant(d)["calendar"]["type"] = "4-4-5"
    ir = IRv1(view="view_a", measures=["events_a.measure_a"],
              time=TimeRange(kind="relative", unit="month", n=1, anchor="completed"))
    with pytest.raises(t.UnsupportedIR):
        t.ir_to_cube_query(ir, d)


# ---------------------------------------------------------------- bind form
def test_postgres_bind_form_expands_params_in_order_and_doubles_percent_outside_placeholders():
    sql = "SELECT '$1 100%' a FROM t WHERE y = $2 AND z ILIKE '%' || $1|| '%' AND w = $2::int"
    out, params = gateway_form(sql, ["a", "b"], "postgres")
    assert out == "SELECT '$1 100%%' a FROM t WHERE y = %s AND z ILIKE '%%' || %s|| '%%' AND w = %s::int"
    assert params == ["b", "a", "b"]


def test_tsql_bind_form():
    out, params = gateway_form("SELECT '@_1' a FROM t WHERE y = @_2 AND z = @_1", ["a", "b"], "tsql")
    assert out == "SELECT '@_1' a FROM t WHERE y = ? AND z = ?" and params == ["b", "a"]


def test_no_placeholders_gives_an_empty_list():
    assert gateway_form("SELECT 1 a", [], "postgres") == ("SELECT 1 a", [])


# ---------------------------------------------------------------- the process
def test_child_environment_is_an_allowlist_without_any_admin_dsn(monkeypatch, fixture_alpha):
    from phase_b import config

    monkeypatch.setenv("PHASE_B_CANARY_SECRET", "canary")
    with CubeProcess(fixture_alpha) as p:
        env = p.child_env()
        assert set(env) <= set(ENV_ALLOWLIST) | {k for k in env if k.startswith("CEPHEI_") or k in ("CUBEJS_LOG_LEVEL", "CUBEJS_DB_QUERY_LIMIT")}
        assert "STORE_DSN" not in env and "PHASE_B_CANARY_SECRET" not in env
        assert config.ADMIN_DSN not in env.values()
        from psycopg.conninfo import conninfo_to_dict
        admin = conninfo_to_dict(config.ADMIN_DSN)
        assert admin["user"] != env["CEPHEI_PG_USER"] and admin.get("password") != env["CEPHEI_PG_PASSWORD"]
        assert env["CEPHEI_POOL_SIZE"] == "3"
        assert "os.environ" not in p.node_log()


def _fake_server(tmp_path, body: str):
    (tmp_path / "server.js").write_text(body, encoding="utf-8")
    return tmp_path


def test_a_node_process_that_never_gets_ready_is_stopped_by_its_pid(tmp_path):
    srv = _fake_server(tmp_path, "setInterval(() => {}, 1000);")
    p = CubeProcess(engine="mssql", server_dir=srv, ready_timeout=2)
    with pytest.raises(CubeStartError, match="not ready"):
        p.start()
    assert p.pid is not None and p.proc.poll() is not None      # the child is gone
    assert p._tmp is None                                       # its temp dir is removed


def test_a_node_process_that_exits_at_start_up_reports_the_log_and_leaves_nothing(tmp_path):
    srv = _fake_server(tmp_path, "console.log('boom-marker'); process.exit(1);")
    p = CubeProcess(engine="mssql", server_dir=srv, ready_timeout=10)
    with pytest.raises(CubeStartError, match="boom-marker"):
        p.start()
    assert p.proc.poll() is not None


def test_stop_ends_only_its_own_pid_and_is_idempotent(fixture_alpha):
    p = CubeProcess(fixture_alpha).start()
    pid = p.pid
    assert p.proc.poll() is None
    p.stop()
    assert p.proc.poll() is not None
    p.stop()
    assert pid == p.pid


# ---------------------------------------------------------------- review fixes
def test_rls_refusal_checks_its_code_without_assert():
    from phase_b.engine.rls import RlsRefusal

    with pytest.raises(ValueError):
        RlsRefusal("bogus")
    assert RlsRefusal("zero_roles").code == "zero_roles"


def _lan_address() -> str | None:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))             # no packet is sent; this only picks the outgoing interface
            ip = s.getsockname()[0]
        except OSError:
            return None
    return None if ip.startswith("127.") else ip


def test_the_cube_server_listens_on_loopback_only(fixture_alpha):
    import json
    import socket

    with CubeProcess(fixture_alpha) as p:
        line = next(x for x in p.node_log().splitlines() if x.startswith("CEPHEI_SETTINGS "))
        assert json.loads(line[len("CEPHEI_SETTINGS "):])["host"] == "127.0.0.1"
        with socket.create_connection(("127.0.0.1", p.port), timeout=3):
            pass
        lan = _lan_address()
        if lan is None:
            pytest.skip("no non-loopback address on this machine")
        with pytest.raises(OSError):
            socket.create_connection((lan, p.port), timeout=3).close()
