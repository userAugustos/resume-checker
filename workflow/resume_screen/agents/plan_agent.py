import json

from agents.common import STRONG, QUOTE_RULE, call_json, envelope, quote_found, repair_note, with_quote_repair

LOGISTICS_TOPICS = ["visa", "start", "onsite", "none"]
TIERS = ["essential", "major", "moderate", "minor"]

REQUIREMENTS_SCHEMA = {
    "type": "object",
    "properties": {
        "role_summary": {"type": "string"},
        "hard_requirements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "requirement": {"type": "string"},
                    "jd_quote": {"type": "string"},
                    "kind": {"type": "string", "enum": ["education", "experience", "skill", "authorization", "location", "availability", "other"]},
                    "logistics_topic": {"type": "string", "enum": LOGISTICS_TOPICS},
                    "how_to_verify": {"type": "string"},
                },
                "required": ["id", "requirement", "jd_quote", "kind", "logistics_topic", "how_to_verify"],
                "additionalProperties": False,
            },
        },
        "marking_convention": {"type": "string"},
    },
    "required": ["role_summary", "hard_requirements", "marking_convention"],
    "additionalProperties": False,
}

CRITERIA_SCHEMA = {
    "type": "object",
    "properties": {
        "criteria": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "definition": {"type": "string"},
                    "rubric_quotes": {"type": "array", "items": {"type": "string"}},
                    "anchor_1": {"type": "string"},
                    "anchor_3": {"type": "string"},
                    "anchor_5": {"type": "string"},
                    "evidence_to_look_for": {"type": "string"},
                },
                "required": ["id", "name", "definition", "rubric_quotes", "anchor_1", "anchor_3", "anchor_5", "evidence_to_look_for"],
                "additionalProperties": False,
            },
        },
        "excluded_statements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"rubric_quote": {"type": "string"}, "why_not_a_criterion": {"type": "string"}},
                "required": ["rubric_quote", "why_not_a_criterion"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["criteria", "excluded_statements"],
    "additionalProperties": False,
}

WEIGHTS_SCHEMA = {
    "type": "object",
    "properties": {
        "tiers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "criterion_id": {"type": "string"},
                    "tier": {"type": "string", "enum": TIERS},
                    "wording_quote": {"type": "string"},
                    "reasoning": {"type": "string"},
                },
                "required": ["criterion_id", "tier", "wording_quote", "reasoning"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["tiers"],
    "additionalProperties": False,
}

RUN_PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "lens_menu": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "instruction": {"type": "string"},
                },
                "required": ["id", "name", "instruction"],
                "additionalProperties": False,
            },
        },
        "criterion_plans": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "criterion_id": {"type": "string"},
                    "analysis_kind": {"type": "string"},
                    "default_lenses": {"type": "array", "items": {"type": "string"}},
                    "why": {"type": "string"},
                },
                "required": ["criterion_id", "analysis_kind", "default_lenses", "why"],
                "additionalProperties": False,
            },
        },
        "requirement_views": {"type": "integer"},
        "adversary_passes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "focus": {"type": "string"}},
                "required": ["id", "focus"],
                "additionalProperties": False,
            },
        },
        "disagreement_threshold": {"type": "number"},
        "escalation_views": {"type": "integer"},
        "close_call_margin_points": {"type": "number"},
        "max_close_call_rounds": {"type": "integer"},
        "shortlist_size": {"type": "integer"},
        "rationale": {
            "type": "object",
            "properties": {
                "points_of_view": {"type": "string"},
                "requirements": {"type": "string"},
                "adversary": {"type": "string"},
                "escalation": {"type": "string"},
                "budget": {"type": "string"},
            },
            "required": ["points_of_view", "requirements", "adversary", "escalation", "budget"],
            "additionalProperties": False,
        },
    },
    "required": [
        "lens_menu", "criterion_plans", "requirement_views", "adversary_passes",
        "disagreement_threshold", "escalation_views", "close_call_margin_points",
        "max_close_call_rounds", "shortlist_size", "rationale",
    ],
    "additionalProperties": False,
}

WEIGHT_VIEWS = {
    "literal": "Read the rubric literally. A criterion's tier comes only from the strength of the words the rubric uses about it ('above all', 'must', 'matters a lot', 'nice to have', 'a plus').",
    "hiring_manager": "Read the rubric as the hiring manager who wrote it. Weigh what they emphasize, repeat, or put first, as well as the words they use.",
    "skeptic": "Guard against overweighting. Give a high tier only where the rubric's wording clearly demands it; when the wording is soft or hedged, choose the lower tier.",
}


