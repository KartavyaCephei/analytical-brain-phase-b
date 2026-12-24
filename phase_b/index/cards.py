"""Member cards (spec 5.1, 5.2): one card per measure, dimension, time dimension and view, with
an embedding and `english` / `simple` tsvectors (both through `unaccent`). Search functions
filter by the allowed member ids in the SQL WHERE clause, before ORDER BY and LIMIT."""
from __future__ import annotations

import re

from phase_b.config import LIMITS
from phase_b.index import policy
from phase_b.index.embed import EmbedFn, check_dim
from phase_b.index.scope import scoped, vec_text

_WORD = re.compile(r"\w+")
MAX_TOKEN_CHARS = 64        # a longer token could make to_tsquery raise "word is too long"
MAX_TOKENS = 64


def _synonyms(entity: dict) -> list[str]:
    ctx = entity.get("ai_context")
    if isinstance(ctx, dict):
        return [str(s) for s in ctx.get("synonyms", []) if str(s).strip()]
    return []


def _context_text(entity: dict) -> str:
    ctx = entity.get("ai_context")
    return ctx if isinstance(ctx, str) else ""


def area_names(info: policy.ModelInfo, view: str) -> list[str]:
    """The business names of an area: its label, and the label and synonyms of its tables (SRP-11, SRP-12). Never its
    description or "use for" line."""
    names = [info.views[view].ext.label]
    by_name = {d["name"]: d for d in info.doc.get("datasets", [])}
    for ds in info.views[view].datasets:
        names += [info._m.ds_ext[ds].label, *_synonyms(by_name.get(ds, {}))]
    return list(dict.fromkeys(n for n in names if n))


def holds_term(low: str, term: str | None) -> int:
    """The length of `term` when it stands in the casefolded text as whole words, else 0. "_" counts as a space."""
    if not term or len(term.strip()) < 2:
        return 0
    forms = {term.casefold(), term.casefold().replace("_", " ")}
    return max((len(f) for f in forms if re.search(rf"(?<!\w){re.escape(f)}(?!\w)", low)), default=0)


def card_rows(info: policy.ModelInfo) -> list[dict]:
    rows: list[dict] = []
    for mid, kind in info.kinds.items():
        views = info.member_views.get(mid)
        if not views:
            continue        # a member outside every view can never be allowed
        ent = info.field(mid) or {}
        name = mid.split(".", 1)[1]
        label = ent.get("label") or ent.get("display_name")
        syn = list(dict.fromkeys([*_synonyms(ent), *info.glossary_names(mid)]))
        desc = " ".join(x for x in (ent.get("description"), _context_text(ent)) if x)
        text = " ".join(x for x in (name.replace("_", " "), name, label, *syn, desc, *views) if x)
        rows.append(dict(member_id=mid, kind=kind, view_name=views[0], name=name, label=label,
                         synonyms=syn, card_text=text))
    for vname, v in info.views.items():
        text = " ".join([vname.replace("_", " "), vname, "view", *v.datasets])
        label, names = v.ext.label, area_names(info, vname)
        syn = [n for n in names if n != label]
        rows.append(dict(member_id=policy.view_member_id(vname), kind="view", view_name=vname,
                         name=vname, label=label, synonyms=syn, card_text=" ".join([text, *names])))
    return rows


