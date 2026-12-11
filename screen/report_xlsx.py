from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import timing

HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
HEADER_FONT = Font(color="FFFFFF", bold=True)
SECTION_FONT = Font(bold=True, size=12)
WRAP = Alignment(wrap_text=True, vertical="top")
SHORTLIST_FILL = PatternFill("solid", fgColor="E8F3EA")


def write(path, result, events):
    workbook = Workbook()
    shortlist_sheet(workbook.active, result)
    hold_sheet(workbook.create_sheet("Hold list"), result)
    rubric_sheet(workbook.create_sheet("Rubric to criteria"), result)
    run_sheet(workbook.create_sheet("Run"), result, events)
    views_sheet(workbook.create_sheet("All score views"), result)
    flags_sheet(workbook.create_sheet("Adversary flags"), result)
    workbook.save(path)


def _header(sheet, row, values, widths=None):
    for column, value in enumerate(values, start=1):
        cell = sheet.cell(row=row, column=column, value=value)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = WRAP
    if widths:
        for column, width in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(column)].width = width


def _row(sheet, row, values):
    for column, value in enumerate(values, start=1):
        sheet.cell(row=row, column=column, value=value).alignment = WRAP


def _criteria(result):
    return [r["criterion"] for r in sorted(result["weight_rows"], key=lambda r: -r["weight"])]


def _weight(result, criterion_id):
    return next(r["weight"] for r in result["weight_rows"] if r["criterion"]["id"] == criterion_id)


def logistics_status(candidate, questions):
    resume = {a["question_id"]: a for a in candidate["logistics_resume"]}
    answers = {a["question_id"]: a for a in candidate["logistics_answers"]}
    parts = []
    for question in questions:
        qid = question["id"]
        if resume.get(qid, {}).get("answered"):
            parts.append(f"{question['title']}: {resume[qid]['answer_summary']} (resume)")
        elif answers.get(qid, {}).get("answered"):
            parts.append(f"{question['title']}: {answers[qid]['answer_summary']} (answers.md)")
        else:
            parts.append(f"{question['title']}: asked, no answer yet")
    return "\n".join(parts)


def _views_used(row):
    return sum(len(s["views"]) for s in row["summaries"].values())


def _close_note(result, key):
    notes = []
    for round_ in result["close_call_rounds"]:
        for pair in round_["pairs"]:
            if key in (pair["upper"], pair["lower"]):
                other = pair["lower"] if pair["upper"] == key else pair["upper"]
                notes.append(f"round {round_['round']}: {pair['gap']:.1f} pts from {other}")
    return "; ".join(notes)


def shortlist_sheet(sheet, result):
    sheet.title = "Shortlist"
    criteria = _criteria(result)
    plan = result["plan"]
    headers = ["Rank", "Candidate", "In shortlist", "Total (0-100)", "± (1 s.e.)"]
    widths = [6, 22, 10, 11, 9]
    for criterion in criteria:
        headers += [f"{criterion['name']} ({_weight(result, criterion['id']):.0f}%) score", f"{criterion['name']} quote"]
        widths += [12, 48]
    headers += ["Pending requirements", "Logistics", "High-severity flags", "Close calls", "Views", "Spent $"]
    widths += [24, 42, 10, 30, 8, 9]
    _header(sheet, 1, headers, widths)
    requirement_text = {r["id"]: r["requirement"] for r in result["requirements"]}
    for offset, row in enumerate(result["table"]["ranked"], start=2):
        candidate = result["candidates"][row["key"]]
        values = [row["rank"], row["key"], "yes" if row["rank"] <= plan["shortlist_size"] else "", round(row["total"], 2), round(row["se"], 2)]
        for criterion in criteria:
            summary = row["summaries"][criterion["id"]]
            if summary["score"] is None:
                values += ["no valid view", ""]
            elif summary.get("no_evidence"):
                values += [0, "No supporting text in the resume (every view found none)."]
            else:
                values += [round(summary["score"], 2), summary["quote"] or ""]
        pending = [f"{rid}: {requirement_text[rid]}" for rid, r in row["requirements"].items() if r["pending_answer"]]
        high_flags = sum(1 for f in candidate["flags"] if f["severity"] == "high")
        values += ["\n".join(pending), logistics_status(candidate, result["questions"]), high_flags, _close_note(result, row["key"]), _views_used(row), candidate.get("spent_usd")]
        _row(sheet, offset, values)
        if row["rank"] <= plan["shortlist_size"]:
            for column in range(1, 4):
                sheet.cell(row=offset, column=column).fill = SHORTLIST_FILL
    sheet.freeze_panes = "C2"
    note_row = len(result["table"]["ranked"]) + 3
    sheet.cell(row=note_row, column=1, value=(
        "Total = sum over criteria of weight% x mean score / 5. Scores are means of independent views; "
        "a view counts only if its quote was found verbatim in the resume's visible text and is not text the "
        "adversary flagged. Rank is arithmetic only: total, then the heaviest criteria, then name."
    ))


