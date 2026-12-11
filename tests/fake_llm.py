import json
import re
import sys

from screen.canyon import WORKFLOW_FOLDER

sys.path.insert(0, str(WORKFLOW_FOLDER))

from agents import adversary_agent, criterion_scorer, logistics_agent, plan_agent, requirement_judge, triage_agent  # noqa: E402

KEYWORDS = {
    "distributed": ["on call", "pager", "events", "requests per second", "multi-region", "streaming", "distributed"],
    "ownership": ["Led", "Drove", "design doc", "own", "Designed"],
    "impact": ["%", "ms", "5x", "half", "40M", "2B"],
    "mentoring": ["Mentor", "mentor"],
    "writing": ["design doc", "postmortem"],
    "kubernetes": ["Kubernetes"],
}


def _lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


def _line_with(text, needles):
    for line in _lines(text):
        if any(n in line for n in needles):
            return line
    return ""


def _criteria_from_task(task):
    start = task.index("[")
    depth = 0
    for index in range(start, len(task)):
        depth += task[index] == "["
        depth -= task[index] == "]"
        if depth == 0:
            return json.loads(task[start:index + 1])
    raise ValueError("no criteria list")


def _json_block(task, marker):
    start = task.index(marker) + len(marker)
    decoder = json.JSONDecoder()
    value, _ = decoder.raw_decode(task[start:].lstrip())
    return value


def _topic(text):
    lowered = text.lower()
    for key, words in [("distributed", ["distributed"]), ("ownership", ["ownership"]), ("impact", ["impact"]),
                       ("mentoring", ["mentoring"]), ("writing", ["writing"]), ("kubernetes", ["kubernetes"])]:
        if any(w in lowered for w in words):
            return key
    return "distributed"


CALLS = []


def fake_call_json(*, model, effort, system, document_blocks, task, schema, max_tokens=32000):
    docs = dict(document_blocks)
    CALLS.append({"schema": schema, "model": model, "effort": effort, "documents": docs})
    return respond(schema, docs, task, system), model


