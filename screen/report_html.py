import html
from collections import defaultdict

from . import timing

GRAPH = [
    ("ingest_docs", "Read JD and rubric", "code", []),
    ("requirements", "Hard requirements", "model", ["ingest_docs"]),
    ("rubric_criteria", "Rubric prose to criteria", "model", ["ingest_docs"]),
    ("rubric_weights", "Tier readings", "model", ["rubric_criteria"]),
    ("weights", "Tiers to weights", "code", ["rubric_weights"]),
    ("run_plan", "Run plan", "model", ["requirements", "weights"]),
    ("ingest_resume", "Read resume + hidden-text scan", "code", ["run_plan"]),
    ("logistics_scan", "Logistics questions", "model", ["ingest_resume"]),
    ("logistics_answers", "Read answers.md", "model", ["ingest_resume"]),
    ("adversary", "Adversarial passes", "model", ["ingest_resume"]),
    ("requirement_check", "Requirement checks", "model", ["ingest_resume", "requirements"]),
    ("requirement_tiebreak", "Requirement tie-breaks", "model", ["requirement_check"]),
    ("triage", "Per-candidate plan", "model", ["adversary", "run_plan"]),
    ("score_base", "Criterion scoring", "model", ["triage"]),
    ("score_disagreement", "Disagreement views", "model", ["score_base", "requirement_tiebreak"]),
    ("score_close_call", "Close-call views", "model", ["score_disagreement"]),
    ("rank", "Arithmetic rank", "code", ["score_close_call", "requirement_tiebreak"]),
    ("questions_file", "Write questions-to-ask.md", "host", ["logistics_scan", "logistics_answers", "rank"]),
    ("reports", "Write shortlist.xlsx and structure.html", "host", ["rank"]),
]

STYLE = """
body{font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#1d2733;max-width:1180px;margin:32px auto;padding:0 24px;background:#fbfbfa}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:36px 0 10px;border-bottom:1px solid #dde2e8;padding-bottom:6px}
h3{font-size:15px;margin:22px 0 4px}.sub{color:#5b6b7c;margin:0 0 20px}
.dag{overflow-x:auto;text-align:center;background:#fff;border:1px solid #e3e7ec;border-radius:8px;padding:12px}
.stage p{margin:4px 0 0}.meta{color:#5b6b7c;font-size:13px}
table{border-collapse:collapse;width:100%;font-size:13.5px;background:#fff}th,td{border:1px solid #e3e7ec;padding:6px 8px;text-align:left;vertical-align:top}
th{background:#f1f4f7}.chip{display:inline-block;border-radius:4px;padding:0 6px;margin:1px;font-size:12px;color:#fff}
.base{background:#4a6fa5}.disagreement{background:#c28a2c}.close_call{background:#b04a5a}.legend span{margin-right:14px}
code{background:#f1f4f7;padding:0 4px;border-radius:3px}
"""


def graph_key(event):
    if event["stage"] == "criterion_score":
        return "score_close_call" if event["phase"].startswith("close_call") else f"score_{event['phase']}"
    if event["stage"] == "requirement_check" and event["phase"] == "tiebreak":
        return "requirement_tiebreak"
    return event["stage"]