def hold_sheet(sheet, result):
    headers = ["Candidate", "Requirement", "Requirement (JD wording)", "Verdict", "Evidence quote", "Source", "Reasoning (deciding views)", "Total if it were ranked", "Logistics", "Notes"]
    _header(sheet, 1, headers, [22, 8, 40, 10, 48, 14, 60, 12, 40, 30])
    requirements = {r["id"]: r for r in result["requirements"]}
    row_number = 2
    for row in result["table"]["held"]:
        candidate = result["candidates"][row["key"]]
        notes = "; ".join(candidate["errors"]) if row["incomplete"] else ""
        missed = row["missed"] or [None]
        for rid in missed:
            if rid is None:
                _row(sheet, row_number, [row["key"], "", "", "incomplete", "", "", "", round(row["total"], 2), logistics_status(candidate, result["questions"]), notes or "A stage failed; re-run to complete."])
                row_number += 1
                continue
            requirement = row["requirements"][rid]
            views = requirement["views"]
            deciding = [v for v in views if v["verdict"] == requirement["verdict"]] or views
            quote = next((v["quote"] for v in deciding if v["quote_verified"] and v["quote"]), "")
            source = next((v["quote_source"] for v in deciding if v["quote_verified"] and v["quote"]), "none")
            reasoning = "\n".join(f"view {v['view']} ({v['lens']}, {v['model']}): {v['verdict']}: {v['reasoning']}" for v in views)
            _row(sheet, row_number, [
                row["key"], rid, f"{requirements[rid]['requirement']}\n\"{requirements[rid]['jd_quote']}\"",
                "not met" if requirement["verdict"] == "not_met" else "not shown",
                quote, source, reasoning, round(row["total"], 2), logistics_status(candidate, result["questions"]), notes,
            ])
            row_number += 1
    sheet.cell(row=row_number + 1, column=1, value="Nothing here is rejected. Each row is a hard requirement the checks could not confirm, for you to decide.")


def rubric_sheet(sheet, result):
    views = [v["view"] for v in result["weight_views"]]
    headers = ["Criterion", "Name", "Definition", "Rubric wording it comes from"]
    headers += [f"Tier: {v} reading" for v in views]
    headers += ["Median tier", "Points", "Weight %", "Anchor 1", "Anchor 3", "Anchor 5", "Default lenses", "Analysis"]
    _header(sheet, 1, headers, [9, 22, 40, 48] + [36] * len(views) + [11, 7, 9, 30, 30, 30, 22, 30])
    plans = {cp["criterion_id"]: cp for cp in result["plan"]["criterion_plans"]}
    row_number = 2
    for row in sorted(result["weight_rows"], key=lambda r: -r["weight"]):
        criterion = row["criterion"]
        readings = {r["view"]: r for r in row["readings"]}
        values = [criterion["id"], criterion["name"], criterion["definition"], "\n".join(f"\"{q}\"" for q in criterion["rubric_quotes"])]
        for view in views:
            reading = readings.get(view)
            values.append(f"{reading['tier']}: \"{reading['wording_quote']}\"\n{reading['reasoning']}" if reading else "")
        plan = plans.get(criterion["id"], {})
        values += [row["tier"], row["median_points"], round(row["weight"], 1), criterion["anchor_1"], criterion["anchor_3"], criterion["anchor_5"], ", ".join(plan.get("default_lenses", [])), f"{plan.get('analysis_kind', '')}: {plan.get('why', '')}"]
        _row(sheet, row_number, values)
        row_number += 1
    row_number += 1
    sheet.cell(row=row_number, column=1, value="How tiers become weights").font = SECTION_FONT
    row_number += 1
    _row(sheet, row_number, ["", "Three independent readings each give every criterion a tier with the rubric words behind it. The median tier maps to points (essential 4, major 3, moderate 2, minor 1). Weight = points / sum of points x 100. No model writes a number."])
    row_number += 2
    sheet.cell(row=row_number, column=1, value="Rubric statements not turned into criteria").font = SECTION_FONT
    row_number += 1
    for item in result["criteria_output"]["excluded_statements"]:
        _row(sheet, row_number, ["", "", item["why_not_a_criterion"], f"\"{item['rubric_quote']}\""])
        row_number += 1
    row_number += 1
    sheet.cell(row=row_number, column=1, value="Hard requirements from the JD (gates, not weighted)").font = SECTION_FONT
    row_number += 1
    _row(sheet, row_number, ["", f"Marking: {result['marking_convention']}"])
    row_number += 1
    for requirement in result["requirements"]:
        _row(sheet, row_number, [requirement["id"], requirement["kind"], requirement["requirement"], f"\"{requirement['jd_quote']}\"", f"logistics: {requirement['logistics_topic']}"])
        row_number += 1


