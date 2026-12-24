"""S2: the value index (spec 5.2 step 4, 5.3).

Routes for a dimension:
- excluded: PII (mask / hide). Never in S2, never looked up.
- live: lookup_mode live; more distinct values than `cardinality_cap` (decided at build time and
  stored in `s2_routes`); a dataset governed by a non-equality grant (neq, not_in, gte, lte,
  between) or by any deny rule (v1: fail safe).
- indexed: the rest. Dimensions of a governed dataset carry policy tags (eq / in grants only):
  {"<dataset>.<grant column>": [grant column values seen with this value]}.

A column with value meanings is indexed by its business words. The tags of a word are those of all its stored values;
the tags of each stored value stand apart under `_STORED`, because a user who may not see a code must not learn from
the word that the code exists (VAL-14, VAL-23).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Literal, Protocol

from psycopg.types.json import Jsonb

from phase_b.config import ENGLISH_STOP_WORDS, LIMITS
from phase_b.contracts.user import UserContext
from phase_b.index import policy
from phase_b.index.scope import scoped
from phase_b.s1 import value_meaning
from phase_b.s1.errors import ReadOnlyViolation

Route = Literal["indexed", "live", "excluded"]

_WORD = re.compile(r"\w+")
_STORED = "stored"      # key in policy_tags: {match form of a stored value: its tags}; a grant key always has a dot


class LookupRefused(Exception):
    def __init__(self, code: str, dimension_id: str):
        self.code, self.dimension_id = code, dimension_id
        super().__init__(f"{code}: {dimension_id}")


class LookupFailed(Exception):
    """The values could not be read (a statement failed or was refused). Never the same as "no value matches"."""

    def __init__(self, code: str, dimension_id: str):
        self.code, self.dimension_id = code, dimension_id
        super().__init__(f"{code}: {dimension_id}")


# ---------- normalisation ----------
def _norm_chars(text: str) -> tuple[str, list[int]]:
    """NFKD, accents removed, casefolded, runs of white space collapsed to one space.
    Returns the text and, for each output character, the index of its source character."""
    out: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKD", ch):
            if unicodedata.combining(c):
                continue
            for c2 in c.casefold():
                if c2.isspace():
                    if out and out[-1] == " ":
                        continue
                    c2 = " "
                out.append(c2)
                idx.append(i)
    return "".join(out), idx


def normalize(text: str) -> str:
    return _norm_chars(text)[0].strip()


# ---------- routing ----------
def _static_route(info: policy.ModelInfo, dimension_id: str) -> Route:
    ext = info.dim_ext.get(dimension_id)
    if ext is None or info.kinds.get(dimension_id) != "dimension":
        return "excluded"
    if info.personal.kind(dimension_id) != "allow":
        return "excluded"
    if ext.lookup_mode == "live":
        return "live"
    ds = info.dataset_of(dimension_id)
    if info.deny_by_ds.get(ds):
        return "live"
    if any(info.personal.protected(f"{ds}.{g.column}") for g in info.grants_by_ds.get(ds, [])):
        return "live"                       # PRV-11: the policy tags of the index would hold person keys
    if any(g.op in policy.NON_EQUALITY_OPS for g in info.grants_by_ds.get(ds, [])):
        return "live"
    return "indexed"


def route(model, dimension_id: str, *, conn=None, tenant_id: str | None = None,
          version: int | None = None) -> Route:
    """Where values of a dimension come from. With `conn`, a route stored at build time
    (cardinality_cap) is applied too."""
    info = policy.get_model(model)
    r = _static_route(info, dimension_id)
    if r == "indexed" and conn is not None:
        with scoped(conn, tenant_id):
            row = conn.execute(
                "SELECT route FROM phase_b.s2_routes WHERE tenant_id = %s AND model_version = %s "
                "AND dimension_id = %s", (tenant_id, version, dimension_id)).fetchone()
        if row:
            return row[0]
    return r


# ---------- build ----------
@dataclass
class BuildReport:
    rows: dict[str, int] = field(default_factory=dict)        # indexed dimension -> rows written
    live: dict[str, str] = field(default_factory=dict)        # dimension -> reason
    excluded: list[str] = field(default_factory=list)

    @property
    def rows_written(self) -> int:
        return sum(self.rows.values())


def build_value_index(app_conn, tenant_id: str, version: int, model, runner) -> BuildReport:
    """Replace the S2 rows of (tenant, version). Values are read through `runner` (read-only)."""
    info = policy.get_model(model)
    dialect = getattr(runner, "dialect", "postgres")
    report = BuildReport()
    inserts: list[tuple] = []
    routes: list[tuple] = []
    for mid, kind in info.kinds.items():
        if kind != "dimension":
            continue
        r = _static_route(info, mid)
        if r == "excluded":
            report.excluded.append(mid)
            continue
        if r == "live":
            report.live[mid] = "static"
            continue
        ext = info.dim_ext[mid]
        ds = info.dataset_of(mid)
        meanings = value_meaning.of(info, mid)
        table, raw = info.table(ds), info.expr(mid)
        expr = value_meaning.business_sql(raw, meanings, dialect)
        tags: dict[str, dict[str, set[str]]] = {}
        stored_tags: dict[str, dict[str, dict[str, set[str]]]] = {}
        code = f", {raw}" if meanings else ""
        grant_cols = sorted({g.column for g in info.grants_by_ds.get(ds, [])})
        try:        # every statement of the dimension, before any of its rows is kept: never half indexed
            (count,) = runner.run(f"SELECT COUNT(DISTINCT {expr}) FROM {table}")[0]
            if count > ext.cardinality_cap:
                report.live[mid] = "cardinality_cap"
                routes.append((tenant_id, version, mid, "live", "cardinality_cap"))
                continue
            values = [str(v[0]) for v in runner.run(
                f"SELECT DISTINCT {expr} FROM {table} WHERE {expr} IS NOT NULL")]
            for col in grant_cols:
                gexpr = info.expr(f"{ds}.{col}")
                for v, g, *stored in runner.run(
                        f"SELECT DISTINCT {expr}, {gexpr}{code} FROM {table} "
                        f"WHERE {expr} IS NOT NULL AND {gexpr} IS NOT NULL"):
                    tags.setdefault(str(v), {}).setdefault(f"{ds}.{col}", set()).add(str(g))
                    if stored and str(v) in meanings:
                        stored_tags.setdefault(str(v), {}).setdefault(value_meaning.match_form(str(stored[0])), {}) \
                            .setdefault(f"{ds}.{col}", set()).add(str(g))
        except ReadOnlyViolation as e:
            if e.code != "statement_timeout":     # a used-up budget and every other error stop the build
                raise
            report.live[mid] = "statement_timeout"
            routes.append((tenant_id, version, mid, "live", "statement_timeout"))
            continue
        governed = ds in info.grants_by_ds
        n = 0
        for v in dict.fromkeys(values):
            if not v.strip():
                continue
            t = None
            if governed:
                seen = tags.get(v, {})   # every grant column gets a key: empty = fail closed
                t = {f"{ds}.{c}": sorted(seen.get(f"{ds}.{c}", ())) for c in grant_cols}
                if v in stored_tags:
                    t[_STORED] = {form: {k: sorted(gs) for k, gs in by_col.items()}
                                  for form, by_col in stored_tags[v].items()}
            inserts.append((
                tenant_id, version, mid, v, Jsonb(t) if t is not None else None, normalize(v),
                ext.allow_short_codes and len(v) == LIMITS.short_code_length))
            n += 1
        report.rows[mid] = n
    with scoped(app_conn, tenant_id):
        for table in ("value_index", "s2_routes"):
            app_conn.execute(
                f"DELETE FROM phase_b.{table} WHERE tenant_id = %s AND model_version = %s",
                (tenant_id, version))
        with app_conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO phase_b.value_index (tenant_id, model_version, dimension_id, value,"
                " policy_tags, norm, is_short_code) VALUES (%s, %s, %s, %s, %s, %s, %s)", inserts)
            cur.executemany(
                "INSERT INTO phase_b.s2_routes (tenant_id, model_version, dimension_id, route,"
                " reason) VALUES (%s, %s, %s, %s, %s)", routes)
    invalidate(app_conn, tenant_id, version)
    return report


# ---------- the in-memory matcher ----------
@dataclass(frozen=True)
class ValueHit:
    dimension_id: str
    value: str
    start: int
    end: int


@dataclass
class _Entry:
    dimension_id: str
    value: str
    tags: dict | None
    short: bool


def _tags_of_code(tags: dict | None, code: str) -> dict | None:
    """The policy tags of one stored value of a word. Without tags of its own it is hidden from a limited user."""
    return None if tags is None else tags.get(_STORED, {}).get(value_meaning.match_form(code), {})


def _with_codes(rows, info: policy.ModelInfo):
    """Each index row, and for a business word one row for each of its stored values: the code finds the word."""
    for dim, value, norm, short, tags in rows:
        yield dim, value, norm, value if short else None, tags
        for code in value_meaning.of(info, dim).get(value, []):
            is_short = info.dim_ext[dim].allow_short_codes and len(code) == LIMITS.short_code_length
            yield dim, value, normalize(code), code if is_short else None, _tags_of_code(tags, code)


class _Matcher:
    def __init__(self, rows):
        self.by_norm: dict[str, list[_Entry]] = {}
        self.short_by_value: dict[str, list[_Entry]] = {}
        self.max_len = 0
        for dim, value, norm, short, tags in rows:
            e = _Entry(dim, value, tags, short is not None)
            if e.short:
                self.short_by_value.setdefault(short, []).append(e)
            if norm and len(norm) >= LIMITS.min_value_match_length:
                self.by_norm.setdefault(norm, []).append(e)
                self.max_len = max(self.max_len, len(norm))


_MATCHERS: dict[tuple, _Matcher] = {}


def _key(conn, tenant_id, version):
    return (conn.info.dbname, tenant_id, version)


def invalidate(conn, tenant_id: str, version: int) -> None:
    _MATCHERS.pop(_key(conn, tenant_id, version), None)


def _matcher(conn, tenant_id: str, version: int, info: policy.ModelInfo) -> _Matcher:
    key = _key(conn, tenant_id, version)
    m = _MATCHERS.get(key)
    if m is None:
        with scoped(conn, tenant_id):
            rows = conn.execute(
                "SELECT dimension_id, value, norm, is_short_code, policy_tags "
                "FROM phase_b.value_index WHERE tenant_id = %s AND model_version = %s",
                (tenant_id, version)).fetchall()
        m = _MATCHERS[key] = _Matcher(_with_codes(rows, info))
    return m


def scan(conn, tenant_id: str, version: int, text: str, code_tokens: list[str], model,
         user: UserContext) -> list[ValueHit]:
    """Dimension values found in `text`: exact, longest first, on word boundaries.

    Only indexed dimensions the user may see, and only values the user may see (policy tags).
    Values shorter than `min_value_match_length` match only for dimensions with
    `allow_short_codes`: exact, case-sensitive, whole word, never a stop word."""
    info = policy.get_model(model)
    m = _matcher(conn, tenant_id, version, info)
    members = policy.allowed_members(info, user)
    ok_dim: dict[str, bool] = {}

    def usable(e: _Entry) -> bool:
        d = e.dimension_id
        if d not in ok_dim:
            ok_dim[d] = d in members and route(info, d) == "indexed"
        return ok_dim[d] and policy.value_visible(e.tags, info, user, d)

    candidates: dict[tuple[int, int], list[_Entry]] = {}
    ntext, idx = _norm_chars(text)
    n = len(ntext)
    starts = [i for i in range(n) if _is_word(ntext[i]) and (i == 0 or not _is_word(ntext[i - 1]))]
    ends = [i for i in range(1, n + 1)
            if _is_word(ntext[i - 1]) and (i == n or not _is_word(ntext[i]))]
    for s in starts:
        for e in ends:
            if e <= s:
                continue
            if e - s > m.max_len:
                break
            entries = [x for x in m.by_norm.get(ntext[s:e], []) if usable(x)]
            if entries:
                candidates.setdefault((idx[s], idx[e - 1] + 1), []).extend(entries)
    for tok in _WORD.finditer(text):
        t = tok.group()
        if len(t) == LIMITS.short_code_length and t not in ENGLISH_STOP_WORDS:
            entries = [x for x in m.short_by_value.get(t, []) if usable(x)]
            if entries:
                candidates.setdefault((tok.start(), tok.end()), []).extend(entries)

    hits: list[ValueHit] = []
    taken: list[tuple[int, int]] = []
    for (s, e), entries in sorted(candidates.items(), key=lambda kv: (-(kv[0][1] - kv[0][0]), kv[0][0])):
        if any(s < te and ts < e for ts, te in taken):
            continue
        taken.append((s, e))
        seen = set()
        for x in entries:
            if (x.dimension_id, x.value) not in seen:
                seen.add((x.dimension_id, x.value))
                hits.append(ValueHit(x.dimension_id, x.value, s, e))
    seen = {(h.dimension_id, h.value) for h in hits}
    for tok in code_tokens:
        entries = [x for x in m.by_norm.get(normalize(tok), []) if not x.short]
        entries += [x for x in m.short_by_value.get(tok, [])]
        for x in entries:
            if (x.dimension_id, x.value) in seen or not usable(x):
                continue
            seen.add((x.dimension_id, x.value))
            pos = text.find(tok)
            hits.append(ValueHit(x.dimension_id, x.value, pos, pos + len(tok) if pos >= 0 else -1))
    return sorted(hits, key=lambda h: (h.start, h.dimension_id, h.value))


def _is_word(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


# ---------- live lookup (stub until the Cube wiring in Step 3b) ----------
class LiveLookup(Protocol):
    def lookup(self, dimension_id: str, search_term: str, user: UserContext) -> list[str]: ...


class StubLiveLookup:
    """Returns configured values and records every call."""

    def __init__(self, values: dict[str, list[str]] | None = None):
        self.values = values or {}
        self.calls: list[tuple[str, str, UserContext]] = []

    def lookup(self, dimension_id: str, search_term: str, user: UserContext) -> list[str]:
        self.calls.append((dimension_id, search_term, user))
        return list(self.values.get(dimension_id, []))


def word_of(info: policy.ModelInfo, user: UserContext, dimension_id: str, term: str, *,
            conn, tenant_id: str, version: int) -> str | None:
    """The business word for `term`; `term` itself when it is no stored code. None: a code that this user may not see,
    or whose right cannot be checked. The caller then goes on as with a word that does not exist (VAL-14, VAL-23)."""
    word = value_meaning.to_word(value_meaning.of(info, dimension_id), term)
    if value_meaning.match_form(word) == value_meaning.match_form(term) \
            or policy.value_predicates(info, user, dimension_id) is None:
        return word
    if route(info, dimension_id, conn=conn, tenant_id=tenant_id, version=version) != "indexed":
        return None
    with scoped(conn, tenant_id):
        row = conn.execute(
            "SELECT policy_tags FROM phase_b.value_index WHERE tenant_id = %s AND model_version = %s "
            "AND dimension_id = %s AND value = %s", (tenant_id, version, dimension_id, word)).fetchone()
    visible = row is not None and policy.value_visible(_tags_of_code(row[0], term), info, user, dimension_id)
    return word if visible else None


def lookup_values(dimension_id: str, term: str, model, user: UserContext, live: LiveLookup, *,
                  conn, tenant_id: str, version: int, limit: int = LIMITS.live_lookup_limit,
                  limits=LIMITS) -> list[str]:
    """The B4 tool path (`get_dimension_values`): live dimensions go to `live`; indexed ones are
    read from S2 (pg_trgm similarity allowed here); excluded ones are refused."""
    info = policy.get_model(model)
    if dimension_id not in policy.allowed_members(info, user):
        raise LookupRefused("dimension_not_allowed", dimension_id)
    r = route(info, dimension_id, conn=conn, tenant_id=tenant_id, version=version)
    if r == "excluded":
        raise LookupRefused("dimension_excluded", dimension_id)
    word = word_of(info, user, dimension_id, term, conn=conn, tenant_id=tenant_id, version=version)
    term = term if word is None else word
    if r == "live":
        return list(live.lookup(dimension_id, term, user))[:limit]
    q = normalize(term)
    grants = policy.value_predicates(info, user, dimension_id)
    visible_sql, visible_params = "TRUE", []
    if grants is not None:           # the policy filter is in the WHERE, before ORDER BY / LIMIT
        grants = [(k, v) for k, v in grants if v]
        if not grants:
            return []
        parts = []
        for key, vals in grants:
            parts.append("((policy_tags -> %s) ?| %s::text[])")
            visible_params += [key, sorted(vals)]
        visible_sql = "(" + " OR ".join(parts) + ")"
    with scoped(conn, tenant_id):
        rows = conn.execute(
            "SELECT value FROM phase_b.value_index "
            "WHERE tenant_id = %s AND model_version = %s AND dimension_id = %s "
            "AND (position(%s in norm) > 0 OR similarity(norm, %s) > %s) AND " + visible_sql +
            " ORDER BY (norm = %s) DESC, similarity(norm, %s) DESC, value LIMIT %s",
            (tenant_id, version, dimension_id, q, q, limits.suggestion_min_similarity,
             *visible_params, q, q, limit)).fetchall()
    return [r[0] for r in rows]
