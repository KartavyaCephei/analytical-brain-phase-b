"""v1.0-rc final-run preparation: hand-count parsing, number match, the measures file written BEFORE the run,
the turn table, the run command. No LLM, no database. Synthetic text only (no client facts)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import e2e_checks as ck
from scripts import e2e_final_run as fr
from tests import e2e_target as tgt
from tests.test_e2e_flow_checks import card, resp

MD = """# Hand counts (synthetic)

| Item | Value |
|---|---|
| October 2026 total of measure_a | 1,23,456.50 |
| Full year 2025 total of measure_a | 12,34,567 |
| Note | no number here |
Count for September 2026: 4,500
"""


def test_hand_counts_are_parsed_as_label_and_number():
    pairs = dict(ck.parse_hand_counts(MD))
    assert pairs["October 2026 total of measure_a"] == 123456.5
    assert pairs["Full year 2025 total of measure_a"] == 1234567.0
    assert pairs["Count for September 2026"] == 4500.0
    assert "Note" not in pairs


def test_pick_finds_the_october_and_the_full_year_entries():
    pairs = ck.parse_hand_counts(MD)
    assert ck.pick(pairs, r"oct\w*\s+2026")[1] == 123456.5
    assert ck.pick(pairs, r"full[\s-]*year")[1] == 1234567.0
    assert ck.pick(pairs, r"no such label") is None


def test_the_answer_number_is_the_first_value_of_the_first_visual():
    from phase_b.contracts.run import VisualData, VisualSpec
    spec = VisualSpec(kind="kpi_card", run_ids=["r"], title="T", subtitle="", measure="v.m", priority=1,
                      data=VisualData(columns=["v.m"], rows=[[123456.5]]))
    assert ck.first_number(resp(card(kpi_cards=[spec]))) == 123456.5
    assert ck.first_number(resp(card())) is None


def test_numbers_match_to_the_display_decimals():
    assert ck.numbers_match(123456.504, 123456.5, places=2)
    assert not ck.numbers_match(123456.7, 123456.5, places=2)
    assert ck.numbers_match(1234567.0, 1234567, places=0)


def test_the_target_seam_defaults_to_the_synthetic_questions(monkeypatch):
    monkeypatch.delenv("PHASE_B_E2E_QUESTIONS_FILE", raising=False)
    assert "measure_a" in tgt.questions()["total"]


def test_questions_can_come_from_a_file_outside_the_repo(monkeypatch, tmp_path):
    f = tmp_path / "q.json"
    f.write_text(json.dumps({"total": "custom total question"}), encoding="utf-8")
    monkeypatch.setenv("PHASE_B_E2E_QUESTIONS_FILE", str(f))
    q = tgt.questions()
    assert q["total"] == "custom total question" and q["breakdown"]      # the rest keeps its default


def test_measures_are_written_before_the_run(tmp_path):
    out = fr.prepare(tmp_path / "20261221_000000_v1rc")
    text = (out / "measures.md").read_text(encoding="utf-8")
    for m in ("route", "outcome", "narrative present", "notice", "LLM calls", "statements", "latency", "cost"):
        assert m in text
    assert "no pass/fail on answers" in text.lower()
    assert not (out / "turns.md").exists()


def test_the_turn_table_has_the_measures_and_no_verdict_column():
    r = resp(card(), llm_calls=2, warehouse_statements=1, latency_ms=900, cost_usd=0.0123)
    table = fr.turn_table([("simple_total", r)])
    head = table.splitlines()[0].lower()
    for m in ("route", "outcome", "narrative", "notice", "llm calls", "statements", "latency", "cost"):
        assert m in head
    assert "pass" not in head and "correct" not in head
    assert "| simple_total | data | ok | y |" in table


def test_the_run_command_is_admin_only_and_sets_the_output_dir(tmp_path):
    env, cmd = fr.command(tmp_path / "run_v1rc", hand_counts="hc.md", questions="q.json")
    assert env["PHASE_B_LIVE_LLM"] == "1" and env["PHASE_B_E2E_ROLE"] == "admin"
    assert env["PHASE_B_E2E_OUT_DIR"].endswith("run_v1rc")
    assert env["PHASE_B_E2E_HAND_COUNTS"] == "hc.md" and env["PHASE_B_E2E_QUESTIONS_FILE"] == "q.json"
    assert "tests/test_e2e_live_flow.py" in cmd and "tests/test_e2e_live_date.py" in cmd


def test_the_run_output_dir_is_under_logs_and_ends_v1rc():
    out = fr.default_out()
    assert out.name.endswith("_v1rc") and out.parent.name == "e2e" and out.parent.parent.name == "logs"
