"""Step 1 tests (spec 4.4, 4.5, 14.1): Ossie validation, loader refusals and checks, runner,
publish. Every model test runs on both synthetic fixtures (fx). Synthetic names only."""
from __future__ import annotations

import psycopg
import pytest

from phase_b.db import connect
from phase_b.s1.errors import LoaderRefusal, ReadOnlyViolation
from phase_b.s1.loader import load
from phase_b.s1.ossie import OssieInvalid, validate_ossie
from phase_b.s1.publish import publish
from phase_b.s1.runner import LoaderBudgetExceeded, ReadOnlyRunner
from tests.fixtures import helpers as h


# ---------- helpers ----------
def _doc(fx) -> dict:
    return h.clone(h.read_doc(fx.model))


def _runner(fx, budget: int = 500) -> ReadOnlyRunner:
    return ReadOnlyRunner(fx.dsn, budget=budget)


def _scalar(fx, sql: str):
    with psycopg.connect(fx.dsn) as conn:
        return conn.execute(sql).fetchone()[0]


def _refusal(fx, doc: dict, code: str, budget: int = 500) -> LoaderRefusal:
    with pytest.raises(LoaderRefusal) as exc:
        load(doc, _runner(fx, budget))
    assert exc.value.code == code
    return exc.value


def _first_role(doc: dict) -> dict:
    return h.tenant(doc)["roles"][0]


def _grant(doc: dict, parts: list[str], column: str, **over) -> dict:
    g = {"role": _first_role(doc)["name"], "dataset": {"parts": parts}, "column": column,
         "op": "in", "value_source": "literal", "values": ["value_1"]}
    g.update(over)
    return g


def _governed(report) -> set[str]:
    return {d["name"] for d in report.model["datasets"]
            if h.ext_data(d).get("row_policy_governed", False)}


# ---------- Ossie validation (spec 4.1) ----------
def test_valid_fixture_documents_pass_ossie_validation(fx):
    validate_ossie(_doc(fx))


@pytest.mark.parametrize("version", ["0.2.0", "0.3.0", "0.3.0.dev1", "1.0.0", ""])
def test_other_ossie_version_is_refused(fx, version):
    doc = _doc(fx)
    doc["version"] = version
    with pytest.raises(OssieInvalid) as exc:
        validate_ossie(doc)
    assert exc.value.code == "ossie_version_mismatch"


def test_other_ossie_version_is_refused_by_the_loader(fx):
    doc = _doc(fx)
    doc["version"] = "0.2.0"
    with pytest.raises(OssieInvalid) as exc:
        load(doc, _runner(fx))
    assert exc.value.code == "ossie_version_mismatch"


def _drop_datasets(d): del d["datasets"]
def _unknown_top_key(d): d["views"] = []          # Ossie has no top-level views
def _metric_without_expression(d):
    ds = next(x for x in d["datasets"] if x.get("metrics"))
    del ds["metrics"][0]["expression"]
def _bad_vendor_entry(d): d["nonportable_extensions"].append({"vendor_name": "CEPHEI"})  # no data
def _bad_datatype(d): d["datasets"][0]["fields"][0]["datatype"] = "Varchar"


@pytest.mark.parametrize("mutate", [
    _drop_datasets, _unknown_top_key, _metric_without_expression, _bad_vendor_entry,
    _bad_datatype,
])
def test_schema_invalid_document_is_refused(fx, mutate):
    doc = _doc(fx)
    mutate(doc)
    with pytest.raises(OssieInvalid) as exc:
        validate_ossie(doc)
    assert exc.value.code == "ossie_schema_invalid"


# ---------- clean load (spec 4.5) ----------
def test_fixture_model_loads_cleanly(fx):
    report = load(fx.model, _runner(fx))
    assert report.model["name"].startswith("model_")
    assert report.items, "the report lists every check"
    assert {i.status for i in report.items} == {"ok"}
    assert all(i.name and i.evidence for i in report.items)
    for ds in report.model["datasets"]:
        assert any(ds["name"] in i.name for i in report.items), ds["name"]


def test_loader_accepts_a_path_or_a_dict(fx):
    by_path = load(fx.model, _runner(fx))
    by_doc = load(_doc(fx), _runner(fx))
    assert [i.name for i in by_path.items] == [i.name for i in by_doc.items]


def test_loader_does_not_change_the_input_document(fx):
    doc = _doc(fx)
    before = h.clone(doc)
    load(doc, _runner(fx))
    assert doc == before


# ---------- grain keys (checks 1-2) ----------
def test_dataset_with_measure_and_no_grain_keys_is_refused(fx):
    doc = _doc(fx)
    h.ext_data(h.dataset(doc, fx.meta["fact"]))["grain_keys"] = []
    _refusal(fx, doc, "grain_keys_required")


def test_dataset_with_measure_and_grain_keys_omitted_is_refused(fx):
    doc = _doc(fx)
    del h.ext_data(h.dataset(doc, fx.meta["fact"]))["grain_keys"]
    _refusal(fx, doc, "grain_keys_required")


# ---------- duplicated facts (Ossie vs CEPHEI) ----------
def test_dataset_ident_that_disagrees_with_ossie_source_is_refused(fx):
    doc = _doc(fx)
    h.ext_data(h.dataset(doc, fx.meta["fact"]))["ident"] = {"parts": ["other_schema", "other_t"]}
    err = _refusal(fx, doc, "ident_mismatch")
    assert fx.meta["fact"] in str(err.detail)


@pytest.mark.parametrize("higher, direction", [(True, "lower_is_better"),
                                               (False, "higher_is_better"),
                                               (True, "neutral")])
def test_higher_is_better_that_disagrees_with_ossie_direction_is_refused(fx, higher, direction):
    doc = _doc(fx)
    m = h.metric(doc, fx.meta["fact"], fx.meta["measure"])
    h.ext_data(m)["higher_is_better"] = higher
    m["extended_metadata"] = {"desired_direction": direction}
    _refusal(fx, doc, "direction_mismatch")


