import argparse
import base64
import json
import os
import sys
import tempfile
from pathlib import Path

from . import report_html, report_xlsx
from .canyon import RequestFailed, connect
from .trace import build_events


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="screen", description="Screen a folder of resume PDFs against JD.docx and Rubric.docx on CanyonOS.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--scoring-calls", type=int, help="scoring calls per candidate, the same for every candidate (default 3 per criterion)")
    parser.add_argument("--extra-calls", type=int, help="tie-break, disagreement and close-call calls per candidate (default 2 per criterion)")
    parser.add_argument("--machine", help="screen on the workflow deployed to this CanyonOS machine instead of the local stack")
    parser.add_argument("--deployment", metavar="URL", help="screen on a CanyonOS platform deployment, at the call URL its page gives")
    parser.add_argument("--max-cost", type=float, help="the most this request may spend, in dollars; CanyonOS enforces it")
    return parser.parse_args(argv)


def find_one(folder, name):
    matches = [p for p in folder.iterdir() if p.is_file() and p.name.lower() == name.lower()]
    if len(matches) != 1:
        raise SystemExit(f"Expected exactly one {name} in {folder}, found {len(matches)}.")
    return matches[0]


def encode(path):
    return base64.b64encode(path.read_bytes()).decode("ascii")


def read_folder(folder):
    pdfs = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    if not pdfs:
        raise SystemExit(f"No resume PDFs in {folder}.")
    answers = {
        child.name: (child / "answers.md").read_text(encoding="utf-8")
        for child in sorted(folder.iterdir())
        if child.is_dir() and (child / "answers.md").is_file()
    }
    return {
        "jd_docx": encode(find_one(folder, "JD.docx")),
        "rubric_docx": encode(find_one(folder, "Rubric.docx")),
        "resumes": [{"file_name": p.name, "data": encode(p)} for p in pdfs],
        "answers": answers,
    }


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(temporary, path)


def write_questions(folder, key, candidate, questions):
    """Only the approved questions neither the resume nor answers.md answers."""
    answered = {
        a["question_id"]: a
        for a in candidate.get("logistics_resume", []) + candidate.get("logistics_answers", [])
        if a["answered"]
    }
    open_questions = [q for q in questions if q["id"] not in answered]
    lines = [f"# Questions to ask: {key}", ""]
    if open_questions:
        lines += ["These approved logistics questions are not answered by the resume or by answers.md.", ""]
        lines += [f"{n}. **{q['title']}.** {q['question']}" for n, q in enumerate(open_questions, start=1)]
        lines += ["", "Put the candidate's replies in `answers.md` in this folder and run the screen again."]
    else:
        lines += ["Every approved logistics question is answered. Nothing to ask.", ""]
        lines += [f"- **{q['title']}:** \"{answered[q['id']]['quote']}\"" for q in questions]
    atomic_write(folder / key / "questions-to-ask.md", "\n".join(lines) + "\n")


def attach_costs(result, events):
    for candidate in result["candidates"].values():
        candidate["spent_usd"] = round(sum(e["cost_usd"] for e in events if e["owner"] == candidate["key"]), 4) if events else None


def write_outputs(folder, result, events, request_id, notes=(), unattributed=0.0):
    attach_costs(result, events)
    result["run"] = {"request_id": request_id, "folder": str(folder), "notes": list(notes), "unattributed_usd": unattributed}
    for key, candidate in result["candidates"].items():
        if candidate.get("logistics_resume") or candidate.get("logistics_answers"):
            write_questions(folder, key, candidate, result["questions"])
    report_xlsx.write(folder / "shortlist.xlsx", result, events)
    report_html.write(folder / "structure.html", result, events)
    atomic_write(folder / ".screening" / f"{request_id}.json", json.dumps({"result": result, "events": events}, indent=1, default=str))


def run_screen(canyon, folder, arguments, max_cost=None, on_poll=None):
    """One request to CanyonOS, then its trace, then every output file in the folder."""
    result, request_id, started_ms = canyon.screen(arguments, max_cost, on_poll=on_poll)
    file_order = [r["file_name"] for r in arguments["resumes"]]
    sent_order = [c["key"] for c in sorted(result["candidates"].values(), key=lambda c: file_order.index(c["file_name"]))]
    try:
        trace, futures = canyon.trace(request_id, started_ms)
        events, notes, unattributed = build_events(trace, futures, result, sent_order)
    except RequestFailed as exc:
        events, notes, unattributed = [], [f"The trace could not be read ({exc}); see the request in the CanyonOS dashboard."], 0.0
    write_outputs(folder, result, events, request_id, notes, unattributed)
    result["run"]["spent_usd"] = round(sum(e["cost_usd"] for e in events) + unattributed, 4)
    return result


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    folder = args.folder.resolve()
    arguments = read_folder(folder)
    arguments["settings"] = {
        k: v for k, v in {"scoring_calls_per_candidate": args.scoring_calls, "extra_calls_per_candidate": args.extra_calls}.items() if v
    }
    print(f"Screening {len(arguments['resumes'])} resumes on CanyonOS...", flush=True)
    try:
        result = run_screen(connect(args.machine, args.deployment), folder, arguments, args.max_cost, lambda rid, state: print(f"  request {rid}: {state}", flush=True))
    except RequestFailed as exc:
        raise SystemExit(str(exc))

    ranked, held, run = result["table"]["ranked"], result["table"]["held"], result["run"]
    notes = run["notes"]
    print(f"Request {run['request_id']}: {len(ranked)} ranked, {len(held)} on the hold list, ${run['spent_usd']:.2f} spent.")
    for row in ranked[: result["plan"]["shortlist_size"]]:
        print(f"  {row['rank']:>2}. {row['key']}  {row['total']:.1f}")
    for row in held:
        print(f"  hold: {row['key']}  missed {', '.join(row['missed']) or 'a failed stage'}")
    for note in notes:
        print(f"  note: {note}")
    print(f"Wrote {folder / 'shortlist.xlsx'} and {folder / 'structure.html'}")


if __name__ == "__main__":
    main()
