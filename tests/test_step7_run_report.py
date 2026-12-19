"""Step 7 prep tests: per-question run record writer and run report. Synthetic names only."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from phase_b.contracts.response import AnswerCard, TurnMetrics, TurnResponse
from phase_b.db import connect

ROOT = Path(__file__).resolve().parent.parent
NUM_NOTICE = "The summary was withheld because a number in it did not match the data."


def _card(sid, status="ok", route="data", partial=False, reason=None, notice=None):
    return AnswerCard(sub_question_id=sid, question_span="span", route=route, status=status,
                      narrative=None, narrative_notice=notice, how_made=None,
                      not_covered_reason=reason, verdict_target_id=f"vt_{sid}", partial=partial)


def _resp(turn_id, cards, *, calls=2, tool=1, tin=100, tout=50, cost=0.5, stmts=3, hits=1, ms=1000,
          overflow=()):
    m = TurnMetrics(llm_calls=calls, tool_calls=tool, tokens_in=tin, tokens_out=tout, cost_usd=cost,
                    warehouse_statements=stmts, cache_hits=hits, latency_ms=ms,
                    per_step_ms={"b4": 400, "run": 600})
    return TurnResponse(turn_id=turn_id, trace_id="tr", turn_summary=None, answers=cards,
                        overflow_clauses=list(overflow), metrics=m)


@pytest.fixture
def records(tmp_path):
    from phase_b import run_log
    p = tmp_path / "runs.jsonl"
    run_log.write_run_record(p, question_id="q1", question="question one", llm_adapter="adapter_x",
                             llm_model="model_1", tenant_id="t_a",
                             response=_resp("turn1", [_card("s1"), _card("s2", "partial", partial=True),
                                                      _card("s3", "empty")], overflow=["extra clause"]))
    run_log.write_run_record(p, question_id="q2", question="question two", llm_adapter="adapter_x",
                             llm_model="model_1", tenant_id="t_a",
                             response=_resp("turn2", [_card("s4", "clarify", route="clarify"),
                                                      _card("s5", "ok", notice=NUM_NOTICE)],
                                            calls=4, tin=300, tout=100, cost=1.5, ms=3000))
    run_log.write_run_record(p, question_id="q3", question="question three", llm_adapter="adapter_y",
                             llm_model="model_2", tenant_id="t_a",
                             response=_resp("turn3", [_card("s6", "policy_denied"),
                                                      _card("s7", "not_covered", route="not_covered",
                                                            reason="unit_mismatch"),
                                                      _card("s8", "schema_drift")],
                                            calls=1, tin=10, tout=5, cost=0.25, ms=500))
    return p


def test_write_run_record_format(records):
    lines = records.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    r = json.loads(lines[0])
    assert {"question_id", "question", "turn_id", "tenant_id", "llm_adapter", "llm_model", "started_at",
            "metrics", "cards", "overflow_clauses"} <= set(r)
    assert r["metrics"]["llm_calls"] == 2 and r["overflow_clauses"] == ["extra clause"]
    assert set(r["cards"][0]) == {"sub_question_id", "route", "status", "partial", "not_covered_reason",
                                  "narrative_notice", "verdict_target_id"}


def test_record_holds_no_rows_or_sql(tmp_path):
    from phase_b import run_log
    p = tmp_path / "r.jsonl"
    card = _card("s1").model_copy(update={"narrative": "SECRET_NARRATIVE_TEXT"})
    run_log.write_run_record(p, question_id="q", question="qq", llm_adapter="a", llm_model="m",
                             tenant_id="t", response=_resp("t1", [card]))
    assert "SECRET_NARRATIVE_TEXT" not in p.read_text(encoding="utf-8")


def _report(records, **kw):
    from scripts import run_report
    return run_report.build_report(run_report.load_records(records), **kw)


def test_per_question_and_adapter_split(records):
    rep = _report(records)
    q = {r["question_id"]: r for r in rep["questions"]}
    assert q["q1"]["llm_calls"] == 2 and q["q1"]["tokens_in"] == 100 and q["q1"]["cost_usd"] == 0.5
    assert q["q1"]["statements"] == 3 and q["q1"]["latency_ms"] == 1000
    assert q["q1"]["partial"] == 1 and q["q1"]["empty"] == 1 and q["q1"]["overflow_clause_count"] == 1
    assert q["q2"]["clarify_count"] == 1 and q["q2"]["number_check_failures"] == 1
    assert q["q3"]["policy_denials"] == 1 and q["q3"]["schema_drift_errors"] == 1
    assert q["q3"]["not_covered_reasons"] == {"unit_mismatch": 1}
    ad = rep["adapters"]
    assert ad["adapter_x"]["questions"] == 2 and ad["adapter_x"]["llm_calls"] == 6
    assert ad["adapter_x"]["tokens_in"] == 400 and ad["adapter_x"]["cost_usd"] == 2.0
    assert ad["adapter_y"]["questions"] == 1 and ad["adapter_y"]["llm_calls"] == 1
    # rates: cards are 5 for x (3 + 2); empty 1 of 5; number check failures 1 of 5 (cards with a narrative try)
    assert ad["adapter_x"]["rates"]["empty_result_rate"] == pytest.approx(1 / 5)
    assert ad["adapter_x"]["rates"]["number_check_failure_rate"] == pytest.approx(1 / 5)
    assert ad["adapter_x"]["rates"]["partial_rca_rate"] == pytest.approx(1 / 5)


def test_zero_division_safe(tmp_path):
    from phase_b import run_log
    p = tmp_path / "r.jsonl"
    run_log.write_run_record(p, question_id="q", question="qq", llm_adapter="a", llm_model="m",
                             tenant_id="t", response=_resp("t1", []))
    rep = _report(p)
    assert rep["adapters"]["a"]["rates"]["empty_result_rate"] == 0.0


def test_verdicts_ratings_and_db_statements(records, app_conn, pb_db):
    from scripts import run_report
    tenant = "t_a"
    with connect.tenant_scope(app_conn, tenant):
        app_conn.execute("INSERT INTO phase_b.verdicts (tenant_id, verdict_target_id, turn_id, user_id, verdict)"
                         " VALUES (%s,'vt_s1','turn1','u','correct'),(%s,'vt_s2','turn1','u','wrong_number')",
                         (tenant, tenant))
        app_conn.execute("INSERT INTO phase_b.turn_ratings (tenant_id, turn_id, user_id, rating)"
                         " VALUES (%s,'turn1','u',4)", (tenant,))
        app_conn.execute("INSERT INTO phase_b.turn_statements (tenant_id, turn_id, statements) "
                         "VALUES (%s,'turn1',7)", (tenant,))
    rep = run_report.build_report(run_report.load_records(records), dbname=pb_db)
    q = {r["question_id"]: r for r in rep["questions"]}
    assert q["q1"]["verdicts"] == {"correct": 1, "wrong_number": 1}
    assert q["q1"]["unjudged_cards"] == 1
    assert q["q1"]["rating"] == 4.0
    assert q["q1"]["statements"] == 7                 # store count wins over the metrics value
    assert q["q2"]["verdicts"] == {} and q["q2"]["rating"] is None and q["q2"]["statements"] == 3
    assert rep["adapters"]["adapter_x"]["verdicts"] == {"correct": 1, "wrong_number": 1}


def test_out_outside_logs_refused(records, tmp_path, capsys):
    from scripts import run_report
    rc = run_report.main(["--records", str(records), "--out", str(tmp_path / "x")])
    assert rc == 2
    assert not (tmp_path / "x").exists()


def test_out_dotdot_refused(records):
    from scripts import run_report
    assert run_report.main(["--records", str(records), "--out", "logs/../elsewhere"]) == 2


def test_writes_md_and_json_under_logs(records):
    from scripts import run_report
    out = ROOT / "logs" / "run_reports" / f"test_{uuid.uuid4().hex[:8]}"
    try:
        assert run_report.main(["--records", str(records), "--out", str(out)]) == 0
        md, js = Path(f"{out}.md"), Path(f"{out}.json")
        assert md.exists() and js.exists()
        text = md.read_text(encoding="utf-8")
        assert "llm_calls" in text and "adapter_x" in text and "Definitions" in text
        assert "question one" in text            # question text allowed in the local log
        assert json.loads(js.read_text(encoding="utf-8"))["adapters"]["adapter_y"]["questions"] == 1
    finally:
        for s in (".md", ".json"):
            Path(f"{out}{s}").unlink(missing_ok=True)