def test_agreeing_direction_is_accepted(fx):
    doc = _doc(fx)
    m = h.metric(doc, fx.meta["fact"], fx.meta["measure"])
    h.ext_data(m)["higher_is_better"] = False
    m["extended_metadata"] = {"desired_direction": "lower_is_better"}
    load(doc, _runner(fx))


def test_dataset_without_measure_may_have_no_grain_keys(fx):
    doc = _doc(fx)
    dim_ds = next(d for d in doc["datasets"] if not d.get("metrics"))
    h.ext_data(dim_ds)["grain_keys"] = []
    load(doc, _runner(fx))


def _expected_duplicates(fx, table: str, cols: list[str]) -> int:
    """Independent of the loader: surplus rows in every key group that repeats."""
    return _scalar(
        fx,
        f"SELECT COALESCE(sum(c - 1), 0) FROM (SELECT count(*) AS c FROM {table} "
        f"GROUP BY {', '.join(cols)} HAVING count(*) > 1) g",
    )


def test_non_unique_grain_keys_are_refused_with_the_duplicate_count(fx):
    cols = fx.meta["nonunique_cols"]
    doc = _doc(fx)
    ds = h.dataset(doc, fx.meta["fact"])
    del ds["primary_key"]          # so that only the uniqueness check is under test
    h.ext_data(ds)["grain_keys"] = cols
    expected = _expected_duplicates(fx, fx.meta["fact_table"], cols)
    assert expected > 0
    err = _refusal(fx, doc, "grain_keys_not_unique")
    assert err.detail["duplicates"] == expected


def test_composite_grain_keys_unique_and_non_unique(fx):
    ds_name, cols = fx.meta["composite"]
    doc = _doc(fx)
    ds = h.dataset(doc, ds_name)
    del ds["primary_key"]
    h.ext_data(ds)["grain_keys"] = cols
    load(doc, _runner(fx))
    bad = fx.meta["nonunique_composite"]
    h.ext_data(ds)["grain_keys"] = bad
    expected = _expected_duplicates(fx, fx.meta["composite_table"], bad)
    assert expected > 0
    assert _refusal(fx, doc, "grain_keys_not_unique").detail["duplicates"] == expected


def test_grain_keys_that_differ_from_the_ossie_primary_key_are_refused(fx):
    doc = _doc(fx)
    ds = h.dataset(doc, fx.meta["fact"])
    h.ext_data(ds)["grain_keys"] = fx.meta["nonunique_cols"]       # primary_key stays
    _refusal(fx, doc, "grain_key_mismatch")


def test_unknown_grain_key_is_member_not_found(fx):
    doc = _doc(fx)
    ds = h.dataset(doc, fx.meta["fact"])
    del ds["primary_key"]
    h.ext_data(ds)["grain_keys"] = ["no_such_key"]
    _refusal(fx, doc, "member_not_found")


# ---------- deferred features (spec 4.4) ----------
def _calendar(kind):
    def mutate(d, fx):
        h.tenant(d)["calendar"]["type"] = kind
    return mutate


def _k_anon(d, fx): h.tenant(d)["min_group_size"] = 5
def _pii_mask(d, fx): h.dim_ext(d, *fx.meta["pii_dim"])["pii"] = "mask"
def _max_bytes(d, fx): h.tenant(d)["warehouse_policy"]["max_bytes_scanned"] = 1_000_000
def _entitlement(d, fx):
    h.tenant(d)["row_grants"].append(_grant(
        d, fx.meta["fact_table"].split("."), fx.meta["grain_col"],
        value_source="entitlement_table", values=[],
        entitlement={"parts": fx.meta["extra_table"]}))
def _column_mask(d, fx): _first_role(d)["column_masks"] = [fx.meta["dimension_member"]]
def _semi(rule):
    def mutate(d, fx):
        ext = h.ext_data(h.metric(d, fx.meta["fact"], fx.meta["measure"]))
        ext["additivity"] = "semi_additive"
        ext["semi_additive_rule"] = rule
    return mutate


@pytest.mark.parametrize("code, mutate, field_name", [
    ("deferred_feature:retail_calendar", _calendar("4-4-5"), "calendar"),
    ("deferred_feature:retail_calendar", _calendar("4-5-4"), "calendar"),
    ("deferred_feature:retail_calendar", _calendar("5-4-4"), "calendar"),
    ("deferred_feature:k_anonymity", _k_anon, "min_group_size"),
    ("deferred_feature:pii_mask", _pii_mask, "pii"),
    ("deferred_feature:max_bytes_scanned", _max_bytes, "max_bytes_scanned"),
    ("deferred_feature:entitlement_rls", _entitlement, "entitlement"),
    ("deferred_feature:column_mask", _column_mask, "column_masks"),
    ("deferred_feature:semi_additive_first", _semi("first"), "semi_additive_rule"),
    ("deferred_feature:semi_additive_avg", _semi("avg"), "semi_additive_rule"),
])
def test_deferred_feature_is_refused_with_the_field_name(fx, code, mutate, field_name):
    doc = _doc(fx)
    mutate(doc, fx)
    err = _refusal(fx, doc, code)
    assert field_name in str(err.detail)


@pytest.mark.parametrize("rule", ["last", "latest_snapshot"])
def test_built_semi_additive_rules_are_accepted(fx, rule):
    doc = _doc(fx)
    _semi(rule)(doc, fx)
    load(doc, _runner(fx))


# ---------- joins (check 3) ----------
def test_join_with_low_value_overlap_is_refused_with_the_measured_overlap(fx):
    f_ds, f_col, t_ds, t_col = fx.meta["bad_overlap"]
    doc = _doc(fx)
    doc["relationships"].append({
        "name": "bad_overlap_rel", "from": f_ds, "to": t_ds,
        "from_columns": [f_col], "to_columns": [t_col], "cardinality": "ManyToOne"})
    err = _refusal(fx, doc, "join_check_failed")
    assert err.detail["overlap"] == 0.0


