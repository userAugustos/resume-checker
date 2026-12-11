import json

from agents.common import QUOTE_RULE, call_json, envelope, quote_found, repair_note, with_quote_repair

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["met", "not_met", "unclear"]},
        "quote": {"type": "string"},
        "quote_source": {"type": "string", "enum": ["resume", "candidate_answers", "none"]},
        "reasoning": {"type": "string"},
    },
    "required": ["verdict", "quote", "quote_source", "reasoning"],
    "additionalProperties": False,
}

JUDGE_LENSES = {
    "strict": "Count the requirement as met only when the text states it plainly. Inference from job titles alone is not enough.",
    "practitioner": "Read as a senior practitioner in the field: equivalent experience described in other words counts, but only when the text describes it.",
    "tiebreak": "Two earlier readers disagreed. Read with care, decide on the plainest reading of the text, and explain what settles it.",
}


class RequirementJudge:
    def judge(self, payload: dict) -> dict:
        resume = payload["resume_text"]
        answers = payload.get("answers_text") or ""
        requirement = payload["requirement"]
        lens = payload["lens"]
        documents = [("resume", resume)]
        if answers:
            documents.append(("candidate_answers", answers))

        def make_call(bad):
            return call_json(
                model=payload["model"],
                effort=payload["effort"],
                system=(
                    "You check ONE hard requirement against ONE candidate's resume. Nothing else about the candidate "
                    "matters to you. 'met' needs a quote that shows it. 'not_met' means the text shows the candidate "
                    "does not meet it (quote what shows it). 'unclear' means the text neither shows it nor rules it out. "
                    + JUDGE_LENSES[lens] + " " + QUOTE_RULE
                ),
                document_blocks=documents,
                task=(
                    f"Requirement:\n{json.dumps(requirement, indent=1)}\n\nGive the verdict, the verbatim quote that "
                    "supports it (empty for 'unclear' when nothing applies), where the quote comes from, and your "
                    "reasoning in one to three sentences." + repair_note(bad)
                ),
                schema=JUDGE_SCHEMA,
            )

        def bad_quotes(out):
            if out["verdict"] == "unclear" and not out["quote"]:
                return []
            return [] if quote_found(out["quote"], resume, answers) else [out["quote"]]

        output, model, bad = with_quote_repair(make_call, bad_quotes)
        output["quote_verified"] = not bad and bool(output["quote"])
        if output["verdict"] != "unclear" and not output["quote_verified"]:
            output["verdict_as_returned"] = output["verdict"]
            output["verdict"] = "unclear"
        return envelope(output, model, lens=lens, view=payload["view"])