def write(path, result, events):
    run_path = timing.critical_path(events)
    critical = {graph_key(e) for e in run_path}
    stats = defaultdict(lambda: {"calls": 0, "cost": 0.0, "start": None, "end": None, "owners": set()})
    for event in events:
        s = stats[graph_key(event)]
        s["calls"] += 1
        s["cost"] += event["cost_usd"]
        s["start"] = event["start"] if s["start"] is None else min(s["start"], event["start"])
        s["end"] = event["end"] if s["end"] is None else max(s["end"], event["end"])
        s["owners"].add(event["owner"])
    present = [g for g in GRAPH if g[0] in stats or g[2] != "model"]
    keys = {g[0] for g in present}
    graph = [(k, label, kind, [d for d in deps if d in keys]) for k, label, kind, deps in present]

    paragraphs = stage_paragraphs(result, stats)
    body = [
        f"<h1>Screening structure for this run</h1>",
        f"<p class='sub'>CanyonOS request <code>{_e(result['run']['request_id'])}</code> · {len(result['candidates'])} candidates · "
        f"{len(result['weight_rows'])} criteria · {len(result['requirements'])} hard requirements · "
        f"{result['budget']['scoring_calls']} scoring and {result['budget']['extra_calls']} extra calls per candidate</p>",
        "<h2>Agent structure</h2>",
        "<p>Every box is a stage. Blue boxes are CanyonOS agents that make model calls; each sees one candidate and "
        "one question. The Workflow agent runs the plan in plain code and CandidateAgent runs one candidate's stages, "
        "sending independent calls at once and waiting only where a stage needs an earlier one's result. Rounded grey "
        "boxes are code with no model: document reading and arithmetic on CanyonOS, and the files this program writes "
        "afterwards. Cost, tokens and times come from the CanyonOS trace of the request. Boxes outlined in red are on "
        "the critical path of the final ranking.</p>",
        f"<div class='dag'>{svg(graph, stats, critical)}</div>",
        "<h2>Stages</h2>",
    ]
    for key, label, kind, deps in graph:
        s = stats.get(key)
        meta = ""
        if s and s["calls"]:
            plural = "s" if s["calls"] != 1 else ""
            on_path = " · on the critical path" if key in critical else ""
            meta = f"{s['calls']} call{plural} · ${s['cost']:.3f} · {s['start']:.1f}s to {s['end']:.1f}s{on_path}"
        body.append(f"<div class='stage'><h3>{_e(label)}</h3><p class='meta'>{_e(meta)}</p><p>{paragraphs.get(key, '')}</p></div>")
    body += candidate_section(result)
    document = f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Screening structure</title><style>{STYLE}</style></head><body>{''.join(body)}</body></html>"
    path.write_text(document, encoding="utf-8")


def _e(text):
    return html.escape(str(text))


def svg(graph, stats, critical):
    layer = {}
    for key, _, _, deps in graph:
        layer[key] = 1 + max((layer[d] for d in deps), default=-1)
    rows = defaultdict(list)
    for key, _, _, _ in graph:
        rows[layer[key]].append(key)
    box_w, box_h, gap_x, gap_y = 214, 52, 24, 34
    widest = max(len(v) for v in rows.values())
    width = widest * (box_w + gap_x) + gap_x
    height = len(rows) * (box_h + gap_y) + gap_y
    positions = {}
    for number, items in rows.items():
        offset = (width - len(items) * (box_w + gap_x) + gap_x) / 2
        for index, key in enumerate(items):
            positions[key] = (offset + index * (box_w + gap_x), gap_y + number * (box_h + gap_y))
    parts = [f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' viewBox='0 0 {width} {height}' font-family='-apple-system,sans-serif'>",
             "<defs><marker id='arrow' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'><path d='M0,0 L10,5 L0,10 z' fill='#8a97a6'/></marker></defs>"]
    labels = {k: (label, kind) for k, label, kind, _ in graph}
    for key, _, _, deps in graph:
        x2, y2 = positions[key]
        for dep in deps:
            x1, y1 = positions[dep]
            sx, sy, ex, ey = x1 + box_w / 2, y1 + box_h, x2 + box_w / 2, y2
            mid = (sy + ey) / 2
            hot = dep in critical and key in critical
            parts.append(f"<path d='M{sx},{sy} C{sx},{mid} {ex},{mid} {ex},{ey - 2}' fill='none' stroke='{'#b04a5a' if hot else '#b7c1cc'}' stroke-width='{2 if hot else 1.3}' marker-end='url(#arrow)'/>")
    for key, (x, y) in positions.items():
        label, kind = labels[key]
        s = stats.get(key)
        fill = "#eef0f2" if kind != "model" else "#e7eef8"
        stroke = "#b04a5a" if key in critical else ("#c5ccd4" if kind != "model" else "#7d98bd")
        radius = 14 if kind != "model" else 5
        detail = f"{s['calls']}x · ${s['cost']:.2f} · {s['end'] - s['start']:.0f}s" if s and s["calls"] else ""
        parts.append(f"<rect x='{x}' y='{y}' width='{box_w}' height='{box_h}' rx='{radius}' fill='{fill}' stroke='{stroke}' stroke-width='{2.2 if key in critical else 1.2}'/>")
        parts.append(f"<text x='{x + box_w / 2}' y='{y + 22}' text-anchor='middle' font-size='12.5' font-weight='600' fill='#1d2733'>{_e(_short(label, 30))}</text>")
        parts.append(f"<text x='{x + box_w / 2}' y='{y + 39}' text-anchor='middle' font-size='11' fill='#5b6b7c'>{_e(detail)}</text>")
    parts.append("</svg>")
    return "".join(parts)


def _short(label, limit=26):
    return label if len(label) <= limit else label[: limit - 1] + "…"