def test_join_with_fan_out_on_the_one_side_is_refused_with_the_duplicate_count(fx):
    f_ds, f_col, t_ds, t_col, t_table = fx.meta["fan_out"]
    doc = _doc(fx)
    doc["relationships"].append({
        "name": "fan_out_rel", "from": f_ds, "to": t_ds,
        "from_columns": [f_col], "to_columns": [t_col], "cardinality": "ManyToOne"})
    expected = _scalar(fx, f"SELECT count(*) - count(DISTINCT {t_col}) FROM {t_table}")
    assert expected > 0
    err = _refusal(fx, doc, "join_check_failed")
    assert err.detail["duplicates"] == expected


# ---------- measures and members (checks 1, 4) ----------
def test_measure_whose_sql_fails_is_refused_with_the_error(fx):
    doc = _doc(fx)
    h.metric(doc, fx.meta["fact"], fx.meta["measure"])["expression"]["sql"] = \
        "SUM(missing_col_x)"
    err = _refusal(fx, doc, "measure_check_failed")
    assert "missing_col_x" in str(err.detail)


def test_member_that_is_not_a_real_column_is_refused(fx):
    ds_name, f_name = fx.meta["dimension_member"].split(".")
    doc = _doc(fx)
    h.field(doc, ds_name, f_name)["expression"]["sql"] = "missing_col_y"
    err = _refusal(fx, doc, "member_not_found")
    assert fx.meta["dimension_member"] in str(err.detail) or f_name in str(err.detail)


# ---------- shared dimensions (check 5) ----------
def _two_views_with_mixed_shared_dimension(fx):
    doc = _doc(fx)
    int_ds, int_f = fx.meta["int_dim"]
    txt_ds, txt_f = fx.meta["text_dim"]
    h.dim_ext(doc, int_ds, int_f)["shared_dimension_id"] = "dim_mixed"
    h.dim_ext(doc, txt_ds, txt_f)["shared_dimension_id"] = "dim_mixed"
    first = h.views(doc)[0]
    first["dimensions"] = [m for m in first["dimensions"] if m != f"{txt_ds}.{txt_f}"]
    if f"{int_ds}.{int_f}" not in first["dimensions"]:
        first["dimensions"].append(f"{int_ds}.{int_f}")
    second = h.clone(first)
    second["name"] = first["name"] + "_x"
    second["dimensions"] = [f"{txt_ds}.{txt_f}"]
    h.views(doc).append(second)
    return doc


def test_shared_dimension_id_with_different_types_is_refused(fx):
    err = _refusal(fx, _two_views_with_mixed_shared_dimension(fx),
                   "shared_dimension_type_mismatch")
    assert "dim_mixed" in str(err.detail)


def test_shared_dimension_id_with_the_same_type_category_is_accepted(fx):
    doc = _two_views_with_mixed_shared_dimension(fx)
    txt_ds, txt_f = fx.meta["text_dim"]
    h.dim_ext(doc, txt_ds, txt_f).pop("shared_dimension_id")      # only one member left
    load(doc, _runner(fx))


def test_shared_dimension_not_used_in_any_view_is_not_evaluated(fx):
    doc = _two_views_with_mixed_shared_dimension(fx)
    h.views(doc).pop()                                              # no view uses the text member
    txt_ds, txt_f = fx.meta["text_dim"]
    for v in h.views(doc):
        assert f"{txt_ds}.{txt_f}" not in v["dimensions"]
    load(doc, _runner(fx))


# ---------- default KPIs (check 8) ----------
def test_default_kpi_that_is_not_a_measure_is_refused(fx):
    doc = _doc(fx)
    view = next(v for v in h.views(doc) if v["name"] == fx.meta["view"])
    view["ext"]["default_kpis"] = [fx.meta["dimension_member"]]
    _refusal(fx, doc, "default_kpi_not_a_measure")


def test_default_kpi_must_be_a_measure_of_its_own_view(fx):
    doc = _doc(fx)
    view = next(v for v in h.views(doc) if v["name"] == fx.meta["view"])
    view["measures"] = []        # the KPI is a real measure, but not of this view
    view["ext"]["default_kpis"] = [f"{fx.meta['fact']}.{fx.meta['measure']}"]
    _refusal(fx, doc, "default_kpi_not_a_measure")


# ---------- row_policy_governed (check 7) ----------
def test_row_policy_governed_is_derived_in_the_fixture_models(fx):
    assert _governed(load(fx.model, _runner(fx))) == {fx.meta["governed"]}


def test_row_policy_governed_from_row_grants_only(fx):
    doc = _doc(fx)
    for role in h.tenant(doc)["roles"]:
        role["deny_rules"] = []
    h.tenant(doc)["row_grants"] = [
        _grant(doc, fx.meta["fact_table"].split("."), fx.meta["grain_col"], op="gte",
               values=["0"])]
    assert _governed(load(doc, _runner(fx))) == {fx.meta["fact"]}


def test_row_policy_governed_from_deny_rules_only(fx):
    doc = _doc(fx)
    h.tenant(doc)["row_grants"] = []
    for role in h.tenant(doc)["roles"]:
        role["deny_rules"] = []
    _first_role(doc)["deny_rules"] = [
        _grant(doc, fx.meta["extra_table"], fx.meta["extra_col"], values=["value_1"])]
    assert _governed(load(doc, _runner(fx))) == {fx.meta["extra_table"][-1]}


def test_row_policy_governed_from_both_grants_and_deny_rules(fx):
    doc = _doc(fx)
    h.tenant(doc)["row_grants"] = [
        _grant(doc, fx.meta["fact_table"].split("."), fx.meta["grain_col"], op="gte",
               values=["0"])]
    for role in h.tenant(doc)["roles"]:
        role["deny_rules"] = []
    _first_role(doc)["deny_rules"] = [
        _grant(doc, fx.meta["extra_table"], fx.meta["extra_col"], values=["value_1"])]
    assert _governed(load(doc, _runner(fx))) == {fx.meta["fact"], fx.meta["extra_table"][-1]}