class PlanAgent:
    def requirements(self, payload: dict) -> dict:
        jd = payload["jd_text"]

        def make_call(bad):
            return call_json(
                model=STRONG,
                effort="high",
                system="You read a job description and list its HARD requirements: only the items the document itself marks as required (for example a 'Required' heading, '(required)', 'must', bold or highlighted text the document says marks requirements). Preferences, nice-to-haves and duties are not hard requirements. " + QUOTE_RULE,
                document_blocks=[("job_description", jd)],
                task=(
                    "List the hard requirements. For each, give a short id (R1, R2, ...), the requirement in plain words, "
                    "the verbatim jd_quote that states it, its kind, and logistics_topic: 'visa' if it is about work "
                    "authorization or sponsorship, 'start' if about start date or availability, 'onsite' if about working "
                    "on site or location, else 'none'. Say in marking_convention how the document marks requirements."
                    + repair_note(bad)
                ),
                schema=REQUIREMENTS_SCHEMA,
            )

        output, model, bad = with_quote_repair(
            make_call,
            lambda out: [r["jd_quote"] for r in out["hard_requirements"] if not quote_found(r["jd_quote"], jd)],
        )
        return envelope(output, model, unverified_quotes=bad)

    def rubric_criteria(self, payload: dict) -> dict:
        rubric = payload["rubric_text"]

        def make_call(bad):
            return call_json(
                model=STRONG,
                effort="high",
                system="You turn a hiring rubric written in prose into distinct, non-overlapping scoring criteria. You do not weigh them. " + QUOTE_RULE,
                document_blocks=[("rubric", rubric), ("job_description", payload["jd_text"])],
                task=(
                    "Turn the rubric into criteria a reader can score one at a time on a 1-5 scale. Each criterion needs "
                    "an id (C1, C2, ...), a name, a definition, the rubric_quotes it comes from (verbatim from the rubric), "
                    "what a 1, a 3 and a 5 look like in the rubric's own terms, and what evidence on a resume to look for. "
                    "Do not turn the JD's hard requirements into criteria; they are checked separately. List rubric "
                    "statements you did not turn into a criterion, with why." + repair_note(bad)
                ),
                schema=CRITERIA_SCHEMA,
            )

        def bad_quotes(out):
            quotes = [q for c in out["criteria"] for q in c["rubric_quotes"]]
            quotes += [s["rubric_quote"] for s in out["excluded_statements"]]
            return [q for q in quotes if not quote_found(q, rubric)]

        output, model, bad = with_quote_repair(make_call, bad_quotes)
        return envelope(output, model, unverified_quotes=bad)

    def rubric_weights(self, payload: dict) -> dict:
        rubric = payload["rubric_text"]
        view = payload["view"]
        criteria = json.dumps(
            [{"id": c["id"], "name": c["name"], "definition": c["definition"]} for c in payload["criteria"]],
            indent=1,
        )

        def make_call(bad):
            return call_json(
                model=STRONG,
                effort="high",
                system=(
                    "You decide how much the rubric's author cares about each criterion, as a tier: essential, major, "
                    "moderate or minor. You do not produce numbers; arithmetic turns tiers into weights later. "
                    + WEIGHT_VIEWS[view] + " " + QUOTE_RULE
                ),
                document_blocks=[("rubric", rubric)],
                task=(
                    f"Criteria:\n{criteria}\n\nGive every criterion a tier, the verbatim rubric wording_quote that "
                    "signals how much it matters, and one or two sentences of reasoning." + repair_note(bad)
                ),
                schema=WEIGHTS_SCHEMA,
            )

        output, model, bad = with_quote_repair(
            make_call,
            lambda out: [t["wording_quote"] for t in out["tiers"] if not quote_found(t["wording_quote"], rubric)],
        )
        return envelope(output, model, unverified_quotes=bad, view=view)

    def run_plan(self, payload: dict) -> dict:
        brief = json.dumps(
            {
                "hard_requirements": payload["requirements"],
                "criteria_with_weights": payload["criteria"],
                "candidate_count": payload["candidate_count"],
                "per_candidate_call_budget": payload["call_budget"],
                "bounds": payload["bounds"],
                "owner_preference": "Thorough over quick. Spend more where a decision is close and less where it is not.",
            },
            indent=1,
        )
        output, model = call_json(
            model=STRONG,
            effort="medium",
            system=(
                "You design how a resume screen will run, before any resume is read. Each scoring call sees one "
                "candidate and one criterion through one point of view (a lens). You choose the lenses worth paying "
                "for, which lenses each criterion gets by default, how many independent views each hard requirement "
                "gets, what adversarial passes read every resume, and when to escalate. Stay inside the bounds. Every "
                "candidate gets the same call budget: default lenses across all criteria must fit in its scoring calls, "
                "and escalation draws only on its extra calls."
            ),
            document_blocks=[],
            task=(
                f"Inputs:\n{brief}\n\nWrite the run plan. Lens ids are short snake_case words. Give heavier criteria "
                "more lenses. Explain each decision in the rationale, in plain sentences a recruiter can read."
            ),
            schema=RUN_PLAN_SCHEMA,
        )
        return envelope(output, model)