def build_cards(app_conn, tenant_id: str, version: int, model_doc, embed_fn: EmbedFn) -> int:
    """Replace the cards of (tenant, version); return the number of cards."""
    info = policy.get_model(model_doc)
    rows = card_rows(info)
    vectors = embed_fn([r["card_text"] for r in rows]) if rows else []
    check_dim(vectors)
    terms = [(r["member_id"], t) for r in rows for t in dict.fromkeys(
        t.strip() for t in (r["name"].replace("_", " "), r["name"], r["label"], *r["synonyms"]) if t and t.strip())]
    term_vectors = embed_fn([t for _, t in terms]) if terms else []
    check_dim(term_vectors)
    with scoped(app_conn, tenant_id):
        app_conn.execute("DELETE FROM phase_b.member_name_vectors WHERE tenant_id=%s AND model_version=%s",
                         (tenant_id, version))
        for (mid, term), vector in zip(terms, term_vectors):
            app_conn.execute("INSERT INTO phase_b.member_name_vectors "
                             "(tenant_id,model_version,member_id,term,embedding) VALUES (%s,%s,%s,%s,%s::vector)",
                             (tenant_id, version, mid, term, vec_text(vector)))
        app_conn.execute(
            "DELETE FROM phase_b.member_cards WHERE tenant_id = %s AND model_version = %s",
            (tenant_id, version))
        for r, vec in zip(rows, vectors):
            app_conn.execute(
                "INSERT INTO phase_b.member_cards (tenant_id, model_version, member_id, card_text,"
                " embedding, tsv_english, tsv_simple, kind, view_name, name, label, synonyms) "
                "VALUES (%s, %s, %s, %s, %s::vector, to_tsvector('english', unaccent(%s)),"
                " to_tsvector('simple', unaccent(%s)), %s, %s, %s, %s, %s)",
                (tenant_id, version, r["member_id"], r["card_text"], vec_text(vec),
                 r["card_text"], r["card_text"], r["kind"], r["view_name"], r["name"],
                 r["label"], r["synonyms"]))
    return len(rows)


# ---------- searches ----------
def vector_search(conn, tenant_id: str, version: int, qvec: list[float], allowed: set[str],
                  k: int) -> list[tuple[str, float]]:
    """(member_id, raw cosine similarity), best first. The policy filter is in the WHERE."""
    if not allowed or k <= 0:
        return []
    q = vec_text(qvec)
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "SELECT member_id, 1 - (embedding <=> %s::vector) AS sim FROM phase_b.member_cards "
            "WHERE tenant_id = %s AND model_version = %s AND member_id = ANY(%s) "
            "AND embedding IS NOT NULL ORDER BY embedding <=> %s::vector, member_id LIMIT %s",
            (q, tenant_id, version, sorted(allowed), q, k)).fetchall()
    return [(r[0], float(r[1])) for r in rows]


def or_tsquery(text: str) -> str | None:
    """Sanitized OR query text, or None when no usable word is left.

    Only word characters survive (every tsquery operator character is dropped), and each word
    is quoted, so no input can make `to_tsquery` fail. Codes with separators are matched by the
    S2 scan (spec 5.2 step 4), not here."""
    words = [w[:MAX_TOKEN_CHARS] for w in _WORD.findall((text or "").lower())][:MAX_TOKENS]
    words = list(dict.fromkeys(words))
    if not words:
        return None
    return " | ".join(f"'{w}'" for w in words)


def fts_search(conn, tenant_id: str, version: int, text: str, allowed: set[str],
               k: int) -> list[tuple[str, float]]:
    """OR full-text search over the `english` and `simple` columns. [] when no usable word."""
    q = or_tsquery(text)
    if q is None or not allowed or k <= 0:
        return []
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "WITH q AS (SELECT to_tsquery('english', unaccent(%s)) AS qe, "
            "to_tsquery('simple', unaccent(%s)) AS qs) "
            "SELECT member_id, GREATEST(ts_rank(tsv_english, qe), ts_rank(tsv_simple, qs)) AS s "
            "FROM phase_b.member_cards, q "
            "WHERE tenant_id = %s AND model_version = %s AND member_id = ANY(%s) "
            "AND (tsv_english @@ qe OR tsv_simple @@ qs) ORDER BY s DESC, member_id LIMIT %s",
            (q, q, tenant_id, version, sorted(allowed), k)).fetchall()
    return [(r[0], float(r[1])) for r in rows]