# ---------- budget and sampling ----------
def _published(admin_conn, tenant_id: str) -> int:
    return admin_conn.execute(
        "SELECT count(*) FROM phase_b.model_versions WHERE tenant_id = %s", (tenant_id,)
    ).fetchone()[0]


def _load_then_publish(fx, doc, runner, app_conn, tenant) -> list:
    """What the owner flow does. Returns the list of publish calls (the spy)."""
    calls: list = []
    report = load(doc, runner)
    calls.append(publish(app_conn, tenant, report))
    return calls


def test_runner_budget_exceeded_stops_the_loader_and_nothing_is_published(fx, app_conn,
                                                                         admin_conn):
    tenant = f"tenant_budget_{fx.name}"
    calls: list = []
    try:
        with pytest.raises(LoaderRefusal) as exc:
            calls = _load_then_publish(fx, h.read_doc(fx.model),
                                       _runner(fx, budget=1), app_conn, tenant)
        assert exc.value.code == "loader_budget_exceeded"
        assert calls == [], "publish was never reached"
        assert _published(admin_conn, tenant) == 0
    finally:
        app_conn.rollback()
        admin_conn.execute("DELETE FROM phase_b.model_versions WHERE tenant_id = %s", (tenant,))


def test_model_loader_query_budget_is_enforced(fx, app_conn, admin_conn):
    tenant = f"tenant_budget2_{fx.name}"
    doc = _doc(fx)
    h.tenant(doc)["warehouse_policy"]["loader_query_budget"] = 1
    runner = _runner(fx, budget=500)
    calls: list = []
    try:
        with pytest.raises(LoaderRefusal) as exc:
            calls = _load_then_publish(fx, doc, runner, app_conn, tenant)
        assert exc.value.code == "loader_budget_exceeded"
        assert calls == [], "publish was never reached"
        assert runner.budget == 500, "the loader does not change the runner"
        assert _published(admin_conn, tenant) == 0
    finally:
        app_conn.rollback()
        admin_conn.execute("DELETE FROM phase_b.model_versions WHERE tenant_id = %s", (tenant,))


def test_a_sufficient_budget_reaches_publish(fx, app_conn, admin_conn):
    tenant = f"tenant_budget3_{fx.name}"
    try:
        assert _load_then_publish(fx, _doc(fx), _runner(fx, budget=500), app_conn, tenant) == [1]
    finally:
        app_conn.rollback()
        admin_conn.execute("DELETE FROM phase_b.model_versions WHERE tenant_id = %s", (tenant,))


def test_loader_sampling_marks_items_skipped_unverified_and_lists_them(fx):
    doc = _doc(fx)
    h.tenant(doc)["warehouse_policy"]["loader_sampling"] = True
    report = load(doc, _runner(fx))
    skipped = [i for i in report.items if i.status == "skipped_unverified"]
    assert skipped, "sampled checks must be listed"
    assert {i.status for i in report.items} <= {"ok", "skipped_unverified"}
    assert all(i.evidence for i in skipped)
    assert len({i.name for i in report.items}) == len(report.items)


def test_loader_sampling_applies_the_limit_in_the_executed_sql(fx):
    from phase_b.config import LIMITS

    doc = _doc(fx)
    h.tenant(doc)["warehouse_policy"]["loader_sampling"] = True
    runner = _runner(fx)
    load(doc, runner)
    sampled = [q for q in runner.log if f"LIMIT {LIMITS.loader_sample_rows}" in q]
    assert sampled, "sampled checks must read at most loader_sample_rows rows"
    assert all("MATERIALIZED" in q for q in sampled if "DISTINCT" in q and "count(*) -" in q)
    full = _runner(fx)
    load(fx.model, full)
    assert not [q for q in full.log if f"LIMIT {LIMITS.loader_sample_rows}" in q]


# ---------- ReadOnlyRunner ----------
def _rows(fx) -> int:
    return _scalar(fx, f"SELECT count(*) FROM {fx.meta['fact_table']}")


def test_runner_runs_a_select_and_counts_statements(fx):
    runner = _runner(fx)
    rows = runner.run(f"SELECT count(*) FROM {fx.meta['fact_table']}")
    assert isinstance(rows, list) and rows[0][0] == _rows(fx)
    assert runner.run("SELECT %s::int", (7,)) == [(7,)]
    assert runner.statements == 2


def test_runner_refuses_statements_that_are_not_select(fx):
    t = fx.meta["fact_table"]
    col = fx.meta["grain_col"]
    before = _rows(fx)
    runner = _runner(fx)
    bad = [
        f"INSERT INTO {t} ({col}) VALUES (999999)",
        f"UPDATE {t} SET {col} = {col}",
        f"DELETE FROM {t}",
        f"TRUNCATE {t}",
        f"DROP TABLE {t}",
        "CREATE TABLE refused_t (x int)",
        f"ALTER TABLE {t} ADD COLUMN refused_c int",
        f"WITH gone AS (DELETE FROM {t} RETURNING 1) SELECT count(*) FROM gone",
        f"SELECT * INTO refused_copy FROM {t}",
    ]
    for sql in bad:
        with pytest.raises(ReadOnlyViolation):
            runner.run(sql)
    assert _rows(fx) == before


def test_runner_refuses_multi_statement_sql(fx):
    t = fx.meta["fact_table"]
    before = _rows(fx)
    runner = _runner(fx)
    for sql in ("SELECT 1; SELECT 2", f"SELECT 1; DELETE FROM {t}", f"SELECT 1; DROP TABLE {t};"):
        with pytest.raises(ReadOnlyViolation):
            runner.run(sql)
    assert _rows(fx) == before


def test_runner_budget_exceeded_raises_loader_budget_exceeded(fx):
    runner = _runner(fx, budget=2)
    runner.run("SELECT 1")
    runner.run("SELECT 1")
    with pytest.raises(LoaderBudgetExceeded) as exc:
        runner.run("SELECT 1")
    assert exc.value.code == "loader_budget_exceeded"


