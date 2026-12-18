"""Phase B settings and limits. No number lives in code outside this file."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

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

LLM_ADAPTER = os.environ.get("LLM_ADAPTER", "claude_agent_sdk_test")
MODEL_B4_PLAN = os.environ.get("MODEL_B4_PLAN", "claude-sonnet-5-5")
MODEL_B11_WHY = os.environ.get("MODEL_B11_WHY", "claude-sonnet-5-5")
MODEL_B12_NARRATE = os.environ.get("MODEL_B12_NARRATE", "claude-haiku-5-5")
MODEL_TURN_SUMMARY = os.environ.get("MODEL_TURN_SUMMARY", "claude-haiku-5-5")
# no keys -> local no-op/JSONL mode (exporter built in Step 4f)
LANGFUSE_ENABLED = bool(
    os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")
)
MODEL_ESCALATION = os.environ.get("MODEL_ESCALATION") or None


# v1 is English-only (owner decision). Used by the S2 short-code rule (spec 5.2 step 4).
ENGLISH_STOP_WORDS = frozenset(
    "a an and are as at be by do for from go he i if in is it me my no not of on or so the to "
    "up us we".split())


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
    max_why_narrative_tokens: int = 250
    max_synthesis_tokens: int = 80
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
    rrf_k: int = 60
    # provisional; re-calibrated on the real client model in Step 7
    small_catalog_max_members: int = 120
    not_covered_min_cosine: float = 0.70
    # spec 4.5 loader checks (Step 1)
    loader_sample_rows: int = 1000      # rows per sampled check when loader_sampling is true
    # spec 16 amendment 9: the S1 loader's own per-statement cap (full-table checks);
    # question-time queries keep per_query_timeout_seconds
    loader_statement_timeout_seconds: int = 300
    # spec 7.3, 7.4 gateway (B9) and result cache (S5); provisional; owner to confirm (step 3a)
    gateway_row_limit: int = 1000
    result_cache_ttl_minutes: int = 30
    session_ttl_minutes: int = 30
    clarify_ttl_minutes: int = 30
    # data-proof runner (scripts/run_proofs.py): scan queries on large tables need more time
    proof_query_timeout_seconds: int = 300
    proof_total_statements: int = 200


LIMITS = Limits()