def run_sheet(sheet, result, events):
    run = result["run"]
    run_path = timing.critical_path(events)
    run_path_ids = {e["id"] for e in run_path}
    stages = timing.stage_totals(events, run_path_ids)
    owners = timing.owner_totals(events)
    wall = max((e["end"] for e in events), default=0)
    spent = sum(e["cost_usd"] for e in events) + run["unattributed_usd"]
    tokens_in = sum(e["usage"]["input_tokens"] for e in events)
    tokens_out = sum(e["usage"]["output_tokens"] for e in events)

    sheet.column_dimensions["A"].width = 26
    for column in "BCDEFGHIJK":
        sheet.column_dimensions[column].width = 14
    row = 1
    sheet.cell(row=row, column=1, value="Run").font = SECTION_FONT
    for label, value in [
        ("CanyonOS request", run["request_id"]),
        ("Folder", run["folder"]),
        ("Wall-clock (s)", round(wall, 1)),
        ("Critical path (s)", round(sum(e["end"] - e["start"] for e in run_path), 1)),
        ("Spent ($)", round(spent, 4)),
        ("Input tokens", tokens_in),
        ("Output tokens", tokens_out),
        ("Stage calls", len(events)),
        ("Scoring calls per candidate", result["budget"]["scoring_calls"]),
        ("Extra calls per candidate", result["budget"]["extra_calls"]),
        ("Source", "CanyonOS LLM Gateway trace of the request"),
    ] + [("Note", note) for note in run["notes"]]:
        row += 1
        _row(sheet, row, [label, value])

    row += 2
    sheet.cell(row=row, column=1, value="Per stage").font = SECTION_FONT
    row += 1
    _header(sheet, row, ["Stage", "Calls", "Errors", "Input tokens", "Output tokens", "Spent $", "Sum of call s", "Span start", "Span end", "On critical path (s)"])
    for name, total in sorted(stages.items(), key=lambda item: item[1]["first_start"] or 0):
        row += 1
        _row(sheet, row, [
            name, total["calls"], total["errors"], total["input_tokens"], total["output_tokens"],
            round(total["cost_usd"], 4), round(total["call_seconds"], 1), round(total["first_start"], 1),
            round(total["last_end"], 1), round(total["critical_seconds"], 1),
        ])

    row += 2
    sheet.cell(row=row, column=1, value="Per candidate").font = SECTION_FONT
    row += 1
    _header(sheet, row, ["Owner", "Calls", "Input tokens", "Output tokens", "Spent $", "Extra calls used", "Start", "End", "Own critical path (s)", "Critical path"])
    sheet.column_dimensions["J"].width = 90
    for owner, total in sorted(owners.items()):
        path = timing.owner_critical_path(events, owner)
        own_path = [e for e in path if e["owner"] == owner]
        candidate = result["candidates"].get(owner, {})
        row += 1
        _row(sheet, row, [
            owner, total["calls"], total["input_tokens"], total["output_tokens"], round(total["cost_usd"], 4),
            candidate.get("extra_calls_used", ""), round(total["first_start"], 1), round(total["last_end"], 1),
            round(sum(e["end"] - e["start"] for e in own_path), 1),
            " → ".join(f"{e['stage']} ({e['end'] - e['start']:.1f}s)" for e in path),
        ])

    row += 2
    sheet.cell(row=row, column=1, value="Run critical path (what the ranking waited for)").font = SECTION_FONT
    row += 1
    _header(sheet, row, ["Call", "Owner", "Stage", "Phase", "Start", "End", "Seconds", "Idle before"])
    for step in timing.path_rows(run_path):
        row += 1
        _row(sheet, row, [step["id"], step["owner"], step["stage"], step["phase"], step["start"], step["end"], step["seconds"], step["waited_before"]])
    row += 2
    _row(sheet, row, ["", "The path is inferred from the trace: each call's predecessor is the last call of its own candidate, or of the run, that finished before it started. Close-call views wait for every candidate."])


def views_sheet(sheet, result):
    _header(sheet, 1, ["Candidate", "Criterion", "View", "Lens", "Model", "Phase", "Score", "No evidence", "Counted", "Why not counted", "Quote", "Rationale"], [22, 22, 6, 18, 18, 14, 7, 9, 8, 30, 50, 60])
    names = {r["criterion"]["id"]: r["criterion"]["name"] for r in result["weight_rows"]}
    row = 2
    for table in (result["table"]["ranked"], result["table"]["held"]):
        for candidate in table:
            for criterion_id, summary in candidate["summaries"].items():
                for view in summary["views"]:
                    _row(sheet, row, [
                        candidate["key"], names.get(criterion_id, criterion_id), view["view"], view["lens"], view["model"], view["phase"],
                        None if view["no_evidence"] else view["score"], "yes" if view["no_evidence"] else "",
                        "yes" if view["quote_verified"] else "no", view["rejected_because"], view["quote"], view["rationale"],
                    ])
                    row += 1
    sheet.freeze_panes = "C2"


def flags_sheet(sheet, result):
    _header(sheet, 1, ["Candidate", "Kind", "Severity", "Found by", "Quote", "Quote verified", "Explanation"], [22, 18, 9, 14, 60, 9, 70])
    row = 2
    for key, candidate in sorted(result["candidates"].items()):
        for flag in candidate["flags"]:
            _row(sheet, row, [key, flag["kind"], flag["severity"], flag.get("pass") or flag.get("source"), flag["quote"], "yes" if flag.get("quote_verified") else "no", flag["explanation"]])
            row += 1