# ---------- publish (immutable versions, RLS) ----------
def test_fixture_models_publish_as_version_1_then_2_and_stay_immutable(fx, app_conn,
                                                                       admin_conn):
    tenant = f"tenant_{fx.name}"
    other = f"tenant_other_{fx.name}"
    try:
        report = load(fx.model, _runner(fx))
        assert publish(app_conn, tenant, report) == 1
        with connect.tenant_scope(app_conn, tenant):
            v1_before = app_conn.execute(
                "SELECT manifest, published_at FROM phase_b.model_versions WHERE version = 1"
            ).fetchone()
        assert v1_before[0], "the manifest is stored"

        assert publish(app_conn, tenant, load(fx.model, _runner(fx))) == 2
        with connect.tenant_scope(app_conn, tenant):
            rows = app_conn.execute(
                "SELECT version, manifest, published_at FROM phase_b.model_versions "
                "ORDER BY version"
            ).fetchall()
        assert [r[0] for r in rows] == [1, 2]
        assert (rows[0][1], rows[0][2]) == v1_before          # version 1 is unchanged

        with connect.tenant_scope(app_conn, other):             # another tenant sees nothing
            assert app_conn.execute("SELECT * FROM phase_b.model_versions").fetchall() == []
        assert publish(app_conn, other, report) == 1             # numbering is per tenant
    finally:
        app_conn.rollback()
        admin_conn.execute(
            "DELETE FROM phase_b.model_versions WHERE tenant_id IN (%s, %s)", (tenant, other))


# ---------- unknown keys are refused, never ignored (B1) ----------
def _typo_role(d, fx): _first_role(d)["deny_rule"] = []
def _typo_dataset(d, fx): h.ext_data(h.dataset(d, fx.meta["fact"]))["grain_key"] = ["x"]
def _typo_tenant(d, fx): h.tenant(d)["min_group_sise"] = 5
def _typo_dimension(d, fx): h.dim_ext(d, *fx.meta["text_dim"])["pi"] = "mask"
def _typo_measure(d, fx): h.ext_data(h.metric(d, fx.meta["fact"], fx.meta["measure"]))["unitt"] = "x"
def _typo_view(d, fx): h.views(d)[0]["ext"]["default_kpi"] = []
def _typo_field_wrapper(d, fx): h.ext_data(h.field(d, *fx.meta["text_dim"]))["dimensions"] = {}
def _typo_model_wrapper(d, fx): h.ext_data(d)["tenants"] = {}


@pytest.mark.parametrize("mutate, bad_key", [
    (_typo_role, "deny_rule"), (_typo_dataset, "grain_key"), (_typo_tenant, "min_group_sise"),
    (_typo_dimension, "pi"), (_typo_measure, "unitt"), (_typo_view, "default_kpi"),
    (_typo_field_wrapper, "dimensions"), (_typo_model_wrapper, "tenants"),
])
def test_unknown_cephei_key_is_refused_with_the_key_in_the_detail(fx, mutate, bad_key):
    doc = _doc(fx)
    mutate(doc, fx)
    err = _refusal(fx, doc, "cephei_ext_invalid")
    assert bad_key in str(err.detail)


def test_missing_cephei_extension_is_refused(fx):
    doc = _doc(fx)
    h.dataset(doc, fx.meta["fact"])["nonportable_extensions"] = []
    _refusal(fx, doc, "cephei_ext_missing")
    doc = _doc(fx)
    doc["nonportable_extensions"] = []
    _refusal(fx, doc, "cephei_ext_missing")


@pytest.mark.parametrize("key", ["tenant", "views"])
def test_model_extension_without_tenant_or_views_is_refused(fx, key):
    doc = _doc(fx)
    del h.ext_data(doc)[key]
    _refusal(fx, doc, "cephei_ext_invalid")


def test_two_cephei_entries_on_one_entity_are_refused(fx):
    doc = _doc(fx)
    ds = h.dataset(doc, fx.meta["fact"])
    ds["nonportable_extensions"].append(h.clone(ds["nonportable_extensions"][0]))
    _refusal(fx, doc, "cephei_ext_invalid")


# ---------- document shape ----------
def test_expression_without_sql_is_refused(fx):
    doc = _doc(fx)
    f = h.field(doc, *fx.meta["text_dim"])
    f["expression"] = {"nonportable_dialects": [{"dialect": "d_x", "expression": "x"}]}
    _refusal(fx, doc, "expression_sql_missing")
    doc = _doc(fx)
    h.metric(doc, fx.meta["fact"], fx.meta["measure"])["expression"] = {
        "nonportable_dialects": [{"dialect": "d_x", "expression": "SUM(1)"}]}
    _refusal(fx, doc, "expression_sql_missing")


def test_plain_string_source_is_refused(fx):
    doc = _doc(fx)
    h.dataset(doc, fx.meta["fact"])["source"] = "some_table_name"
    _refusal(fx, doc, "string_source_not_supported")


def _dup_dataset(d, fx): d["datasets"].append(h.clone(h.dataset(d, fx.meta["fact"])))
def _dup_field(d, fx):
    ds = h.dataset(d, fx.meta["fact"]); ds["fields"].append(h.clone(ds["fields"][0]))
def _dup_metric(d, fx):
    ds = h.dataset(d, fx.meta["fact"]); ds["metrics"].append(h.clone(ds["metrics"][0]))
def _dup_field_metric(d, fx):
    ds = h.dataset(d, fx.meta["fact"]); ds["metrics"][0]["name"] = ds["fields"][0]["name"]
def _dup_relationship(d, fx): d["relationships"].append(h.clone(d["relationships"][0]))


@pytest.mark.parametrize("mutate", [_dup_dataset, _dup_field, _dup_metric, _dup_field_metric,
                                    _dup_relationship])
def test_duplicate_names_are_refused(fx, mutate):
    doc = _doc(fx)
    mutate(doc, fx)
    _refusal(fx, doc, "duplicate_name")