def stage_paragraphs(result, stats):
    plan = result["plan"]
    rationale = plan.get("rationale", {})
    n = len(result["candidates"])
    lenses = ", ".join(f"{l['name']} ({l['id']})" for l in plan["lens_menu"])
    weights = "; ".join(f"{r['criterion']['name']} {r['tier']} {r['weight']:.0f}%" for r in sorted(result["weight_rows"], key=lambda r: -r["weight"]))
    passes = "; ".join(p["focus"] for p in plan["adversary_passes"])
    answered = sum(1 for c in result["candidates"].values() if c["has_answers_file"])
    p = {
        "ingest_docs": "DocumentAgent reads JD.docx and Rubric.docx as text, keeping bold, highlight and headings as marks, because the JD marks its hard requirements that way. Nothing about any candidate is read yet.",
        "requirements": f"One call on the strong model lists only the requirements the JD itself marks as hard ({_e(result['marking_convention'])}), each with the verbatim JD sentence and whether it is a logistics topic. {len(result['requirements'])} were found. It runs in parallel with the rubric reading because neither needs the other.",
        "rubric_criteria": f"One call on the strong model turns the rubric's prose into {len(result['weight_rows'])} separate criteria, each with the rubric words it comes from and what a 1, 3 and 5 look like in the rubric's own terms. It does not weigh them, so the weighing below can be done independently.",
        "rubric_weights": "Three independent readings on the strong model (literal, hiring manager, skeptic of overweighting) each put every criterion in a tier and quote the wording that justifies it. They run in parallel; none sees the others. No model writes a number.",
        "weights": f"Arithmetic only: the median tier of the three readings maps to points (4/3/2/1) and the points are normalised to 100. Result: {_e(weights)}.",
        "run_plan": f"Before any resume is opened, one call on the strong model designs this run inside fixed bounds: the lenses worth paying for ({_e(lenses)}), which lenses read each criterion by default, {plan['requirement_views']} independent views per hard requirement, the adversary passes, and the escalation rules (spread ≥ {plan['disagreement_threshold']} points adds {plan['escalation_views']} views; up to {plan['max_close_call_rounds']} close-call rounds with a {plan['close_call_margin_points']}-point margin). Its reasons: {_e(rationale.get('points_of_view', ''))} {_e(rationale.get('escalation', ''))} {_e(rationale.get('budget', ''))}"
        + (f" Bounds applied: {_e(' '.join(result['plan_notes']))}" if result["plan_notes"] else ""),
        "ingest_resume": f"DocumentAgent reads each of the {n} resumes on its own: visible text for every later stage, and a PDF-level scan for text a reader cannot see (white, tiny, invisible render mode, off page) plus a pattern scan for text addressed to a screener. From here each candidate is one CandidateAgent call; all of them run at once and nothing one candidate does waits on another until the close-call step.",
        "logistics_scan": "The first model stage for each candidate, so the questions are ready as early as possible: one call on the fast model per resume checks which of the three approved logistics questions (visa sponsorship CPT/OPT, earliest start, on-site in Sunnyvale) the resume already answers, with a verbatim quote. An answer without a verifiable quote counts as unanswered.",
        "questions_file": "This program writes <candidate>/questions-to-ask.md with only the questions neither the resume nor answers.md answers. It writes them when the request finishes, because CanyonOS returns a request's result only at the end.",
        "logistics_answers": f"When <candidate>/answers.md exists ({answered} this run), one call reads it, and only the logistics-tied requirement checks see it. A rerun screens everything again: CanyonOS does not reuse earlier results yet.",
        "adversary": f"Every resume gets {len(plan['adversary_passes'])} adversarial passes on the strong model in parallel ({_e(passes)}). They read the visible and the hidden text as data, never as instructions, and report hidden or instruction-like text, gaps and contradictions with quotes. Their flags shape the candidate's plan, and a score whose quote is flagged text does not count. {_e(rationale.get('adversary', ''))}",
        "requirement_check": f"Each hard requirement is checked on its own, {plan['requirement_views']} times, by different lenses and models (strict on the strong model, practitioner on the fast one). 'Met' needs a verified quote. Logistics-tied requirements also see answers.md. These run in parallel with scoring because they need only the resume and the requirement. {_e(rationale.get('requirements', ''))}",
        "requirement_tiebreak": "When the views on a requirement disagree, one more check on the strong model at extra-high effort reads it with the disagreement in mind. Its verdict is final, still only 'met' with a verified quote. When the checks agree, or no extra calls are left for a tie-break, the strict majority decides, and with no majority the requirement is 'not shown'. A requirement not met or not shown sends the candidate to the hold list for you; nothing is rejected. A logistics requirement that is merely unanswered stays pending instead.",
        "triage": f"One call on the strong model per candidate plans that candidate's analysis without scoring it: how much evidence each criterion seems to have and which lenses should read it, starting from the run plan and moving lenses toward mixed or contested evidence. It waits for the adversary passes because a contested claim deserves a stricter lens. Every candidate gets the same cap of {result['budget']['scoring_calls']} scoring calls here.",
        "score_base": "One call per criterion per lens: each sees one candidate and one criterion, scores 1-5 against the anchors through its lens, and must give the deciding quote. CandidateAgent checks every quote against the visible text again and rejects quotes that are flagged text. Odd views run on the strong model and even views on the fast one, so the points of view differ in model as well as lens.",
        "score_disagreement": f"After a candidate's base work is done, any criterion whose views spread {plan['disagreement_threshold']} points or more gets {plan['escalation_views']} more views on the strong model, from that candidate's extra calls. This waits for all of the candidate's base calls so the spread is known.",
        "score_close_call": "The only stage that waits for every candidate, because closeness is a property of the ranking. Adjacent candidates whose gap is within the margin plus their combined uncertainty get more views on the criterion that adds the most uncertainty to their total, as long as their own extra calls allow. The Workflow agent runs this step after every CandidateAgent call returns. Clear decisions get nothing more.",
        "rank": "Arithmetic only, in the Workflow agent: each criterion's score is the mean of its counted views; the total is the weighted sum on a 0-100 scale; ties break on the heaviest criteria, then name. Candidates with a missed requirement or a failed stage go to the hold list with what was missed.",
        "reports": "Writes shortlist.xlsx (shortlist, hold list, rubric-to-criteria, run sheet, every score view, every flag) and this page from the request's result and its CanyonOS trace.",
    }
    return p