def content_hit(conn, tenant_id: str, version: int, text: str, allowed: set[str]) -> bool:
    """True when a card matches a word of `text` that is not a stop word: the `english` column only. The `simple`
    column of fts_search keeps words such as "the", which match almost any description."""
    q = or_tsquery(text)
    if q is None or not allowed:
        return False
    with scoped(conn, tenant_id):
        return conn.execute(
            "SELECT 1 FROM phase_b.member_cards WHERE tenant_id = %s AND model_version = %s AND member_id = ANY(%s) "
            "AND tsv_english @@ to_tsquery('english', unaccent(%s)) LIMIT 1",
            (tenant_id, version, sorted(allowed), q)).fetchone() is not None


def exact_search(conn, tenant_id: str, version: int, text: str, allowed: set[str]) -> list[str]:
    """Members whose name, label or synonym occurs in `text` as a whole word (case-insensitive).
    Longest matched term first."""
    if not allowed or not (text or "").strip():
        return []
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "SELECT member_id, name, label, synonyms FROM phase_b.member_cards "
            "WHERE tenant_id = %s AND model_version = %s AND member_id = ANY(%s)",
            (tenant_id, version, sorted(allowed))).fetchall()
    low = text.casefold()
    found: list[tuple[int, str]] = []
    for mid, name, label, syns in rows:
        best = max(holds_term(low, term) for term in (name, label, *(syns or [])))
        if best:
            found.append((best, mid))
    found.sort(key=lambda x: (-x[0], x[1]))
    return [m for _, m in found]


# The content-word and stemming rules are the ones used by the reviewed synthetic lab.
_STOP = frozenset("the a an of to in on at by for and or with is are was were be we our us i my you your how many much what which who do does did it its this that these those from as not no have has had there their them will would can me".split())


def content_words(text: str) -> set[str]:
    return {re.sub(r"(ing|ed|es|s)$", "", w) if len(w) > 3 else w
            for w in re.findall(r"\w+", text.lower())} - _STOP


def short_name_search(conn, tenant_id: str, version: int, qvec: list[float],
                      allowed: set[str], k: int) -> list[tuple[str, float]]:
    """Maximum similarity of a member's individual names. Policy precedes grouping and LIMIT."""
    if not allowed or k <= 0:
        return []
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "SELECT member_id, MAX(1-(embedding <=> %s::vector)) AS score "
            "FROM phase_b.member_name_vectors WHERE tenant_id=%s AND model_version=%s "
            "AND member_id = ANY(%s) GROUP BY member_id ORDER BY score DESC, member_id LIMIT %s",
            (vec_text(qvec), tenant_id, version, sorted(allowed), k)).fetchall()
    return [(mid, float(score)) for mid, score in rows]


def fuzzy_search(conn, tenant_id: str, version: int, text: str,
                 allowed: set[str], k: int) -> list[tuple[str, float]]:
    """Count long query words with a similar stemmed card word, using pg_trgm."""
    words = sorted(w for w in content_words(text) if len(w) > 3)
    if not words or not allowed or k <= 0:
        return []
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "WITH candidates AS (SELECT member_id, card_text FROM phase_b.member_cards "
            "WHERE tenant_id=%s AND model_version=%s AND member_id = ANY(%s)), "
            "scores AS (SELECT member_id, (SELECT count(*) FROM unnest(%s::text[]) AS q(word) "
            "WHERE EXISTS (SELECT 1 FROM regexp_split_to_table(lower(card_text), '\\W+') AS d(word) "
            "WHERE similarity(q.word, CASE WHEN length(d.word)>3 THEN "
            "regexp_replace(d.word, '(ing|ed|es|s)$', '') ELSE d.word END) >= %s)) AS score "
            "FROM candidates) SELECT member_id, score FROM scores WHERE score>0 "
            "ORDER BY score DESC, member_id LIMIT %s",
            (tenant_id, version, sorted(allowed), words, LIMITS.search_fuzzy_similarity, k)).fetchall()
    return [(mid, float(score)) for mid, score in rows]