# ---------- reference checks: fail closed (should-fix 2) ----------
def _rel_dataset(d, fx): d["relationships"][0]["to"] = "no_such_ds"
def _rel_column(d, fx): d["relationships"][0]["from_columns"] = ["no_such_col"]
def _view_member(d, fx): h.views(d)[0]["dimensions"].append("no_ds.no_f")
def _view_foreign(d, fx):
    v = next(x for x in h.views(d) if x["name"] == fx.meta["view"])
    v["datasets"] = [x for x in v["datasets"] if x != fx.meta["fact"]]
def _view_dataset(d, fx): h.views(d)[0]["datasets"].append("no_such_ds")
def _grant_role(d, fx):
    h.tenant(d)["row_grants"].append(_grant(
        d, fx.meta["fact_table"].split("."), fx.meta["grain_col"], role="no_such_role"))
def _grant_column(d, fx):
    h.tenant(d)["row_grants"].append(_grant(d, fx.meta["fact_table"].split("."), "no_col"))
def _grant_dataset(d, fx):
    h.tenant(d)["row_grants"].append(_grant(d, ["no_schema", "no_table"], "c"))
def _column_block(d, fx): _first_role(d)["column_blocks"] = ["no_ds.no_f"]
def _allowed_view(d, fx): _first_role(d)["allowed_views"] = ["no_view"]
def _default_view(d, fx): h.tenant(d)["default_view"] = "no_view"
def _default_time(d, fx): h.views(d)[0]["ext"]["default_time_dim"] = "no_ds.no_f"
def _alt_time(d, fx): h.views(d)[0]["ext"]["alternate_time_dims"] = ["no_ds.no_f"]
def _drivers(d, fx): h.ext_data(h.metric(d, fx.meta["fact"], fx.meta["measure"]))["drivers"] = ["no_ds.no_m"]
def _benchmarks(d, fx): h.ext_data(h.metric(d, fx.meta["fact"], fx.meta["measure"]))["benchmarks"] = ["no_ds.no_m"]
def _ratio(d, fx): h.ext_data(h.metric(d, fx.meta["fact"], fx.meta["measure"]))["ratio"] = ["no_m1", "no_m2"]
def _freshness(d, fx): h.ext_data(h.dataset(d, fx.meta["fact"]))["freshness_column"] = "no_col"


@pytest.mark.parametrize("mutate", [
    _rel_dataset, _rel_column, _view_member, _view_foreign, _view_dataset, _grant_role,
    _grant_column, _grant_dataset, _column_block, _allowed_view, _default_view, _default_time,
    _alt_time, _drivers, _benchmarks, _ratio, _freshness,
])
def test_unresolved_reference_is_member_not_found_with_a_detail(fx, mutate):
    doc = _doc(fx)
    mutate(doc, fx)
    err = _refusal(fx, doc, "member_not_found")
    assert err.detail, "the detail names what was not found"


def test_default_time_dim_must_belong_to_the_view(fx):
    doc = _doc(fx)
    view = next(v for v in h.views(doc) if v["name"] == fx.meta["view"])
    view["time_dimensions"] = []          # the default time dimension is no longer in the view
    _refusal(fx, doc, "member_not_found")


# ---------- joins: cardinalities, composite keys, key types ----------
def _rel(name, f_ds, f_cols, t_ds, t_cols, card):
    return {"name": name, "from": f_ds, "to": t_ds, "from_columns": f_cols,
            "to_columns": t_cols, "cardinality": card}


def test_one_to_one_join_on_unique_keys_loads(fx):
    ds, col = fx.meta["one_to_one"]
    doc = _doc(fx)
    doc["relationships"].append(_rel("self_one_to_one", ds, [col], ds, [col], "OneToOne"))
    report = load(doc, _runner(fx))
    assert any(i.name == "join:self_one_to_one" for i in report.items)


def test_one_to_one_join_with_a_repeating_key_is_refused_with_the_count(fx):
    f_ds, f_col = fx.meta["int_dim"]
    doc = _doc(fx)
    # int_dim of the fact repeats; the one-to-one claim is false on that side
    doc["relationships"].append(_rel("bad_one_to_one", f_ds, [f_col], f_ds, [f_col], "OneToOne"))
    expected = _scalar(
        fx, f"SELECT count(*) - count(DISTINCT {f_col}) FROM {fx.meta['fact_table']} "
            f"WHERE {f_col} IS NOT NULL")
    assert expected > 0
    err = _refusal(fx, doc, "join_check_failed")
    assert err.detail["duplicates"] == expected


def test_one_to_many_join_with_a_repeating_one_side_is_refused(fx):
    f_ds, f_col, t_ds, t_col, _ = fx.meta["fan_out"]
    doc = _doc(fx)
    # the "one" side is `from`; make it the repeating table
    doc["relationships"].append(_rel("bad_one_to_many", t_ds, [t_col], f_ds, [f_col], "OneToMany"))
    err = _refusal(fx, doc, "join_check_failed")
    assert err.detail["duplicates"] > 0


def test_composite_key_join_loads(fx):
    ds, cols = fx.meta["composite"]
    doc = _doc(fx)
    doc["relationships"].append(_rel("composite_self", ds, cols, ds, cols, "OneToOne"))
    load(doc, _runner(fx))


def test_join_keys_of_different_types_are_refused(fx):
    f_ds, f_col = fx.meta["int_dim"]
    t_ds, t_col = fx.meta["text_dim"]
    doc = _doc(fx)
    doc["relationships"].append(_rel("mixed_types", f_ds, [f_col], t_ds, [t_col], "ManyToOne"))
    err = _refusal(fx, doc, "join_check_failed")
    assert "type_mismatch" in err.detail


def test_measure_with_a_syntax_error_is_a_coded_refusal(fx):
    doc = _doc(fx)
    h.metric(doc, fx.meta["fact"], fx.meta["measure"])["expression"]["sql"] = "SUM("
    err = _refusal(fx, doc, "measure_shape_not_supported")
    assert err.detail["reason"] == "expression_not_parsed"


def test_a_trailing_sql_comment_cannot_hide_the_rest(fx):
    doc = _doc(fx)
    h.metric(doc, fx.meta["fact"], fx.meta["measure"])["expression"]["sql"] = \
        "SUM(missing_col_z) -- hidden"
    err = _refusal(fx, doc, "measure_check_failed")
    assert "missing_col_z" in str(err.detail)