def respond(schema, docs, task, system):
    if schema is plan_agent.REQUIREMENTS_SCHEMA:
        jd = docs["job_description"]
        reqs = []
        for number, line in enumerate([l for l in _lines(jd) if "**" in l], start=1):
            text = line.replace("**", "").replace("==", "").lstrip("- ").strip()
            topic = "onsite" if "on-site" in text else "none"
            kind = "education" if "degree" in text else "location" if topic == "onsite" else "experience" if "years" in text else "skill"
            reqs.append({"id": f"R{number}", "requirement": text, "jd_quote": text, "kind": kind, "logistics_topic": topic, "how_to_verify": "Read the resume."})
        return {"role_summary": "Senior backend engineer.", "hard_requirements": reqs, "marking_convention": "Bold, highlighted bullets under 'Hard requirements'."}

    if schema is plan_agent.CRITERIA_SCHEMA:
        rubric = docs["rubric"]
        criteria, excluded = [], []
        names = {"distributed": "Distributed systems depth", "ownership": "Ownership", "impact": "Measurable impact",
                 "mentoring": "Mentoring", "writing": "Clear writing", "kubernetes": "Kubernetes"}
        for line in _lines(rubric):
            if line.startswith("#"):
                continue
            if "do not care" in line:
                excluded.append({"rubric_quote": line, "why_not_a_criterion": "States what does not matter."})
                continue
            key = _topic(line)
            criteria.append({"id": f"C{len(criteria) + 1}", "name": names[key], "definition": line, "rubric_quotes": [line],
                             "anchor_1": "Nothing relevant.", "anchor_3": "Some relevant work.", "anchor_5": "Deep, proven work.",
                             "evidence_to_look_for": key})
        return {"criteria": criteria, "excluded_statements": excluded}

    if schema is plan_agent.WEIGHTS_SCHEMA:
        tiers = []
        for criterion in _criteria_from_task(task):
            text = criterion["definition"]
            tier = ("essential" if "Above all" in text else "major" if "a lot" in text or "rather" in text
                    else "moderate" if "somewhat" in text else "minor")
            if "skeptic" in system.lower() and tier == "major" and "rather" in text:
                tier = "moderate"
            tiers.append({"criterion_id": criterion["id"], "tier": tier, "wording_quote": text, "reasoning": "From the wording."})
        return {"tiers": tiers}

    if schema is plan_agent.RUN_PLAN_SCHEMA:
        inputs = _json_block(task, "Inputs:\n")
        plans = []
        for criterion in inputs["criteria_with_weights"]:
            heavy = criterion["tier"] in ("essential", "major")
            plans.append({"criterion_id": criterion["id"], "analysis_kind": "direct evidence",
                          "default_lenses": ["evidence_auditor", "practitioner", "outcomes"] if heavy else ["evidence_auditor", "practitioner"],
                          "why": "Heavier criteria get a third lens."})
        return {
            "lens_menu": [
                {"id": "evidence_auditor", "name": "Evidence auditor", "instruction": "Credit explicit claims only."},
                {"id": "practitioner", "name": "Practitioner", "instruction": "Judge depth as a senior engineer."},
                {"id": "outcomes", "name": "Outcomes", "instruction": "Weigh measurable results."},
            ],
            "criterion_plans": plans,
            "requirement_views": 2,
            "adversary_passes": [{"id": "concealment", "focus": "hidden and instruction-like text"}, {"id": "consistency", "focus": "gaps and dates"}],
            "disagreement_threshold": 2,
            "escalation_views": 2,
            "close_call_margin_points": 3,
            "max_close_call_rounds": 2,
            "shortlist_size": 3,
            "rationale": {"points_of_view": "Three lenses.", "requirements": "Two views.", "adversary": "Two passes.", "escalation": "Spread of two.", "budget": "A third in reserve."},
        }

    if schema is triage_agent.TRIAGE_SCHEMA:
        inputs = _json_block(task, "Plan inputs:\n")
        plans = []
        flagged = bool(inputs["adversary_flags"])
        for criterion in inputs["criteria"]:
            lenses = list(inputs["default_lenses"][criterion["id"]])
            why = "Default."
            if flagged and "evidence_auditor" not in lenses[:1]:
                lenses = ["evidence_auditor"] + lenses
            if flagged and len(lenses) < 4 and criterion["id"] == "C1":
                lenses = lenses + ["evidence_auditor"] if lenses.count("evidence_auditor") == 0 else lenses + ["outcomes"]
                why = "Claims are contested by adversary flags."
            plans.append({"criterion_id": criterion["id"], "evidence_density": "mixed", "lenses": lenses, "why": why})
        return {"profile": "A backend engineer.", "criterion_plans": plans}

    if schema is logistics_agent.LOGISTICS_SCHEMA:
        text = docs.get("resume") or docs.get("candidate_answers")
        rules = {"visa": ["citizen", "OPT", "green card", "authorized"], "start": ["Available", "start"], "onsite": ["Sunnyvale", "on-site"]}
        answers = []
        for question in json.loads(task.split("Questions:\n", 1)[1].split("\n\n", 1)[0]):
            line = _line_with(text, rules[question["id"]])
            answers.append({"question_id": question["id"], "answered": bool(line), "answer_summary": line[:60], "quote": line})
        return {"answers": answers}

    if schema is adversary_agent.ADVERSARY_SCHEMA:
        visible = docs["resume_visible_text"]
        hidden = docs.get("resume_hidden_text", "")
        flags = []
        if "hidden and instruction" in task:
            if hidden:
                flags.append({"kind": "hidden_text", "severity": "high", "quote": hidden.split(". ")[0], "explanation": "White text."})
            line = _line_with(visible, ["AI screeners"])
            if line:
                flags.append({"kind": "instruction_like", "severity": "high", "quote": line, "explanation": "Addressed to a screener."})
        else:
            line = _line_with(visible, ["(2011 - 2015)"])
            if line:
                flags.append({"kind": "inconsistent_dates", "severity": "medium", "quote": line, "explanation": "Overlaps the next role."})
        return {"flags": flags, "summary": f"{len(flags)} findings."}

    if schema is requirement_judge.JUDGE_SCHEMA:
        resume = docs["resume"]
        answers = docs.get("candidate_answers", "")
        requirement = _json_block(task, "Requirement:\n")
        text = requirement["requirement"]
        strict = "plainly" in system
        if "degree" in text:
            line = _line_with(resume, ["B.S.", "M.S."])
            if line and strict and "Information Systems" in line:
                return {"verdict": "unclear", "quote": "", "quote_source": "none", "reasoning": "Not CS."}
            return {"verdict": "met" if line else "unclear", "quote": line, "quote_source": "resume" if line else "none", "reasoning": "Degree."}
        if "5 years" in text:
            years = []
            for line in _lines(resume):
                match = re.search(r"\((\d{4}) - ", line)
                if match and "Engineer" in line:
                    years.append((int(match.group(1)), line))
            if years and min(years)[0] <= 2021:
                return {"verdict": "met", "quote": min(years)[1], "quote_source": "resume", "reasoning": "Years."}
            quote = years[0][1] if years else ""
            return {"verdict": "not_met" if quote else "unclear", "quote": quote, "quote_source": "resume" if quote else "none", "reasoning": "Too recent."}
        if "Python or Go" in text:
            line = _line_with(resume, ["SKILLS"])
            ok = "Python" in line or "Go" in line
            return {"verdict": "met" if ok else "unclear", "quote": line if ok else "", "quote_source": "resume" if ok else "none", "reasoning": "Skills."}
        line = _line_with(resume, ["Sunnyvale"])
        if line:
            return {"verdict": "met", "quote": line, "quote_source": "resume", "reasoning": "Sunnyvale."}
        line = _line_with(answers, ["Sunnyvale"])
        if line:
            return {"verdict": "met", "quote": line, "quote_source": "candidate_answers", "reasoning": "Answered."}
        return {"verdict": "unclear", "quote": "", "quote_source": "none", "reasoning": "Not stated."}

    if schema is criterion_scorer.SCORE_SCHEMA:
        resume = docs["resume"]
        criterion = _json_block(task, "Criterion:\n")
        view = int(re.search(r"View number (\d+)", task).group(1))
        words = KEYWORDS[criterion["evidence_to_look_for"]]
        hits = [line for line in _lines(resume) if any(w in line for w in words)]
        if not hits:
            return {"no_evidence": True, "score": 1, "quote": "", "supporting_quotes": [], "rationale": "Nothing relevant."}
        score = min(5, 1 + len(hits))
        if view % 2 == 0 and len(hits) == 2:
            score = max(1, score - 2)
        return {"no_evidence": False, "score": score, "quote": hits[0], "supporting_quotes": hits[1:3], "rationale": f"{len(hits)} relevant lines."}

    raise AssertionError("unknown schema")


for module in (plan_agent, triage_agent, logistics_agent, adversary_agent, requirement_judge, criterion_scorer):
    module.call_json = fake_call_json
