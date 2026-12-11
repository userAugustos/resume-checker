import json

from agents.common import QUOTE_RULE, FAST, call_json, envelope, quote_found, repair_note, with_quote_repair

LOGISTICS_SCHEMA = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question_id": {"type": "string"},
                    "answered": {"type": "boolean"},
                    "answer_summary": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["question_id", "answered", "answer_summary", "quote"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["answers"],
    "additionalProperties": False,
}


def _questions_text(questions):
    return json.dumps([{"id": q["id"], "question": q["question"], "answered_when": q["answered_when"]} for q in questions], indent=1)


def _check(output, document):
    bad = []
    for answer in output["answers"]:
        if answer["answered"] and not quote_found(answer["quote"], document):
            bad.append(answer["quote"])
    return bad


def _downgrade_unverified(output, document):
    for answer in output["answers"]:
        if answer["answered"] and not quote_found(answer["quote"], document):
            answer["answered"] = False
            answer["answer_summary"] = "Not counted: the supporting quote was not found verbatim."
    return output


class LogisticsAgent:
    def scan_resume(self, payload: dict) -> dict:
        resume = payload["resume_text"]

        def make_call(bad):
            return call_json(
                model=FAST,
                effort="medium",
                system="You check whether a resume already answers a few logistics questions. An answer must be stated, not guessed: a US address does not answer a visa question, and a current job does not answer a start date. " + QUOTE_RULE,
                document_blocks=[("resume", resume)],
                task=f"Questions:\n{_questions_text(payload['questions'])}\n\nFor each question say whether the resume answers it, a one-line summary of the answer, and the verbatim quote (empty when not answered)." + repair_note(bad),
                schema=LOGISTICS_SCHEMA,
            )

        output, model, _ = with_quote_repair(make_call, lambda out: _check(out, resume))
        return envelope(_downgrade_unverified(output, resume), model)

    def read_answers(self, payload: dict) -> dict:
        answers = payload["answers_text"]

        def make_call(bad):
            return call_json(
                model=FAST,
                effort="medium",
                system="You read a candidate's written answers to logistics questions and record what each answer says. " + QUOTE_RULE,
                document_blocks=[("candidate_answers", answers)],
                task=f"Questions:\n{_questions_text(payload['questions'])}\n\nFor each question say whether the answers file answers it, a one-line summary, and the verbatim quote from the answers file (empty when not answered)." + repair_note(bad),
                schema=LOGISTICS_SCHEMA,
            )

        output, model, _ = with_quote_repair(make_call, lambda out: _check(out, answers))
        return envelope(_downgrade_unverified(output, answers), model)
