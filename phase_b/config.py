"""Phase B settings and limits. No number lives in code outside this file."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, get_args

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

ADMIN_DSN = os.environ["STORE_DSN"]
APP_ROLE = "phase_b_app"
OWNER_ROLE = "phase_b_owner"
APP_PASSWORD = os.environ.get("PHASE_B_APP_PASSWORD")  # required; no default
DEV_DB = "phase_b_dev"

EMBEDDING_MODEL = "bge-small"
EMBEDDING_DIM = 384
EMBEDDING_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

# Local re-ranker of the retrieval hits (flow/b3_rerank.py). Platform settings, not per tenant. The model runs on this
# machine from the local model cache; it is never downloaded while the service runs.
RERANK_ENABLED = os.environ.get("PHASE_B_RERANK", "on") != "off"
RERANK_MODEL = os.environ.get("PHASE_B_RERANK_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2")
# "always_search" (default, owner decision): the joined search and the re-ranker choose the members of every catalog
# (a weak search on a small one still sends it whole). "whole_when_small", for comparison only: a catalog of at most
# small_catalog_max_members is always sent whole.
CatalogMode = Literal["whole_when_small", "always_search"]
CATALOG_MODE: CatalogMode = os.environ.get("PHASE_B_CATALOG_MODE", "always_search")
if CATALOG_MODE not in get_args(CatalogMode):
    raise RuntimeError("PHASE_B_CATALOG_MODE must be whole_when_small or always_search")

LLM_ADAPTER = os.environ.get("LLM_ADAPTER", "claude_agent_sdk_test")
MODEL_B4_PLAN = os.environ.get("MODEL_B4_PLAN", "claude-sonnet-5-5")
MODEL_B11_WHY = os.environ.get("MODEL_B11_WHY", "claude-sonnet-5-5")
MODEL_B12_NARRATE = os.environ.get("MODEL_B12_NARRATE", "claude-haiku-5-5")
MODEL_TURN_SUMMARY = os.environ.get("MODEL_TURN_SUMMARY", "claude-haiku-5-5")
# no keys -> local no-op/JSONL mode (exporter built in Step 4f)
LANGFUSE_ENABLED = bool(
    os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")
)
# How the writer states a number (v1.1 spec 7.5). "free": the LLM writes it, code checks it. "markers": the LLM writes
# {f1}, code writes the number; the filled text gets the same check. The owner chooses; then the other one is removed.
NumberStyle = Literal["markers", "free"]
NUMBER_STYLE: NumberStyle = os.environ.get("PHASE_B_NUMBER_STYLE", "free")
if NUMBER_STYLE not in get_args(NumberStyle):
    raise RuntimeError("PHASE_B_NUMBER_STYLE must be markers or free")
MODEL_ESCALATION = os.environ.get("MODEL_ESCALATION") or None


# CAP-5: features of the capability table (engine/capabilities.py) that are turned off, by the short name of their
# refusal code, separated by commas, for example "share". Each one then refuses with its code. Default: none.
FEATURES_OFF = frozenset(n.strip() for n in os.environ.get("PHASE_B_FEATURES_OFF", "").split(",") if n.strip())


@dataclass(frozen=True)
class ModelPrice:
    """USD per MILLION tokens (input and output are billed apart)."""
    input: float
    output: float


# Q6 (owner 19 Dec 2026): one price table; cost_usd is always computed from it (phase_b/llm/cost.py).
# Units: USD per million tokens. OWNER TO CONFIRM every value below (placeholders, not checked
# against the provider price list).
MODEL_PRICES_USD_PER_MTOK: dict[str, ModelPrice] = {
    "claude-sonnet-5-5": ModelPrice(input=3.0, output=15.0),   # owner to confirm
    "claude-haiku-5-5": ModelPrice(input=1.0, output=5.0),     # owner to confirm
}


def _check_prices() -> None:
    """Fail closed at load: a configured model with no price would report a false cost of 0."""
    for name, model in (("MODEL_B4_PLAN", MODEL_B4_PLAN), ("MODEL_B11_WHY", MODEL_B11_WHY),
                        ("MODEL_B12_NARRATE", MODEL_B12_NARRATE),
                        ("MODEL_TURN_SUMMARY", MODEL_TURN_SUMMARY),
                        ("MODEL_ESCALATION", MODEL_ESCALATION)):
        if model is not None and model not in MODEL_PRICES_USD_PER_MTOK:
            raise RuntimeError(f"{name}={model}: no entry in MODEL_PRICES_USD_PER_MTOK (config.py)")


_check_prices()

# B0 token check (Step 4a): asymmetric algorithms only
JWT_ALGORITHMS = ("RS256", "ES256")
# Read by B0 at call time (never cached at import); unset or blank -> AuthConfigError (fail closed).
JWT_AUDIENCE_ENV = "PHASE_B_JWT_AUDIENCE"
JWT_ISSUER_ENV = "PHASE_B_JWT_ISSUER"
# Required secret: HMAC-SHA256 key for the claimed tenant in auth_refused audit rows. No default.
AUDIT_HMAC_KEY_ENV = "PHASE_B_AUDIT_HMAC_KEY"
# Owner 19 Dec: shorter -> AuthConfigError. Counted in BYTES after strict UTF-8 encoding, not chars.
AUDIT_HMAC_KEY_MIN_BYTES = 32
# Owner 19 Dec: a verified tenant_id must match this (whole string), else B0 refuses
# "bad_tenant_id". No ':' so the `{tenant_id}:` thread-id prefix (plan, Step 0) stays unambiguous.
TENANT_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
JWT_PUBLIC_KEY = os.environ.get("PHASE_B_JWT_PUBLIC_KEY")
# PAGE-7: address of the onboarding screens; unset: the UI shows no link
ONBOARDING_URL = os.environ.get("PHASE_B_ONBOARDING_URL") or None


# v1 is English-only (owner decision). Used by the S2 short-code rule (spec 5.2 step 4).
ENGLISH_STOP_WORDS = frozenset(
    "a an and are as at be by do for from go he i if in is it me my no not of on or so the to "
    "up us we".split())
# TXT-9: words of a question that asks for more than a short answer. English, as the product.
EXPLANATION_WORDS = ("explain", "in detail", "detailed", "elaborate", "describe", "interpret", "walk me through",
                     "tell me more", "what does it mean", "what does this mean")


@dataclass(frozen=True)
class Limits:
    # spec 7.2
    max_sub_questions: int = 3
    max_why_sub_questions: int = 1
    max_planned_queries_per_card: int = 4
    max_total_warehouse_statements_per_turn: int = 12
    max_parallel_warehouse_statements: int = 3
    lookup_base: int = 3
    lookup_per_extra: int = 1
    lookup_max: int = 5
    max_kpi_cards_per_card: int = 4
    max_charts_per_card: int = 3
    max_charts_per_turn: int = 6
    max_narrative_tokens_per_card: int = 180
    max_explained_narrative_tokens_per_card: int = 320   # TXT-9: the user asks for an explanation; provisional, owner to confirm
    max_why_narrative_tokens: int = 250
    max_synthesis_tokens: int = 80
    # spec 9.1: rows of a run in the B12 prompt (headline row + key rows); step 4e, owner to confirm
    narrative_prompt_rows: int = 3
    max_facts_per_card: int = 60          # TXT-4: facts given to the writer; provisional, owner to confirm
    # the texts write a number from this size with the tenant's scale ("12.3 K"), a smaller one in full ("1,234");
    # provisional, owner to confirm
    compact_numbers_from: int = 10_000
    # scripts/compare_text_methods.py makes no further LLM call when this much is spent; provisional, owner to confirm
    compare_text_max_cost_usd: float = 0.50
    # TXT-15: "half", "twice" and "more than N" are right within this part of the stated amount (half: 0.45 to 0.55);
    # provisional, owner to confirm
    comparison_tolerance: float = 0.10
    # a longer text is refused before it is checked: the check of a long text is slow; provisional, owner to confirm
    max_checked_text_chars: int = 3000
    check_words_before_chars: int = 200     # how far before a number its words are read
    distinct_values_limit: int = 100
    # spec 5.2
    max_approved_examples: int = 3
    min_value_match_length: int = 3
    short_code_length: int = 2
    # spec 5.3
    live_lookup_limit: int = 50
    live_lookup_timeout_seconds: int = 5
    # spec 6
    max_tool_steps: int = 6
    max_llm_calls: int = 8
    max_tokens: int = 30000
    max_wall_clock_seconds: int = 45
    per_query_timeout_seconds: int = 10
    llm_call_timeout_seconds: int = 30  # spec L6, owner Q3 18 Dec
    llm_answer_turns: int = 2  # SDK max_turns = lookup_max + this (final answer + StructuredOutput)
    llm_log_name_max_chars: int = 100      # refused tool name kept in ToolCall / LLMError detail
    llm_error_detail_max_chars: int = 200  # first validation-error line kept in LLMError detail
    rrf_k: int = 60
    recall_measure_k: int = 5  # declared measure: partial-name recall@k
    # B4 tools (Step 4a)
    catalog_search_k: int = 20
    tool_term_max_chars: int = 200
    catalog_max_results: int = 10
    # ASK-6: size of the context pack with its measure definitions in the B4 user prompt; provisional, owner to
    # confirm. Tokens are estimated from the length of the JSON.
    context_max_tokens: int = 8000
    chars_per_token: int = 4
    # provisional; re-calibrated on the real client model in Step 7
    small_catalog_max_members: int = 120
    not_covered_min_cosine: float = 0.70
    # re-ranker: how many hits of the joined search it orders, and its time limit; provisional, owner to confirm
    rerank_candidates: int = 20
    rerank_timeout_ms: int = 2000
    # catalog_mode "always_search": members taken from the search before the adding rules (views are not counted,
    # exact name matches are always taken); provisional, owner to confirm
    search_chosen_max_members: int = 15
    search_list_size: int = 60
    search_area_count: int = 3
    search_breadth_areas: int = 10
    search_breadth_measures: int = 3
    search_short_words: int = 4
    search_fuzzy_similarity: float = 0.45
    search_fuzzy_bonus: float = 0.05
    search_fuzzy_evidence_words: int = 2  # one fuzzy word alone cannot override the cosine gate
    search_area_request_max: int = 2
    # spec 4.5 loader checks (Step 1)
    loader_sample_rows: int = 1000      # rows per sampled check when loader_sampling is true
    # spec 16 amendment 9: the S1 loader's own per-statement cap (full-table checks);
    # question-time queries keep per_query_timeout_seconds
    loader_statement_timeout_seconds: int = 300
    # spec 7.3, 7.4 gateway (B9) and result cache (S5); provisional; owner to confirm (step 3a)
    gateway_row_limit: int = 1000
    result_cache_ttl_minutes: int = 30
    session_ttl_minutes: int = 30
    max_turns_for_llm: int = 5                  # provisional: the newest turns that the planner sees
    clarify_ttl_minutes: int = 30
    # step 4c, owner 19 Dec: turn_statements rows (shared per-turn statement count) older than this are
    # deleted (turn_counter.cleanup); must be far above max_wall_clock_seconds. Provisional; owner to confirm.
    turn_statements_ttl_hours: int = 24
    # spec 3.1 B5, 12 open current period (owner Q4, step 4b): B5 asks whether the earlier year is
    # meant only in the first N days of a period and only when the question names no year
    open_period_clarify_days: int = 7
    # semi-additive inner query row cap (engine, step 3c); provisional; owner to confirm. Must not exceed Cube's
    # maximum row limit (CUBEJS_DB_QUERY_LIMIT = rule_inner_cap), or Cube rejects the inner query.
    semi_additive_inner_cap: int = 50_000
    # rows of each inner query of a calculated rule: one for each entity and period; they stay in the database. Cube's
    # own maximum is set to the same number (engine/cube/process.py). Provisional; owner to confirm.
    rule_inner_cap: int = 1_000_000
    # data-proof runner (scripts/run_proofs.py): scan queries on large tables need more time
    proof_query_timeout_seconds: int = 300
    proof_total_statements: int = 200
    # Step 4a: test helpers (mint_test_token default life; scripts/measure_partial_recall.py)
    test_token_ttl_seconds: int = 300
    recall_measure_query_budget: int = 500
    # Step 4d (owner-approved): share chart shows at most N slices; value suggestions (S2
    # get_dimension_values) need at least this pg_trgm similarity
    max_share_slices: int = 7
    suggestion_min_similarity: float = 0.3
    # new UI (spec block EF, UI-15 and Q-6)
    history_page_size: int = 20
    standard_view_period_days: int = 30    # SAV-11: the period of a standard view
    turn_page_size: int = 10
    max_blocks_per_board: int = 12
    max_boards: int = 50
    max_watch_rules: int = 20
    heatmap_max_columns: int = 31
    heatmap_max_rows: int = 12
    scatter_min_points: int = 3
    search_max_chars: int = 200
    board_title_max_chars: int = 50
    verdict_note_max_chars: int = 500


LIMITS = Limits()
