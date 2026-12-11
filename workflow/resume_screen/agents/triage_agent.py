import json

from agents.common import STRONG, call_json, envelope

TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "profile": {"type": "string"},
        "criterion_plans": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "criterion_id": {"type": "string"},
                    "evidence_density": {"type": "string", "enum": ["none", "thin", "mixed", "clear"]},
                    "lenses": {"type": "array", "items": {"type": "string"}},
                    "why": {"type": "string"},
                },
                "required": ["criterion_id", "evidence_density", "lenses", "why"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["profile", "criterion_plans"],
    "additionalProperties": False,
}


class TriageAgent:
    def triage(self, payload: dict) -> dict:
        """Plans the analysis of one resume. It never scores; its output only sets which
        lenses read which criterion for this candidate."""
        brief = json.dumps(
            {
                "criteria": payload["criteria"],
                "lens_menu": payload["lens_menu"],
                "default_lenses": payload["default_lenses"],
                "adversary_flags": payload["adversary_flags"],
                "total_lens_calls_allowed": payload["max_views"],
                "minimum_lenses_per_criterion": 1,
            },
            indent=1,
        )
        output, model = call_json(
            model=STRONG,
            effort="medium",
            system=(
                "You plan how one resume will be analysed. You do not judge the candidate and you give no scores. "
                "For each criterion you say how much evidence the resume seems to hold and which lenses from the menu "
                "should read it. Spend lenses where evidence is mixed, contested by an adversary flag, or easy to "
                "misread; spend fewer where there is clearly nothing or clearly plenty."
            ),
            document_blocks=[("resume", payload["resume_text"])],
            task=(
                f"Plan inputs:\n{brief}\n\nFor every criterion, choose lenses only from the menu ids. Start from the "
                "default lenses and change them only with a reason specific to this resume. Stay within "
                "total_lens_calls_allowed across all criteria."
            ),
            schema=TRIAGE_SCHEMA,
        )
        return envelope(output, model)
