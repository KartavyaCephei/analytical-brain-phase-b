"""Step 2 measure: retrieval recall and raw top-cosine distribution on both fixtures.

Second part, on the made-up companies (tests/fixtures/companies): both catalog modes, each without and with the local
re-ranker. Per question: the expected members that are in the pack after all adding rules, the number of members,
the size of the B4 user prompt in tokens (estimated from its length), the rank of the expected members in the pack
(mean reciprocal rank) and the expected measures whose definition is in the prompt. The questions were written by the
builder of the re-ranker: they compare settings, they prove nothing about a real client. No LLM.
`--chosen N` sets LIMITS.search_chosen_max_members for this run (the companies are tiny).

Uses the REAL embedding model only if it is already cached (never downloads). Throw-away
fixture databases only. Writes logs/step2_retrieval.json (git-ignored).
Run: uv run python scripts/measure_retrieval.py"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# (question, expected member ids). Synthetic names only.
QUESTIONS = {
    "alpha": {
        "in_scope": [
            ("total measure_a by segment_1", ["events_a.measure_a"]),
            ("measure_b over time", ["events_a.measure_b", "events_a.date_a"]),
            ("ratio_a per region_code", ["events_a.ratio_a", "events_a.region_code"]),
            ("measure_c for each event", ["event_items_a.measure_c"]),
            ("measure_a for area_2", ["events_a.measure_a", "sites_a.area"]),
            ("measure_a by tier_1", ["events_a.measure_a", "segments_a.tier"]),
            ("how does measure_a change by date_a", ["events_a.measure_a", "events_a.date_a"]),
            ("seg_name with the highest measure_b", ["segments_a.seg_name", "events_a.measure_b"]),
            ("ratio_a trend", ["events_a.ratio_a"]),
            ("region_code split of measure_b", ["events_a.region_code", "events_a.measure_b"]),
        ],
        "out_of_scope": ["weather forecast for tomorrow", "how many moons has the planet",
                         "recipe for pasta sauce", "who won the match yesterday",
                         "translate this sentence to another language"],
    },
    "beta": {
        "in_scope": [
            ("total measure_d by channel_b", ["flows_b.measure_d", "flows_b.channel_b"]),
            ("measure_e over date_b", ["flows_b.measure_e", "flows_b.date_b"]),
            ("ratio_b per entity_label", ["flows_b.ratio_b", "entities_b.entity_label"]),
            ("measure_f per flow", ["flow_lines_b.measure_f"]),
            ("measure_g by zone_b", ["ledger_b.measure_g", "ledger_b.zone_b"]),
            ("measure_h by entity_kind", ["snap_b.measure_h", "entities_b.entity_kind"]),
            ("measure_g trend over date_c", ["ledger_b.measure_g", "ledger_b.date_c"]),
            ("entity_label with the highest measure_d", ["entities_b.entity_label", "flows_b.measure_d"]),
            ("measure_h at snap_date", ["snap_b.measure_h", "snap_b.snap_date"]),
            ("channel_b split of measure_e", ["flows_b.channel_b", "flows_b.measure_e"]),
        ],
        "out_of_scope": ["weather forecast for tomorrow", "how many moons has the planet",
                         "recipe for pasta sauce", "who won the match yesterday",
                         "translate this sentence to another language"],
    },
}
ALL_ROLE = {"alpha": "role_all", "beta": "role_b2"}

# (question, expected member ids), in words that are mostly not the member names
COMPANY_QUESTIONS = {
    "subscription": [
        ("how much money do people pay us each month, by package", ["agreements.fee_total", "agreements.plan_name"]),
        ("how many people are signed up in each state", ["agreements.member_count", "members.home_state"]),
        ("how many contracts stopped this year", ["agreements.ended_count", "agreements.ended_on"]),
        ("which channel brought in the most customers", ["members.joined_via", "agreements.member_count"]),
        ("number of sign ups per month", ["agreements.agreement_count", "agreements.began_on"]),
    ],
    "bank": [
        ("how much do customers hold with us by type of account",
         ["daily_position.balance_total", "deposit_account.product_kind"]),
        ("money lent out by what it was for", ["loan_book.principal_total", "loan_book.loan_purpose"]),
        ("typical size of a credit per office", ["loan_book.average_loan", "branch_office.branch_label"]),
        ("savings per area at the end of the month",
         ["daily_position.balance_total", "branch_office.region_name"]),
        ("how many credits have an amount", ["loan_book.priced_loans"]),
    ],
    "hospital": [
        ("how long do patients wait to be treated", ["attendances.wait_average"]),
        ("how many people came in, by the way they arrived",
         ["attendances.visit_count", "attendances.arrival_mode"]),
        ("worst delay by medical field", ["attendances.longest_wait", "wards.specialty"]),
        ("how many patients are still being looked after on each ward",
         ["open_case_census.open_cases_now", "wards.ward_name"]),
        ("total minutes of queuing", ["attendances.wait_total"]),
    ],
    "shop": [
        ("how much money did we give back to shoppers", ["order_lines.refunded_total"]),
        ("revenue by where the purchase was made", ["order_lines.sales_value", "orders.sales_channel"]),
        ("how many items did we sell of each product", ["order_lines.units_sold", "products.product_title"]),
        ("why do people send things back", ["refunds.refund_reason", "refunds.refund_count"]),
        ("share of revenue returned, by product group", ["order_lines.refund_rate", "products.category_code"]),
    ],
    "multi_country": [
        ("how much business did each country do", ["trade_entries.trade_value", "trade_entries.market_name"]),
        ("number of deals per team", ["trade_entries.entry_count", "trade_entries.desk_name"]),
        ("smallest deal in each money type", ["trade_entries.smallest_trade", "trade_entries.currency_code"]),
        ("how many lots changed hands", ["trade_entries.lots_traded"]),
        ("volume by the day the deal was settled", ["trade_entries.settled_day"]),
    ],
}
MODES = ("whole_when_small", "always_search")


def question_row(conn, tenant: str, version: int, ctx, embed, score_fn, question: str, expected: list[str]) -> dict:
    """The numbers of one question in the catalog mode of config.CATALOG_MODE; score_fn None: no re-ranker."""
    from phase_b import config
    from phase_b.flow import b3_rerank, b4_plan
    from phase_b.flow.b2_normalize import normalize
    from phase_b.flow.b3_retrieve import retrieve

    norm, traces = normalize(question), []

    def choose(hits, exact):
        hits, trace = b3_rerank.order(norm.text, ctx, hits, exact, score_fn)
        traces.append(trace)
        return hits

    search = config.CATALOG_MODE == "always_search"
    pack = retrieve(conn, tenant, version, ctx.manifest, ctx.user, norm, embed,
                    choose=choose if search and score_fn else None)
    if not search:
        pack, trace = b3_rerank.apply(pack, norm.text, ctx, score_fn)
        traces.append(trace)
    ids = [m.member_id for m in pack.members]
    _, defs, _ = b4_plan._fit(b4_plan._context_body(pack, ctx), pack, ctx)
    measures = [e for e in expected if ctx.info.kinds.get(e) == "measure"]
    return {"question": question, "missing": [e for e in expected if e not in ids], "expected": len(expected),
            "members": len(ids), "tokens": len(b4_plan._user_prompt(norm.text, pack, ctx)) // config.LIMITS.chars_per_token,
            "reciprocal_ranks": [1 / (ids.index(e) + 1) if e in ids else 0.0 for e in expected],
            "measures": len(measures), "defined": sum(e in defs for e in measures),
            "not_covered": pack.not_covered, "fallback": pack.signals.get("fallback"),
            "rerank": [t for t in traces if t]}


def summary(rows: list[dict]) -> dict:
    expected, measures = sum(r["expected"] for r in rows), sum(r["measures"] for r in rows)
    ranks = [x for r in rows for x in r["reciprocal_ranks"]]
    traces = [t for r in rows for t in r["rerank"]]
    return {"in_pack": f"{expected - sum(len(r['missing']) for r in rows)}/{expected}",
            "members_mean": statistics.mean(r["members"] for r in rows),
            "prompt_tokens_mean": statistics.mean(r["tokens"] for r in rows),
            "mrr": statistics.mean(ranks),
            "definitions": f"{sum(r['defined'] for r in rows)}/{measures}",
            "not_covered": sum(r["not_covered"] for r in rows),
            "fallbacks": sum(r["fallback"] is not None for r in rows),
            "rerank_runs": len(traces),
            "rerank_fallbacks": sorted({t["code"] for t in traces if "code" in t}),
            "rerank_ms_median": statistics.median(t["ms"] for t in traces) if traces else None}


def _measure_companies(dbname: str, embed) -> dict:
    from types import SimpleNamespace

    from phase_b import config
    from phase_b.db import connect
    from phase_b.index import cards, policy, rerank, s2
    from phase_b.s1.loader import load
    from phase_b.s1.publish import publish
    from phase_b.s1.runner import ReadOnlyRunner
    from tests.fixtures.companies import ROOT as COMPANIES, load_company, tenant_of, warehouse

    rerank.warm()
    scorers = {"off": None}
    try:
        rerank.load()
        scorers["on"] = rerank.score
    except rerank.Unavailable:
        print("re-ranker model not cached: companies are measured without it")
    out: dict = {}
    for name, questions in COMPANY_QUESTIONS.items():
        with warehouse(name, config.ADMIN_DSN) as dsn:
            conn = connect.connect_app(dbname)
            tenant = tenant_of(name)
            report = load(COMPANIES / name / "model.yaml", ReadOnlyRunner(dsn, budget=500))
            version = publish(conn, tenant, report)
            cards.build_cards(conn, tenant, version, report.model, embed)
            s2.build_value_index(conn, tenant, version, report.model, ReadOnlyRunner(dsn, budget=500))
            conn.commit()
            user = load_company(name, None).users["all"]
            info = policy.get_model(report.model)
            ctx = SimpleNamespace(manifest=report.model, user=user, info=info, session_turns=[],
                                  allowed_views=policy.allowed_views(info, user))
            for mode in MODES:
                config.CATALOG_MODE = mode
                for label, score_fn in scorers.items():
                    rows = []
                    for question, expected in questions:
                        with connect.tenant_scope(conn, tenant):
                            rows.append(question_row(conn, tenant, version, ctx, embed, score_fn, question, expected))
                    out.setdefault(name, {}).setdefault(mode, {})[label] = {"summary": summary(rows), "rows": rows}
            conn.close()
    return out


def _cached_embed():
    """Return embed(texts) using only a locally cached model, or None."""
    try:
        from fastembed import TextEmbedding
        from phase_b import config
        name = {"bge-small": "BAAI/bge-small-en-v1.5"}.get(config.EMBEDDING_MODEL, config.EMBEDDING_MODEL)
        model = TextEmbedding(model_name=name, local_files_only=True)
    except Exception:
        return None
    return lambda texts: [list(map(float, v)) for v in model.embed(texts)]


def _dist(xs: list[float]) -> dict:
    xs = sorted(xs)
    q = statistics.quantiles(xs, n=4, method="inclusive") if len(xs) > 1 else [xs[0]] * 3
    return {"min": xs[0], "p25": q[0], "median": q[1], "p75": q[2], "max": xs[-1]}


def main() -> int:
    from phase_b import config as _cfg
    if "--chosen" in sys.argv:
        object.__setattr__(_cfg.LIMITS, "search_chosen_max_members", int(sys.argv[sys.argv.index("--chosen") + 1]))
    from tests.fixtures import lock
    held = lock.try_acquire(_cfg.ADMIN_DSN)       # one Phase B run at a time (shared with pytest)
    if held is None:
        print("another Phase B test run is active")
        return 3
    try:
        return _measure()
    finally:
        held.close()


def _measure() -> int:
    embed = _cached_embed()
    if embed is None:
        print("model not cached — measurement skipped")
        return 0
    from phase_b import config
    from phase_b.contracts.user import UserContext
    from phase_b.db import connect, migrate
    from phase_b.flow.b2_normalize import normalize
    from phase_b.flow.b3_retrieve import retrieve
    from phase_b.index import cards, s2
    from phase_b.s1.loader import load
    from phase_b.s1.publish import publish
    from phase_b.s1.runner import ReadOnlyRunner
    from tests.fixtures import gen_alpha, gen_beta

    from phase_b.config import LIMITS
    config.CATALOG_MODE = "always_search"        # the product default
    real_small = LIMITS.small_catalog_max_members
    # fixture catalogs are tiny: force the search path, else recall is trivially 100%
    object.__setattr__(LIMITS, "small_catalog_max_members", 2)
    dbname = "phase_b_test_" + __import__("secrets").token_hex(4)
    config.APP_PASSWORD = config.APP_PASSWORD or __import__("secrets").token_urlsafe(24)
    migrate.create_database(config.ADMIN_DSN, dbname, drop=True)
    result: dict = {}
    try:
        migrate.apply(config.ADMIN_DSN, dbname)
        for name, gen in (("alpha", gen_alpha), ("beta", gen_beta)):
            dsn = gen.build(config.ADMIN_DSN)
            try:
                model_path = ROOT / "tests" / "fixtures" / name / "model.yaml"
                conn = connect.connect_app(dbname)
                tenant = f"measure_{name}"
                report = load(model_path, ReadOnlyRunner(dsn, budget=500))
                version = publish(conn, tenant, report)
                cards.build_cards(conn, tenant, version, report.model, embed)
                s2.build_value_index(conn, tenant, version, report.model, ReadOnlyRunner(dsn, budget=500))
                conn.commit()
                user = UserContext(tenant_id=tenant, user_id="u", roles=[ALL_ROLE[name]])
                hits = total = 0
                in_cos, out_cos, misses = [], [], []
                for q, expected in QUESTIONS[name]["in_scope"]:
                    with connect.tenant_scope(conn, tenant):
                        pack = retrieve(conn, tenant, version, report.model, user,
                                        normalize(q), embed, session_ir_active=True)
                    ids = {m.member_id for m in pack.members}
                    for e in expected:
                        total += 1
                        hits += e in ids
                        if e not in ids:
                            misses.append((q, e))
                    if pack.top_cosine is not None:
                        in_cos.append(pack.top_cosine)
                for q in QUESTIONS[name]["out_of_scope"]:
                    with connect.tenant_scope(conn, tenant):
                        pack = retrieve(conn, tenant, version, report.model, user,
                                        normalize(q), embed, session_ir_active=True)
                    if pack.top_cosine is not None:
                        out_cos.append(pack.top_cosine)
                conn.close()
                result[name] = {
                    "recall": hits / total, "expected_members": total, "misses": misses,
                    "top_cosine_in_scope": _dist(in_cos), "top_cosine_out_of_scope": _dist(out_cos),
                }
            finally:
                gen.drop(config.ADMIN_DSN)
        object.__setattr__(LIMITS, "small_catalog_max_members", real_small)
        companies = _measure_companies(dbname, embed)
    finally:
        migrate.drop_database(config.ADMIN_DSN, dbname)
    out = ROOT / "logs" / "step2_retrieval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({**result, "companies": companies,
                               "search_chosen_max_members": LIMITS.search_chosen_max_members}, indent=2),
                   encoding="utf-8")
    for name, r in result.items():
        i, o = r["top_cosine_in_scope"], r["top_cosine_out_of_scope"]
        print(f"{name}: recall {r['recall']:.2f} ({r['expected_members']} expected members)")
        print(f"  in-scope  cosine min/p25/med/p75/max: " + " / ".join(f"{i[k]:.3f}" for k in ("min", "p25", "median", "p75", "max")))
        print(f"  out-scope cosine min/p25/med/p75/max: " + " / ".join(f"{o[k]:.3f}" for k in ("min", "p25", "median", "p75", "max")))
        thr = config.LIMITS.not_covered_min_cosine
        print(f"  min_valid {i['min']:.3f}  max_unrelated {o['max']:.3f}  threshold {thr:.2f}  "
              f"margin valid-side {i['min'] - thr:+.3f}  unrelated-side {thr - o['max']:+.3f}")
    print(f"companies (search_chosen_max_members={config.LIMITS.search_chosen_max_members}; builder-written questions)")
    for name, modes in companies.items():
        for mode, runs in modes.items():
            for label, r in runs.items():
                m = r["summary"]
                print(f"  {name:13} {mode:16} rerank {label:3}: in pack {m['in_pack']}  members {m['members_mean']:.1f}  "
                      f"tokens {m['prompt_tokens_mean']:.0f}  mrr {m['mrr']:.2f}  definitions {m['definitions']}  "
                      f"runs {m['rerank_runs']}  whole-catalog fallbacks {m['fallbacks']}  "
                      f"not covered {m['not_covered']}  rerank codes {m['rerank_fallbacks']}")
                for row in r["rows"]:
                    if mode == "always_search" and row["missing"]:
                        print(f"      MISSED {row['missing']}: {row['question']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