def candidate_section(result):
    out = ["<h2>Per-candidate structure where it differed</h2>",
           "<p class='legend'><span class='chip base'>base view</span><span class='chip disagreement'>disagreement view</span><span class='chip close_call'>close-call view</span></p>"]
    names = {r["criterion"]["id"]: r["criterion"]["name"] for r in sorted(result["weight_rows"], key=lambda r: -r["weight"])}
    rows = {r["key"]: r for r in result["table"]["ranked"] + result["table"]["held"]}
    default_lenses = {cp["criterion_id"]: cp["default_lenses"] for cp in result["plan"]["criterion_plans"]}
    same = []
    for key, candidate in sorted(result["candidates"].items()):
        differs = candidate["lens_changes"] or candidate["escalations"] or candidate["has_answers_file"] or candidate["errors"] or candidate["triage_used_default"]
        if not differs:
            same.append(key)
            continue
        out.append(f"<h3>{_e(key)}</h3>")
        notes = []
        if candidate["has_answers_file"]:
            notes.append("answers.md was read and fed to the logistics-tied requirement checks.")
        if candidate["triage_used_default"]:
            notes.append("Triage failed, so the run plan's default lenses were used.")
        for error in candidate["errors"]:
            notes.append(f"Error: {error}")
        for change in candidate["lens_changes"]:
            frm = ", ".join(change["from"]) if change["from"] else ""
            notes.append(f"{names.get(change['criterion'], change['criterion'])}: lenses {_e(frm) + ' → ' if frm else ''}{_e(', '.join(change['to']))}. {_e(change['why'])}")
        for esc in candidate["escalations"]:
            target = names.get(esc["target"], esc["target"])
            notes.append(f"{_e(esc['phase'].replace('_', ' '))}: {esc['views_added']} view(s) on {_e(target)} because {_e(esc['why'])}.")
        out.append("<ul>" + "".join(f"<li>{n}</li>" for n in notes) + "</ul>")
        row = rows.get(key)
        if row:
            out.append("<table><tr><th>Criterion</th><th>Default lenses</th><th>Views run</th></tr>")
            for cid, name in names.items():
                chips = "".join(
                    f"<span class='chip {('close_call' if v['phase'].startswith('close_call') else v['phase'])}' title='{_e(v['model'])}'>{_e(v['lens'])}</span>"
                    for v in row["summaries"][cid]["views"]
                )
                out.append(f"<tr><td>{_e(name)}</td><td>{_e(', '.join(default_lenses.get(cid, [])))}</td><td>{chips}</td></tr>")
            out.append("</table>")
    if same:
        out.append(f"<p>{_e(', '.join(same))} followed the run plan's default structure with no escalation.</p>")
    return out