def test_loader_uses_one_connection_per_load(fx):
    runner = _runner(fx)
    load(fx.model, runner)
    assert runner.connections_opened == 1
    runner.close()


def test_refusal_details_hold_no_data_values(fx):
    doc = _doc(fx)
    h.metric(doc, fx.meta["fact"], fx.meta["measure"])["expression"]["sql"] = \
        "SUM(CAST('not_a_number_marker' AS integer))"
    err = _refusal(fx, doc, "measure_check_failed")
    assert "not_a_number_marker" not in str(err.detail)


# ---------- publish: manifest report and the race ----------
def test_manifest_stores_the_load_report_with_skipped_items(fx, app_conn, admin_conn):
    tenant = f"tenant_report_{fx.name}"
    doc = _doc(fx)
    h.tenant(doc)["warehouse_policy"]["loader_sampling"] = True
    try:
        report = load(doc, _runner(fx))
        assert publish(app_conn, tenant, report) == 1
        with connect.tenant_scope(app_conn, tenant):
            manifest = app_conn.execute("SELECT manifest FROM phase_b.model_versions").fetchone()[0]
        stored = manifest["_load_report"]
        assert [i["name"] for i in stored] == [i.name for i in report.items]
        assert any(i["status"] == "skipped_unverified" for i in stored)
        assert {"name", "status", "evidence"} <= set(stored[0])
    finally:
        app_conn.rollback()
        admin_conn.execute("DELETE FROM phase_b.model_versions WHERE tenant_id = %s", (tenant,))


