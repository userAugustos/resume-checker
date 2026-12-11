import json

from agents.common import QUOTE_RULE, call_json, envelope, quote_found, repair_note, with_quote_repair

SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "no_evidence": {"type": "boolean"},
        "score": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
        "quote": {"type": "string"},
        "supporting_quotes": {"type": "array", "items": {"type": "string"}},
        "rationale": {"type": "string"},
    },
    "required": ["no_evidence", "score", "quote", "supporting_quotes", "rationale"],
    "additionalProperties": False,
}


class CriterionScorer:
    def score(self, payload: dict) -> dict:
        """Scores one candidate on one criterion through one lens."""
        resume = payload["resume_text"]
        criterion = payload["criterion"]
        lens = payload["lens"]

        def make_call(bad):
            return call_json(
                model=payload["model"],
                effort=payload["effort"],
                system=(
                    "You score ONE candidate on ONE criterion, from 1 to 5, against the anchors given. You see no other "
                    "criterion and no other candidate. Your point of view: " + lens["instruction"] + " A score must rest on "
                    "text in the resume: give the single quote that most determines it. If the resume holds nothing "
                    "relevant to this criterion, set no_evidence to true, score 1 and leave the quote empty. "
                    + QUOTE_RULE
                ),
                document_blocks=[("resume", resume)],
                task=(
                    f"Criterion:\n{json.dumps(criterion, indent=1)}\n\nView number {payload['view']}. Return the score, "
                    "the deciding verbatim quote, up to three other supporting quotes, and a rationale of two to four "
                    "sentences that ties the quote to the anchors." + repair_note(bad)
                ),
                schema=SCORE_SCHEMA,
            )

        def bad_quotes(out):
            if out["no_evidence"]:
                return []
            quotes = [out["quote"]] + out["supporting_quotes"]
            return [q for q in quotes if not quote_found(q, resume)]

        output, model, bad = with_quote_repair(make_call, bad_quotes)
        output["supporting_quotes"] = [q for q in output["supporting_quotes"] if q not in bad]
        output["quote_verified"] = output["no_evidence"] or (output["quote"] not in bad and bool(output["quote"]))
        return envelope(output, model, lens=lens["id"], view=payload["view"])
