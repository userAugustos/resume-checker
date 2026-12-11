from agents import arithmetic as ar
from agents.adversary_agent import AdversaryAgent
from agents.criterion_scorer import CriterionScorer
from agents.document_agent import DocumentAgent
from agents.logistics_agent import LogisticsAgent
from agents.requirement_judge import RequirementJudge
from agents.screening import (
    JUDGE_SEQUENCE,
    STRONG,
    QUESTIONS,
    base_view_specs,
    candidate_key,
    escalation_view_specs,
    hidden_flags,
    requirement_view,
    resolve_lenses,
    score_view,
    scorer_payload,
)
from agents.triage_agent import TriageAgent


class CandidateAgent:
    """Screens one candidate. Plain code, no model calls of its own: it sends each stage to its
    agent and only waits where a later stage needs an earlier one's result."""

    def screen(self, payload: dict) -> dict:
        run = payload["run"]
        plan = run["plan"]
        key = candidate_key(payload["file_name"])
        answers_text = payload.get("answers_text") or ""
        state = {
            "key": key, "file_name": payload["file_name"], "complete": False, "errors": [],
            "views": {c["id"]: [] for c in run["criteria"]}, "requirement_views": {},
            "escalations": [], "lens_changes": [], "triage_used_default": False,
            "has_answers_file": bool(answers_text), "logistics_answers": [], "extra_calls_used": 0,
        }

        resume = DocumentAgent().read_resume(payload={"data": payload["data"]})
        text = resume["visible_text"]
        state.update({k: resume[k] for k in ("visible_text", "hidden_spans", "pattern_hits", "pages")})

        logistics = LogisticsAgent().scan_resume(payload={"resume_text": text, "questions": QUESTIONS})
        answers = None
        if answers_text:
            answers = LogisticsAgent().read_answers(payload={"answers_text": answers_text, "questions": QUESTIONS})
        adversary = [
            AdversaryAgent().inspect(payload={
                "resume_text": text, "hidden_text": resume["hidden_text"],
                "pattern_hits": resume["pattern_hits"], "focus": p["focus"],
            })
            for p in plan["adversary_passes"]
        ]
        checks = [
            (requirement["id"], self._judge(text, requirement, answers_text, lens, model, view))
            for requirement in run["requirements"]
            for view, (lens, model) in enumerate(JUDGE_SEQUENCE[: plan["requirement_views"]], start=1)
        ]

        state["flags"] = hidden_flags(resume) + [
            {**flag, "pass": call["meta"]["focus"]} for call in adversary for flag in call["output"]["flags"]
        ]
        self._triage(state, run, text)
        self._score(state, run, text, base_view_specs(run["criteria"], state["lens_plan"]), "base")

        for requirement_id, call in checks:
            state["requirement_views"].setdefault(requirement_id, []).append(requirement_view(call))
        state["logistics_resume"] = logistics["output"]["answers"]
        if answers is not None:
            state["logistics_answers"] = answers["output"]["answers"]
        state["complete"] = True

        self._tiebreaks(state, run, text, answers_text)
        self._disagreement_views(state, run, text)
        return state

    def _judge(self, text, requirement, answers_text, lens, model, view):
        tied = requirement["logistics_topic"] != "none"
        return RequirementJudge().judge(payload={
            "resume_text": text,
            "answers_text": answers_text if tied else "",
            "requirement": requirement,
            "lens": lens,
            "model": model,
            "effort": "xhigh" if lens == "tiebreak" else "high",
            "view": view,
        })

    def _triage(self, state, run, text):
        plan = run["plan"]
        defaults = {cp["criterion_id"]: cp["default_lenses"] for cp in plan["criterion_plans"]}
        triage = None
        try:
            triage = TriageAgent().triage(payload={
                "resume_text": text,
                "criteria": [{k: c[k] for k in ("id", "name", "definition", "evidence_to_look_for")} for c in run["criteria"]],
                "lens_menu": plan["lens_menu"],
                "default_lenses": defaults,
                "adversary_flags": [{"kind": f["kind"], "severity": f["severity"], "quote": f["quote"]} for f in state["flags"]],
                "max_views": run["budget"]["scoring_calls"],
            })["output"]
        except Exception as exc:
            state["errors"].append(f"triage failed, default lenses used: {exc}")
            state["triage_used_default"] = True
        state["triage"] = triage
        state["lens_plan"], state["lens_changes"] = resolve_lenses(
            triage, defaults, plan, run["weight_rows"], run["budget"]["scoring_calls"]
        )

    def _score(self, state, run, text, specs, phase):
        menu = {lens["id"]: lens for lens in run["plan"]["lens_menu"]}
        calls = [
            (criterion["id"], lens_id, view, CriterionScorer().score(
                payload=scorer_payload(text, criterion, menu[lens_id], model, "high", view)
            ))
            for criterion, lens_id, view, model in specs
        ]
        for criterion_id, lens_id, view, call in calls:
            try:
                state["views"][criterion_id].append(score_view(call, lens_id, view, phase, text, state["flags"]))
            except Exception as exc:
                state["errors"].append(f"{criterion_id} view {view} failed: {exc}")

    def _spend(self, state, run, wanted):
        allowed = max(0, min(wanted, run["budget"]["extra_calls"] - state["extra_calls_used"]))
        state["extra_calls_used"] += allowed
        return allowed

    def _tiebreaks(self, state, run, text, answers_text):
        calls = []
        for requirement in run["requirements"]:
            views = state["requirement_views"].get(requirement["id"], [])
            if not views or not ar.views_disagree(views):
                continue
            if not self._spend(state, run, 1):
                state["escalations"].append({"phase": "tiebreak", "target": requirement["id"], "views_added": 0, "why": "the checks disagreed; no extra calls left"})
                continue
            calls.append((requirement["id"], self._judge(text, requirement, answers_text, "tiebreak", STRONG, len(views) + 1)))
            state["escalations"].append({"phase": "tiebreak", "target": requirement["id"], "views_added": 1, "why": "the requirement checks disagreed"})
        for requirement_id, call in calls:
            state["requirement_views"][requirement_id].append(requirement_view(call))

    def _disagreement_views(self, state, run, text):
        plan = run["plan"]
        specs = []
        for criterion in run["criteria"]:
            summary = ar.criterion_summary(state["views"][criterion["id"]])
            if summary["n"] == 0:
                wanted, why = 1, "no view produced a verified quote"
            elif summary["n"] >= 2 and summary["spread"] >= plan["disagreement_threshold"]:
                wanted, why = plan["escalation_views"], f"views spread {summary['spread']:.0f} points"
            else:
                continue
            allowed = self._spend(state, run, wanted)
            state["escalations"].append({"phase": "disagreement", "target": criterion["id"], "views_added": allowed, "why": why if allowed else why + "; no extra calls left"})
            specs += escalation_view_specs(criterion, state["lens_plan"][criterion["id"]], len(state["views"][criterion["id"]]), allowed)
        if specs:
            self._score(state, run, text, specs, "disagreement")
