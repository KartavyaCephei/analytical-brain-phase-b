"""Step 2 measure: retrieval recall and raw top-cosine distribution on both fixtures.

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
    finally:
        migrate.drop_database(config.ADMIN_DSN, dbname)
    out = ROOT / "logs" / "step2_retrieval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    for name, r in result.items():
        i, o = r["top_cosine_in_scope"], r["top_cosine_out_of_scope"]
        print(f"{name}: recall {r['recall']:.2f} ({r['expected_members']} expected members)")
        print(f"  in-scope  cosine min/p25/med/p75/max: " + " / ".join(f"{i[k]:.3f}" for k in ("min", "p25", "median", "p75", "max")))
        print(f"  out-scope cosine min/p25/med/p75/max: " + " / ".join(f"{o[k]:.3f}" for k in ("min", "p25", "median", "p75", "max")))
        thr = config.LIMITS.not_covered_min_cosine
        print(f"  min_valid {i['min']:.3f}  max_unrelated {o['max']:.3f}  threshold {thr:.2f}  "
              f"margin valid-side {i['min'] - thr:+.3f}  unrelated-side {thr - o['max']:+.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