def test_concurrent_publishes_get_distinct_versions(fx, pb_db, admin_conn):
    import threading

    tenant = f"tenant_race_{fx.name}"
    report = load(fx.model, _runner(fx))
    results: list = []
    errors: list = []

    def work():
        conn = connect.connect_app(pb_db)
        try:
            results.append(publish(conn, tenant, report))
        except Exception as e:  # noqa: BLE001 - collected and asserted below
            errors.append(type(e).__name__)
        finally:
            conn.close()

    try:
        threads = [threading.Thread(target=work) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []
        assert sorted(results) == [1, 2, 3, 4, 5, 6]
    finally:
        admin_conn.execute("DELETE FROM phase_b.model_versions WHERE tenant_id = %s", (tenant,))


# ---------- ReadOnlyRunner hardening (B2) ----------
def test_read_only_violation_is_a_loader_refusal_with_a_code(fx):
    assert issubclass(ReadOnlyViolation, LoaderRefusal)
    with pytest.raises(ReadOnlyViolation) as exc:
        _runner(fx).run("DELETE FROM x")
    assert exc.value.code == "not_read_only"


def test_unparseable_sql_has_its_own_code(fx):
    with pytest.raises(ReadOnlyViolation) as exc:
        _runner(fx).run("SELECT FROM WHERE (")
    assert exc.value.code == "sql_parse_failed"


@pytest.mark.parametrize("call", [
    "pg_sleep(1)", "PG_SLEEP(1)", "pg_catalog.pg_sleep(1)", "pg_terminate_backend(1)",
    "pg_cancel_backend(1)", "pg_read_file('x')", "pg_read_binary_file('x')", "pg_ls_dir('.')",
    "pg_stat_file('x')", "pg_reload_conf()", "pg_advisory_lock(1)", "pg_try_advisory_lock(1)",
    "pg_advisory_xact_lock(1)", "set_config('a', 'b', false)", "dblink('x', 'y')",
    "dblink_exec('x', 'y')", "lo_import('x')", "lo_unlink(1)",
    "query_to_xml('select 1', true, true, '')", "table_to_xml('t', true, true, '')",
    "schema_to_xml('s', true, true, '')",
])
def test_denylisted_function_is_refused_with_its_name(fx, call):
    with pytest.raises(ReadOnlyViolation) as exc:
        _runner(fx).run(f"SELECT {call}")
    assert exc.value.code == "forbidden_function"
    assert call.split("(")[0].split(".")[-1].lower() in str(exc.value.detail).lower()


def test_denylisted_function_is_refused_as_a_table_function_too(fx):
    with pytest.raises(ReadOnlyViolation) as exc:
        _runner(fx).run("SELECT * FROM pg_sleep(1)")
    assert exc.value.code == "forbidden_function"


def test_harmless_functions_are_allowed(fx):
    runner = _runner(fx)
    assert runner.run("SELECT current_setting('server_version_num')::int > 0") == [(True,)]
    assert runner.run("SELECT count(*), lower('A'), now() IS NOT NULL") [0][1] == "a"


@pytest.mark.parametrize("lock", ["FOR UPDATE", "FOR SHARE", "FOR NO KEY UPDATE"])
def test_select_for_update_is_refused(fx, lock):
    with pytest.raises(ReadOnlyViolation):
        _runner(fx).run(f"SELECT * FROM {fx.meta['fact_table']} {lock}")


@pytest.mark.parametrize("op", ["INTERSECT", "EXCEPT", "UNION", "UNION ALL"])
def test_set_operations_are_allowed(fx, op):
    assert isinstance(_runner(fx).run(f"SELECT 1 {op} SELECT 1"), list)


def test_statement_that_passes_the_ast_check_but_writes_is_stopped_by_the_server(fx):
    runner = _runner(fx)
    with pytest.raises(ReadOnlyViolation) as exc:
        runner.run(f"SELECT nextval('{fx.meta['sequence']}')")
    assert exc.value.code == "read_only_violation"


def test_a_slow_statement_hits_the_statement_timeout(fx):
    import time

    t = fx.meta["fact_table"]
    runner = ReadOnlyRunner(fx.dsn, budget=5, timeout_seconds=1)
    start = time.monotonic()
    with pytest.raises(ReadOnlyViolation) as exc:
        runner.run(f"SELECT count(*) FROM {t} a, {t} b, {t} c")
    assert exc.value.code == "statement_timeout"
    assert time.monotonic() - start < 5


def test_loader_uses_the_smaller_of_runner_and_model_statement_timeout(fx):
    doc = _doc(fx)
    h.tenant(doc)["warehouse_policy"]["statement_timeout_seconds"] = 3
    runner = ReadOnlyRunner(fx.dsn, budget=500, timeout_seconds=30)
    load(doc, runner)
    assert runner.timeouts_used == {3}
    runner.close()


# ---------- per-tenant join overlap threshold ----------
def _partial_rel(fx, doc):
    f_ds, f_col, t_ds, t_col = fx.meta["partial_join"]
    doc["relationships"].append(_rel("partial_rel", f_ds, [f_col], t_ds, [t_col], "ManyToOne"))
    many = _scalar(fx, f"SELECT count(DISTINCT {f_col}) FROM {_table_of(fx, f_ds)}")
    hit = _scalar(
        fx, f"SELECT count(DISTINCT {f_col}) FROM {_table_of(fx, f_ds)} WHERE {f_col} IN "
            f"(SELECT {t_col} FROM {_table_of(fx, t_ds)})")
    return hit / many


def _table_of(fx, ds: str) -> str:
    schema = fx.meta["fact_table"].split(".")[0]
    return f"{schema}.{ds}"


def test_join_below_100_but_above_the_threshold_passes_with_a_warning_item(fx):
    doc = _doc(fx)
    expected = _partial_rel(fx, doc)
    assert 0 < expected < 1
    h.tenant(doc)["warehouse_policy"]["min_join_overlap"] = round(expected - 0.05, 3)
    report = load(doc, _runner(fx))
    join = next(i for i in report.items if i.name == "join:partial_rel")
    assert f"{expected * 100:.1f}%" in join.evidence
    warn = [i for i in report.items if i.name.startswith("join_overlap_below_100")]
    assert [w.name for w in warn] == ["join_overlap_below_100:partial_rel"]
    assert f"{expected * 100:.1f}%" in warn[0].evidence


def test_join_below_the_tenant_threshold_is_refused_with_the_percent(fx):
    doc = _doc(fx)
    expected = _partial_rel(fx, doc)
    h.tenant(doc)["warehouse_policy"]["min_join_overlap"] = round(expected + 0.05, 3)
    err = _refusal(fx, doc, "join_check_failed")
    assert err.detail["overlap"] == pytest.approx(expected)
    assert err.detail["overlap_percent"] == pytest.approx(expected * 100)
    assert err.detail["min_overlap"] == round(expected + 0.05, 3)


def test_default_threshold_is_90_percent(fx):
    doc = _doc(fx)
    expected = _partial_rel(fx, doc)
    assert expected < 0.9
    assert _refusal(fx, doc, "join_check_failed").detail["min_overlap"] == 0.90


def test_full_overlap_joins_give_no_warning_item(fx):
    report = load(fx.model, _runner(fx))
    assert not [i for i in report.items if i.name.startswith("join_overlap_below_100")]
    assert all("100.0%" in i.evidence for i in report.items if i.name.startswith("join:"))


@pytest.mark.parametrize("x", [0, 1.5])
def test_loader_refuses_a_bad_min_join_overlap(fx, x):
    doc = _doc(fx)
    h.tenant(doc)["warehouse_policy"]["min_join_overlap"] = x
    _refusal(fx, doc, "cephei_ext_invalid")


def test_loader_refuses_a_non_positive_cardinality_cap(fx):
    doc = _doc(fx)
    h.dim_ext(doc, *fx.meta["text_dim"])["cardinality_cap"] = 0
    _refusal(fx, doc, "cephei_ext_invalid")


# ---------- NULL keys ----------
def test_null_in_a_grain_key_is_refused_with_column_and_count(fx):
    col = fx.meta["null_key_col"]
    doc = _doc(fx)
    ds = h.dataset(doc, fx.meta["fact"])
    ds["fields"].append({"name": col, "expression": {"sql": col}, "datatype": "Integer"})
    del ds["primary_key"]
    h.ext_data(ds)["grain_keys"] = [col]
    nulls = _scalar(fx, f"SELECT count(*) FROM {fx.meta['fact_table']} WHERE {col} IS NULL")
    assert nulls > 0
    err = _refusal(fx, doc, "grain_key_null")
    assert err.detail["column"] == col and err.detail["null_rows"] == nulls


def test_null_in_the_primary_key_of_a_one_side_dataset_is_refused(fx):
    ds_name, col = fx.meta["null_pk"]
    doc = _doc(fx)
    h.dataset(doc, ds_name)["primary_key"] = [col]
    nulls = _scalar(fx, f"SELECT count(*) FROM {_table_of(fx, ds_name)} WHERE {col} IS NULL")
    assert nulls > 0
    err = _refusal(fx, doc, "grain_key_null")
    assert err.detail["column"] == col and err.detail["null_rows"] == nulls
    assert err.detail["dataset"] == ds_name


def test_null_in_a_fact_foreign_key_is_accepted(fx):
    f_ds, f_col = fx.meta["int_dim"]
    nulls = _scalar(fx, f"SELECT count(*) FROM {fx.meta['fact_table']} WHERE {f_col} IS NULL")
    assert nulls > 0, "the fixture has NULL foreign keys on the fact table"
    report = load(fx.model, _runner(fx))
    assert {i.status for i in report.items} == {"ok"}


def test_deny_rule_whose_role_differs_from_the_role_it_is_listed_under_is_refused(fx):
    doc = _doc(fx)
    roles = h.tenant(doc)["roles"]
    for role in roles:
        role["deny_rules"] = []
    rule = _grant(doc, fx.meta["extra_table"], fx.meta["extra_col"], values=["value_1"])
    rule["role"] = roles[1]["name"]
    roles[0]["deny_rules"] = [rule]                      # listed under roles[0], names roles[1]
    err = _refusal(fx, doc, "deny_rule_role_mismatch")
    assert err.detail == {"listed_role": roles[0]["name"], "rule_role": roles[1]["name"]}
