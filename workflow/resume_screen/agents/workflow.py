from agents import arithmetic as ar
from agents.candidate_agent import CandidateAgent
from agents.criterion_scorer import CriterionScorer
from agents.document_agent import DocumentAgent
from agents.plan_agent import PlanAgent
from agents.screening import (
    BOUNDS,
    QUESTIONS,
    WEIGHT_VIEWS,
    call_budget,
    candidate_key,
    clamp_plan,
    escalation_view_specs,
    score_view,
    scorer_payload,
)


class Workflow:
    """The endpoint's route. Reads the JD and the rubric and plans the run before any resume is
    opened, screens every candidate in parallel, then spends extra views where the ranking is
    close. Ranking is arithmetic; models only score."""

    def screen(self, jd_docx: str, rubric_docx: str, resumes: list, answers: dict, settings: dict) -> dict:
        keys = [candidate_key(r["file_name"]) for r in resumes]
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        if duplicates:
            raise ValueError(f"Two resumes map to the same candidate folder: {duplicates}")

        jd_call = DocumentAgent().read_docx(payload={"data": jd_docx})
        rubric_call = DocumentAgent().read_docx(payload={"data": rubric_docx})
        jd, rubric = jd_call["text"], rubric_call["text"]
        requirements_call = PlanAgent().requirements(payload={"jd_text": jd})
        criteria_call = PlanAgent().rubric_criteria(payload={"rubric_text": rubric, "jd_text": jd})
        criteria = criteria_call["output"]["criteria"]
        weight_calls = [
            PlanAgent().rubric_weights(payload={"rubric_text": rubric, "criteria": criteria, "view": view})
            for view in WEIGHT_VIEWS
        ]
        weight_views = [{"view": call["meta"]["view"], **call["output"]} for call in weight_calls]
        weight_rows = ar.weights_from_tiers(criteria, weight_views)
        requirements = requirements_call["output"]["hard_requirements"]
        budget = call_budget(len(criteria), settings)

        plan_call = PlanAgent().run_plan(payload={
            "requirements": requirements,
            "criteria": [
                {"id": r["criterion"]["id"], "name": r["criterion"]["name"], "definition": r["criterion"]["definition"],
                 "tier": r["tier"], "weight_percent": round(r["weight"], 1)}
                for r in weight_rows
            ],
            "candidate_count": len(resumes),
            "call_budget": budget,
            "bounds": {k: list(v) for k, v in BOUNDS.items()} | {"shortlist_size": [1, len(resumes)]},
        })
        plan, plan_notes = clamp_plan(plan_call["output"], criteria, len(resumes))
        run = {"criteria": criteria, "requirements": requirements, "weight_rows": weight_rows, "plan": plan, "budget": budget}

        calls = [
            (resume["file_name"], CandidateAgent().screen(payload={
                "file_name": resume["file_name"],
                "data": resume["data"],
                "answers_text": answers.get(candidate_key(resume["file_name"]), ""),
                "run": run,
            }))
            for resume in resumes
        ]
        candidates = {}
        for file_name, call in calls:
            key = candidate_key(file_name)
            try:
                candidates[key] = dict(call)
            except Exception as exc:
                candidates[key] = {"key": key, "file_name": file_name, "complete": False, "errors": [str(exc)], "views": {}, "requirement_views": {}, "flags": [], "escalations": [], "lens_changes": [], "logistics_resume": [], "logistics_answers": [], "has_answers_file": False, "extra_calls_used": 0}

        rounds = self._close_calls(candidates, run)
        return {
            "jd_text": jd,
            "rubric_text": rubric,
            "role_summary": requirements_call["output"]["role_summary"],
            "marking_convention": requirements_call["output"]["marking_convention"],
            "requirements": requirements,
            "criteria_output": criteria_call["output"],
            "weight_views": weight_views,
            "weight_rows": weight_rows,
            "plan": plan,
            "plan_notes": plan_notes,
            "budget": budget,
            "questions": QUESTIONS,
            "candidates": candidates,
            "close_call_rounds": rounds,
            "table": ar.build_table(candidates, criteria, requirements, weight_rows),
        }

    def _close_calls(self, candidates, run):
        """The one step that waits for every candidate: closeness is a property of the ranking.
        Adjacent candidates within the margin plus their noise get more views on the criterion
        that adds the most uncertainty to their total, from their own extra calls."""
        plan = run["plan"]
        criteria = {c["id"]: c for c in run["criteria"]}
        menu = {lens["id"]: lens for lens in plan["lens_menu"]}
        rounds = []
        for number in range(1, plan["max_close_call_rounds"] + 1):
            table = ar.build_table(candidates, run["criteria"], run["requirements"], run["weight_rows"])
            pairs = ar.close_calls(table["ranked"], plan["close_call_margin_points"])
            targets, jobs = [], []
            for key in sorted({p["upper"] for p in pairs} | {p["lower"] for p in pairs}):
                candidate = candidates[key]
                row = next(r for r in table["ranked"] if r["key"] == key)
                contributions = [c for c in ar.variance_contributions(run["weight_rows"], row["summaries"]) if c[0] > 0]
                allowed = min(plan["escalation_views"], run["budget"]["extra_calls"] - candidate["extra_calls_used"])
                if not contributions or allowed <= 0:
                    targets.append({"candidate": key, "criterion": None, "views_added": 0, "note": "views already agree" if not contributions else "no extra calls left"})
                    continue
                criterion_id = contributions[0][1]
                candidate["extra_calls_used"] += allowed
                specs = escalation_view_specs(criteria[criterion_id], candidate["lens_plan"][criterion_id], len(candidate["views"][criterion_id]), allowed)
                phase = f"close_call_{number}"
                jobs.append((key, criterion_id, phase, [
                    (lens_id, view, CriterionScorer().score(payload=scorer_payload(candidate["visible_text"], criterion, menu[lens_id], model, "high", view)))
                    for criterion, lens_id, view, model in specs
                ]))
                targets.append({"candidate": key, "criterion": criterion_id, "views_added": allowed})
                candidate["escalations"].append({"phase": phase, "target": criterion_id, "views_added": allowed, "why": "close to a neighbour in the ranking; this criterion adds the most uncertainty"})
            rounds.append({"round": number, "pairs": pairs, "targets": targets})
            if not jobs:
                break
            for key, criterion_id, phase, calls in jobs:
                candidate = candidates[key]
                for lens_id, view, call in calls:
                    try:
                        candidate["views"][criterion_id].append(score_view(call, lens_id, view, phase, candidate["visible_text"], candidate["flags"]))
                    except Exception as exc:
                        candidate["errors"].append(f"{criterion_id} view {view} failed: {exc}")
        return rounds
