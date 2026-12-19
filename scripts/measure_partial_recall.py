"""Step 4a measure: partial-name recall of get_dimension_values and search_catalog (spec 13).

DEFINED BEFORE ANY RUN (owner decision D6, 18 Dec). recall@k = share of the fixed questions below
whose intended value or member is among the first K results of the tool. K and the lists are
fixed here; do not tune them after a run. Every item has a kind:
  substring - the term is a contiguous piece of the intended value / member name
  typo      - one or more characters dropped, swapped or replaced (not a substring)
  reordered - the words of the intended name in another order
  separator - equals the intended name (or a contiguous piece) once spaces become underscores
Recall is reported per fixture, per kind and per tool. Every miss is written to the JSONL
(question, intended item, top-k returned).
Embedding: the real bge-small model (phase_b.index.embed); if it cannot load the script exits
non-zero. The test fake embedding is used only with --fake-embed (recorded in every row).
Throw-away database only. Writes logs/step4a_partial_recall.jsonl (git-ignored).
Run: uv run python scripts/measure_partial_recall.py [--fake-embed]"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phase_b.config import LIMITS  # noqa: E402

K = LIMITS.recall_measure_k          # declared in config.LIMITS (measure fixed before any run)

# (dimension, term, intended value, kind). Synthetic names only.
VALUE_QUESTIONS = {
    "alpha": [
        ("events_a.region_code", "ode_1", "code_1", "substring"),
        ("events_a.region_code", "de_2", "code_2", "substring"),
        ("events_a.region_code", "ode_3", "code_3", "substring"),
        ("events_a.region_code", "code 4", "code_4", "separator"),
        ("events_a.region_code", "cod_5", "code_5", "typo"),
        ("segments_a.tier", "ier_1", "tier_1", "substring"),
        ("segments_a.tier", "ier_2", "tier_2", "substring"),
        ("sites_a.area", "rea_3", "area_3", "substring"),
        ("sites_a.area", "area 4", "area_4", "separator"),
        ("sites_a.area", "ea_1", "area_1", "substring"),
        # added for D6: one character swapped, replaced or dropped
        ("events_a.region_code", "cdoe_2", "code_2", "typo"),
        ("events_a.region_code", "coda_3", "code_3", "typo"),
        ("segments_a.tier", "tire_1", "tier_1", "typo"),
        ("segments_a.tier", "tir_2", "tier_2", "typo"),
        ("sites_a.area", "aera_4", "area_4", "typo"),
    ],
    "beta": [
        ("flows_b.channel_b", "han_1", "chan_1", "substring"),
        ("flows_b.channel_b", "an_2", "chan_2", "substring"),
        ("flows_b.channel_b", "chan 3", "chan_3", "separator"),
        ("flows_b.channel_b", "han_4", "chan_4", "substring"),
        ("entities_b.entity_kind", "ind_1", "kind_1", "substring"),
        ("entities_b.entity_kind", "kin_2", "kind_2", "typo"),
        ("entities_b.entity_kind", "ind_3", "kind_3", "substring"),
        ("entities_b.entity_label", "ntity_5", "entity_5", "substring"),
        ("entities_b.entity_label", "entity 8", "entity_8", "separator"),
        ("entities_b.entity_label", "tity_12", "entity_12", "substring"),
        # added for D6
        ("flows_b.channel_b", "chna_2", "chan_2", "typo"),
        ("flows_b.channel_b", "chen_3", "chan_3", "typo"),
        ("flows_b.channel_b", "chn_4", "chan_4", "typo"),
        ("entities_b.entity_kind", "knid_2", "kind_2", "typo"),
        ("entities_b.entity_label", "entiy_7", "entity_7", "typo"),
    ],
}
# (text, intended member id, kind)
MEMBER_QUESTIONS = {
    "alpha": [
        ("measur a", "events_a.measure_a", "typo"), ("measure b", "events_a.measure_b", "separator"),
        ("rati a", "events_a.ratio_a", "typo"), ("regio code", "events_a.region_code", "typo"),
        ("seg nam", "segments_a.seg_name", "separator"), ("tir", "segments_a.tier", "typo"),
        ("measur c", "event_items_a.measure_c", "typo"), ("dat a", "events_a.date_a", "typo"),
        ("sit nam", "sites_a.site_name", "typo"), ("are", "sites_a.area", "substring"),
        # added for D6: typos and reordered words
        ("mesure_a", "events_a.measure_a", "typo"),
        ("rtaio_a", "events_a.ratio_a", "typo"),
        ("regoin_code", "events_a.region_code", "typo"),
        ("code region", "events_a.region_code", "reordered"),
        ("b measure", "events_a.measure_b", "reordered"),
    ],
    "beta": [
        ("measur d", "flows_b.measure_d", "typo"), ("measure e", "flows_b.measure_e", "separator"),
        ("rati b", "flows_b.ratio_b", "typo"), ("channe", "flows_b.channel_b", "substring"),
        ("entit label", "entities_b.entity_label", "typo"),
        ("entit kin", "entities_b.entity_kind", "typo"),
        ("measur g", "ledger_b.measure_g", "typo"), ("zon", "ledger_b.zone_b", "substring"),
        ("measur h", "snap_b.measure_h", "typo"), ("snap dat", "snap_b.snap_date", "separator"),
        # added for D6
        ("meausre_e", "flows_b.measure_e", "typo"),
        ("chanel_b", "flows_b.channel_b", "typo"),
        ("entity_lable", "entities_b.entity_label", "typo"),
        ("kind entity", "entities_b.entity_kind", "reordered"),
        ("date snap", "snap_b.snap_date", "reordered"),
    ],
}
ALL_ROLE = {"alpha": "role_all", "beta": "role_b2"}
KINDS = ("substring", "typo", "reordered", "separator")


def _check_lists() -> None:
    """The kind tags must be true (a tagging mistake would fake the per-kind numbers)."""
    items = [(t, w.split(".")[-1], k) for qs in VALUE_QUESTIONS.values() for _, t, w, k in qs]
    items += [(t, w.split(".")[-1], k) for qs in MEMBER_QUESTIONS.values() for t, w, k in qs]
    for term, want, kind in items:
        assert kind in KINDS, (term, kind)
        words, ww = term.split(), want.split("_")
        perm = sorted(words) == sorted(ww) and words != ww
        sep = " " in term and term not in want and term.replace(" ", "_") in want
        if kind == "substring":
            assert term in want, (term, want)
        elif kind == "separator":
            assert sep, (term, want)
        elif kind == "typo":
            assert term not in want and not perm and not sep, (term, want)
        else:
            assert perm, (term, want)
    for qs in MEMBER_QUESTIONS.values():
        assert len(qs) == 15
    for qs in VALUE_QUESTIONS.values():
        assert len(qs) == 15


def _real_embed():
    """The platform bge-small model, or None when it cannot be loaded."""
    try:
        from phase_b.index import embed as emb
        emb.embed(["probe"])
    except Exception as exc:  # noqa: BLE001 - reported below; never a silent fallback
        print(f"real embedding model failed to load: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None
    return emb.embed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake-embed", action="store_true",
                    help="use the test fake embedding (explicit; numbers are not comparable)")
    args = ap.parse_args()
    _check_lists()
    from phase_b import config
    if args.fake_embed:
        from tests.fixtures.fake_embed import fake_embed
        embed, embed_name = fake_embed, "fake_embed"
    else:
        embed = _real_embed()
        if embed is None:
            print("ERROR: cannot load the real bge-small model. Download it first, or pass "
                  "--fake-embed on purpose. No measure was run.", file=sys.stderr)
            return 2
        embed_name = f"real:{config.EMBEDDING_MODEL}"
    from tests.fixtures import lock
    held = lock.try_acquire(config.ADMIN_DSN)       # one Phase B run at a time (shared with pytest)
    if held is None:
        print("another Phase B test run is active")
        return 3
    try:
        return _measure(embed, embed_name)
    finally:
        held.close()


def _publish_indexed(fx, pb_db: str, doc: dict, embed):
    """Like world4a.publish_doc(index=True), but the cards use the given embedding."""
    from phase_b.config import LIMITS
    from phase_b.db import connect
    from phase_b.index import cards, s2
    from phase_b.s1.loader import load as s1_load
    from phase_b.s1.publish import publish
    from phase_b.s1.runner import ReadOnlyRunner
    tenant = f"t4a_{uuid.uuid4().hex[:10]}"
    conn = connect.connect_app(pb_db)
    try:
        report = s1_load(doc, ReadOnlyRunner(fx.dsn, budget=LIMITS.recall_measure_query_budget))
        version = publish(conn, tenant, report)
        cards.build_cards(conn, tenant, version, report.model, embed)
        s2.build_value_index(conn, tenant, version, report.model,
                             ReadOnlyRunner(fx.dsn,
                                            budget=LIMITS.recall_measure_query_budget))
        conn.commit()
        with connect.tenant_scope(conn, tenant):
            manifest = conn.execute(
                "SELECT manifest FROM phase_b.model_versions WHERE tenant_id = %s AND version = %s",
                (tenant, version)).fetchone()[0]
    finally:
        conn.close()
    return SimpleNamespace(tenant=tenant, version=version, manifest=manifest, doc=doc)


def _measure(embed, embed_name: str) -> int:
    from phase_b import config
    from phase_b.db import connect, migrate
    from phase_b.flow.b1_load import LoadedContext
    from phase_b.flow.b4_tools import make_tools
    from phase_b.index import policy
    from phase_b.index.s2 import StubLiveLookup
    from tests.fixtures import gen_alpha, gen_beta, world4a as w4
    from tests.fixtures.meta import META

    dbname = "phase_b_test_" + secrets.token_hex(4)
    config.APP_PASSWORD = config.APP_PASSWORD or secrets.token_urlsafe(24)
    migrate.create_database(config.ADMIN_DSN, dbname, drop=True)
    rows: list[dict] = []
    try:
        migrate.apply(config.ADMIN_DSN, dbname)
        for name, gen in (("alpha", gen_alpha), ("beta", gen_beta)):
            dsn = gen.build(config.ADMIN_DSN)
            try:
                fx = SimpleNamespace(name=name, dsn=dsn, meta=META[name],
                                     model=ROOT / "tests" / "fixtures" / name / "model.yaml")
                world = _publish_indexed(fx, dbname, w4.doc_of(fx), embed)
                conn = connect.connect_app(dbname)
                try:
                    user = w4.user(world.tenant, ALL_ROLE[name], policy_hash="0" * 64)
                    ctx = LoadedContext(
                        user=user, tenant_id=world.tenant, model_version=world.version,
                        manifest=world.manifest, settings={}, session_turns=[],
                        allowed_views=policy.allowed_views(world.manifest, user))
                    tools = {t.name: t for t in
                             make_tools(lambda: connect.connect_app(dbname), ctx,
                                        StubLiveLookup(), embed)}
                    for dim, term, want, kind in VALUE_QUESTIONS[name]:
                        got = tools["get_dimension_values"].handler(
                            {"dimension_id": dim, "search_term": term}).get("values", [])
                        rows.append({"fixture": name, "tool": "get_dimension_values",
                                     "kind": kind, "question": term, "dimension": dim,
                                     "intended": want, "top_k": got[:K],
                                     "hit": want in got[:K], "k": K, "embed": embed_name})
                    for text, want, kind in MEMBER_QUESTIONS[name]:
                        got = [m["member_id"] for m in tools["search_catalog"].handler(
                            {"text": text}).get("members", [])]
                        rows.append({"fixture": name, "tool": "search_catalog", "kind": kind,
                                     "question": text, "intended": want, "top_k": got[:K],
                                     "hit": want in got[:K], "k": K, "embed": embed_name})
                finally:
                    conn.close()
            finally:
                gen.drop(config.ADMIN_DSN)
    finally:
        migrate.drop_database(config.ADMIN_DSN, dbname)

    def group(keys: tuple[str, ...]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for r in rows:
            g = out.setdefault("/".join(str(r[k]) for k in keys) if keys else "all",
                               {"n": 0, "hit": 0})
            g["n"] += 1
            g["hit"] += r["hit"]
        for g in out.values():
            g["recall"] = g["hit"] / g["n"]
        return out

    summary = {"k": K, "embed": embed_name,
               "per_fixture": group(("fixture",)), "per_kind": group(("kind",)),
               "per_tool": group(("tool",)),
               "per_fixture_kind": group(("fixture", "kind")),
               "per_fixture_tool": group(("fixture", "tool")),
               "per_tool_kind": group(("tool", "kind")), "overall": group(())}
    out = ROOT / "logs" / "step4a_partial_recall.jsonl"
    out.parent.mkdir(exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for r in rows:                  # one row per item; a miss has hit=false and its top_k
            f.write(json.dumps(r) + "\n")
        f.write(json.dumps({"summary": summary}) + "\n")
    print(f"embedding: {embed_name}   K={K}")
    for title in ("per_fixture", "per_kind", "per_tool", "per_fixture_kind", "per_fixture_tool",
                  "per_tool_kind", "overall"):
        for key, g in summary[title].items():
            print(f"{title} {key}: recall@{K} {g['recall']:.2f} ({g['hit']} of {g['n']})")
    print(f"misses: {sum(not r['hit'] for r in rows)} (listed in {out.relative_to(ROOT)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
