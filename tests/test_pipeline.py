import json
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

import fake_llm
from agents.workflow import Workflow
from screen.__main__ import read_folder, write_outputs
from agents.arithmetic import requirement_verdict
from screen.trace import build_events

ROOT = Path(__file__).resolve().parent.parent
NAMES = ["Avery Chen", "Bruno Alves", "Chioma Obi", "Dmitri Volkov", "Elena Park", "Farah Haddad"]


@pytest.fixture()
def folder(tmp_path):
    target = tmp_path / "screen"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "make_sample.py"), str(target)], check=True, capture_output=True)
    return target


def screen(folder, settings=None):
    """Runs the Workflow agent in this process, as CanyonOS would, with the fake model."""
    fake_llm.CALLS.clear()
    result = json.loads(json.dumps(Workflow().screen(**read_folder(folder), settings=settings or {})))
    write_outputs(folder, result, [], "local")
    return result


def test_first_run_writes_every_output(folder):
    result = screen(folder)

    workbook = openpyxl.load_workbook(folder / "shortlist.xlsx")
    assert workbook.sheetnames[:4] == ["Shortlist", "Hold list", "Rubric to criteria", "Run"]
    assert (folder / "structure.html").read_text().count("<h3>") >= 10

    held = {row["key"]: row["missed"] for row in result["table"]["held"]}
    assert "Bruno_Alves" in held
    ranked = [row["key"] for row in result["table"]["ranked"]]
    assert ranked[0] in ("Avery_Chen", "Dmitri_Volkov", "Chioma_Obi")
    assert "Dmitri_Volkov" in ranked, "an unanswered on-site requirement is pending, not a hold"

    kinds = {flag["kind"] for flag in result["candidates"]["Farah_Haddad"]["flags"]}
    assert {"hidden_text", "instruction_like"} <= kinds

    assert not (folder / "Avery_Chen" / "questions-to-ask.md").read_text().count("1. ")
    dmitri_questions = (folder / "Dmitri_Volkov" / "questions-to-ask.md").read_text()
    assert "On-site in Sunnyvale" in dmitri_questions and "Visa sponsorship" in dmitri_questions

    for row in result["table"]["ranked"]:
        for summary in row["summaries"].values():
            if summary["score"] and not summary.get("no_evidence"):
                assert summary["quote"]


def test_no_call_sees_two_candidates(folder):
    screen(folder)
    for call in fake_llm.CALLS:
        text = " ".join(call["documents"].values())
        assert sum(name in text for name in NAMES) <= 1


def test_every_candidate_gets_the_same_call_budget(folder):
    result = screen(folder, {"scoring_calls_per_candidate": 14, "extra_calls_per_candidate": 2})
    assert result["budget"] == {"scoring_calls": 14, "extra_calls": 2}
    for key, candidate in result["candidates"].items():
        base = sum(1 for views in candidate["views"].values() for v in views if v["phase"] == "base")
        assert base <= 14, key
        assert candidate["extra_calls_used"] <= 2, key


def test_answers_file_settles_a_pending_requirement(folder):
    (folder / "Dmitri_Volkov").mkdir(exist_ok=True)
    (folder / "Dmitri_Volkov" / "answers.md").write_text("Yes, I can work on-site in Sunnyvale four days a week. I am a US citizen.\n")
    result = screen(folder)

    dmitri = next(r for r in result["table"]["ranked"] if r["key"] == "Dmitri_Volkov")
    onsite = next(r["id"] for r in result["requirements"] if r["logistics_topic"] != "none")
    assert dmitri["requirements"][onsite]["verdict"] == "met"
    assert result["candidates"]["Dmitri_Volkov"]["has_answers_file"]
    questions = (folder / "Dmitri_Volkov" / "questions-to-ask.md").read_text()
    assert "On-site in Sunnyvale" not in questions and "Visa sponsorship" not in questions


def test_trace_costs_go_to_the_candidate_that_sent_them():
    result = {
        "plan": {"requirement_views": 1},
        "requirements": [{"id": "R1"}],
        "candidates": {
            "A": {"key": "A", "views": {"C1": [{"phase": "base"}]}},
            "B": {"key": "B", "views": {"C1": [{"phase": "base"}, {"phase": "close_call_1"}]}},
        },
        "close_call_rounds": [{"round": 1, "pairs": [], "targets": [{"candidate": "B", "criterion": "C1", "views_added": 1}]}],
    }

    def span(id_, parent, function, start, end, model=None):
        return {"id": id_, "parent_id": parent, "function": f"resume_screen.{function}", "started_at": start, "finished_at": end, "failed": False, "model": model, "input_tokens": 10, "output_tokens": 5}

    futures = [
        span("root", None, "Workflow.screen", 0, 9000),
        span("plan", "root", "PlanAgent.run_plan", 0, 1000, "gpt-5.5"),
        span("ca", "root", "CandidateAgent.screen", 1000, 5000), span("cb", "root", "CandidateAgent.screen", 1001, 6000),
        span("sa", "ca", "CriterionScorer.score", 1100, 4000, "gpt-5.5"),
        span("sb", "cb", "CriterionScorer.score", 1100, 5000, "gpt-5.5"),
        span("close", "root", "CriterionScorer.score", 6100, 8000, "gpt-5.5"),
    ]
    costs = {"plan": "0.10", "sa": "0.20", "sb": "0.30", "close": "0.40"}
    trace = {"blocks": [
        {"future_id": f["id"], "label": f["function"], "kind": "model" if f["model"] else "harness", "model": f["model"],
         "started_offset_ms": f["started_at"], "execution_time_ms": f["finished_at"] - f["started_at"],
         "input_token_count": 10, "output_token_count": 5, "total_cost": costs.get(f["id"], "0"), "failed": False, "error_message": None}
        for f in futures
    ]}

    events, notes, unattributed = build_events(trace, futures, result, ["A", "B"])

    assert notes == [] and unattributed == 0
    by_id = {e["id"]: e for e in events}
    assert by_id["plan"]["owner"] == "_run" and by_id["plan"]["cost_usd"] == pytest.approx(0.10)
    assert by_id["sa"]["owner"] == "A" and by_id["sa"]["cost_usd"] == pytest.approx(0.20)
    assert by_id["sb"]["owner"] == "B" and by_id["sb"]["phase"] == "base"
    assert by_id["close"]["owner"] == "B" and by_id["close"]["phase"] == "close_call_1"
    assert sum(e["cost_usd"] for e in events) == pytest.approx(1.0)
    assert "plan" in by_id["sa"]["deps"] and "sa" in by_id["close"]["deps"]


def test_a_tie_break_settles_disagreeing_checks():
    checks = [{"lens": "strict", "verdict": "unclear"}, {"lens": "practitioner", "verdict": "met"}, {"lens": "strict", "verdict": "unclear"}]
    assert requirement_verdict(checks) == "unclear"
    assert requirement_verdict(checks + [{"lens": "tiebreak", "verdict": "met"}]) == "met"
    assert requirement_verdict(checks + [{"lens": "tiebreak", "verdict": "not_met"}]) == "not_met"
    assert requirement_verdict([{"lens": "strict", "verdict": "met"}, {"lens": "practitioner", "verdict": "unclear"}]) == "unclear"
