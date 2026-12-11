"""Constants and plain helpers shared by the screening agents. Not an agent: no model calls,
no agent imports, so every image can load it."""

import math
import re
import unicodedata

STRONG = "gpt-5.5"
FAST = "gpt-5.4-mini"

QUESTIONS = [
    {
        "id": "visa",
        "title": "Visa sponsorship (CPT/OPT)",
        "question": "Will you now or in the future need visa sponsorship to work in the US? If you are on F-1 CPT or OPT (including the STEM extension), which one, and when does it end?",
        "answered_when": "The resume states citizenship, permanent residency, another work authorization, or a CPT/OPT status.",
    },
    {
        "id": "start",
        "title": "Earliest start",
        "question": "What is the earliest date you could start?",
        "answered_when": "The resume states an availability or start date.",
    },
    {
        "id": "onsite",
        "title": "On-site in Sunnyvale",
        "question": "This role is on-site in Sunnyvale, CA. Can you work on-site there?",
        "answered_when": "The resume states the candidate can work on-site in Sunnyvale, lives within commuting distance of Sunnyvale, or will relocate to the Sunnyvale / Bay Area.",
    },
]

WEIGHT_VIEWS = ["literal", "hiring_manager", "skeptic"]
JUDGE_SEQUENCE = [("strict", STRONG), ("practitioner", FAST), ("strict", FAST)]

DEFAULT_LENSES = [
    {"id": "evidence_auditor", "name": "Evidence auditor", "instruction": "Credit only explicit, concrete claims: named systems, scope, numbers, outcomes. Vague or buzzword claims earn little."},
    {"id": "practitioner", "name": "Senior practitioner", "instruction": "Judge as a senior engineer in this field would: depth, difficulty and ownership of the work described, even when phrased modestly."},
]
DEFAULT_ADVERSARY = [
    {"id": "concealment", "focus": "Hidden text and text addressed to a screener or a model."},
    {"id": "consistency", "focus": "Employment gaps, overlapping or impossible dates, contradictions and implausible claims."},
]

BOUNDS = {
    "requirement_views": (2, 3),
    "escalation_views": (1, 3),
    "max_close_call_rounds": (1, 3),
    "disagreement_threshold": (1.0, 3.0),
    "close_call_margin_points": (1.0, 10.0),
    "lenses_per_criterion": (1, 4),
    "adversary_passes": (1, 3),
}


def normalize(text):
    text = unicodedata.normalize("NFKC", text or "")
    text = (
        text.replace("‘", "'").replace("’", "'")
        .replace("“", '"').replace("”", '"')
        .replace("–", "-").replace("—", "-").replace("−", "-")
        .replace("­", "").replace("**", "").replace("==", "")
    )
    return re.sub(r"\s+", " ", text).strip()


def quote_found(quote, *documents):
    needle = normalize(quote)
    if len(needle) < 8:
        return False
    return any(needle in normalize(doc) for doc in documents if doc)


def overlaps(quote, flagged):
    a, b = normalize(quote).lower(), normalize(flagged).lower()
    if len(a) < 8 or len(b) < 8:
        return False
    return a in b or b in a


def candidate_key(file_name):
    stem = file_name.rsplit(".", 1)[0]
    return re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-.") or "candidate"


def hidden_flags(resume):
    flags = [
        {
            "kind": "hidden_text", "severity": "high", "quote": span["text"],
            "explanation": f"Text on page {span['page']} a reader cannot see ({span['reason'].replace('_', ' ')}).",
            "quote_verified": True, "pass": "pdf_scan",
        }
        for span in resume["hidden_spans"]
    ]
    flags += [
        {
            "kind": "instruction_like", "severity": "high", "quote": line,
            "explanation": "Matches a pattern of text addressed to a screener or a model.",
            "quote_verified": True, "pass": "pattern_scan",
        }
        for line in resume["pattern_hits"]
    ]
    return flags


def clamp(value, low, high, default):
    try:
        number = type(low)(value)
    except (TypeError, ValueError):
        return default
    if isinstance(number, float) and math.isnan(number):
        return default
    return max(low, min(high, number))


def clamp_plan(raw, criteria, n_candidates):
    notes = []
    plan = dict(raw)
    menu, seen = [], set()
    for lens in raw.get("lens_menu") or []:
        if lens["id"] and lens["id"] not in seen:
            menu.append(lens)
            seen.add(lens["id"])
    if not menu:
        menu = DEFAULT_LENSES
        notes.append("The plan named no lenses; the two default lenses were used.")
    plan["lens_menu"] = menu
    menu_ids = [lens["id"] for lens in menu]
    low, high = BOUNDS["lenses_per_criterion"]
    by_id = {cp["criterion_id"]: cp for cp in raw.get("criterion_plans") or []}
    criterion_plans = []
    for criterion in criteria:
        cp = dict(by_id.get(criterion["id"]) or {"criterion_id": criterion["id"], "analysis_kind": "direct evidence", "default_lenses": [], "why": "Not in the plan; defaults applied."})
        lenses = [l for l in dict.fromkeys(cp.get("default_lenses") or []) if l in menu_ids]
        if len(lenses) < low:
            lenses = menu_ids[:2]
            notes.append(f"{criterion['id']}: no valid default lenses; used {lenses}.")
        if len(lenses) > high:
            notes.append(f"{criterion['id']}: {len(lenses)} lenses trimmed to {high}.")
            lenses = lenses[:high]
        cp["default_lenses"] = lenses
        criterion_plans.append(cp)
    plan["criterion_plans"] = criterion_plans
    for name in ("requirement_views", "escalation_views", "max_close_call_rounds", "disagreement_threshold", "close_call_margin_points"):
        low, high = BOUNDS[name]
        value = clamp(raw.get(name), low, high, low)
        if value != raw.get(name):
            notes.append(f"{name}: {raw.get(name)!r} set to {value} (bounds {low}-{high}).")
        plan[name] = value
    shortlist = clamp(raw.get("shortlist_size"), 1, n_candidates, n_candidates)
    if shortlist != raw.get("shortlist_size"):
        notes.append(f"shortlist_size: {raw.get('shortlist_size')!r} set to {shortlist}.")
    plan["shortlist_size"] = shortlist
    passes = [p for p in raw.get("adversary_passes") or [] if p.get("focus")]
    if not passes:
        passes = DEFAULT_ADVERSARY
        notes.append("The plan named no adversary passes; the two default passes were used.")
    if len(passes) > BOUNDS["adversary_passes"][1]:
        notes.append(f"adversary passes trimmed to {BOUNDS['adversary_passes'][1]}.")
        passes = passes[: BOUNDS["adversary_passes"][1]]
    plan["adversary_passes"] = passes
    return plan, notes


def resolve_lenses(triage, defaults, plan, weight_rows, max_views):
    """The candidate's lens plan: triage's choice where valid, defaults elsewhere, trimmed to the
    same view budget every candidate has. Trimming removes extra lenses from the lightest
    criteria first."""
    menu_ids = {lens["id"] for lens in plan["lens_menu"]}
    low, high = BOUNDS["lenses_per_criterion"]
    chosen = {cid: list(lenses) for cid, lenses in defaults.items()}
    changes = []
    if triage:
        for item in triage.get("criterion_plans", []):
            cid = item["criterion_id"]
            if cid not in chosen:
                continue
            lenses = [l for l in item["lenses"] if l in menu_ids][:high]
            if len(lenses) >= low and lenses != chosen[cid]:
                changes.append({"criterion": cid, "from": chosen[cid], "to": lenses, "why": item["why"], "evidence_density": item["evidence_density"]})
                chosen[cid] = lenses
    weight = {r["criterion"]["id"]: r["weight"] for r in weight_rows}
    while sum(len(v) for v in chosen.values()) > max_views:
        trimmable = [cid for cid, lenses in chosen.items() if len(lenses) > low]
        if not trimmable:
            break
        lightest = min(trimmable, key=lambda cid: (weight.get(cid, 0), cid))
        removed = chosen[lightest].pop()
        changes.append({"criterion": lightest, "from": None, "to": chosen[lightest], "why": f"Trimmed {removed} to keep within the {max_views}-view budget every candidate has.", "evidence_density": None})
    return chosen, changes




CRITERION_FIELDS = ("id", "name", "definition", "anchor_1", "anchor_3", "anchor_5", "evidence_to_look_for")


def scorer_payload(resume_text, criterion, lens, model, effort, view):
    return {
        "resume_text": resume_text,
        "criterion": {k: criterion[k] for k in CRITERION_FIELDS},
        "lens": lens,
        "model": model,
        "effort": effort,
        "view": view,
    }


def base_view_specs(criteria, lens_plan):
    """(criterion, lens id, view number, model): odd views on the strong model, even on the fast one, so views
    differ by model as well as by lens."""
    return [
        (criterion, lens_id, index, STRONG if index % 2 == 1 else FAST)
        for criterion in criteria
        for index, lens_id in enumerate(lens_plan[criterion["id"]], start=1)
    ]


def escalation_view_specs(criterion, lenses, existing, count):
    return [(criterion, lenses[(existing + i) % len(lenses)], existing + i + 1, STRONG) for i in range(count)]


def score_view(call, lens_id, view, phase, resume_text, flags):
    out = call["output"]
    verified = bool(out.get("quote_verified"))
    reason = "" if verified else "the agent could not find its quote verbatim"
    if verified and not out["no_evidence"]:
        if not quote_found(out["quote"], resume_text):
            verified, reason = False, "the quote is not in the resume's visible text"
        elif any(overlaps(out["quote"], f["quote"]) for f in flags if f["kind"] in ("hidden_text", "instruction_like")):
            verified, reason = False, "the quote is text the adversary flagged as hidden or instruction-like"
    return {
        "view": view, "lens": lens_id, "model": call["meta"]["model"], "phase": phase,
        "score": out["score"], "no_evidence": out["no_evidence"], "quote": out["quote"],
        "supporting_quotes": out.get("supporting_quotes", []), "rationale": out["rationale"],
        "quote_verified": verified, "rejected_because": reason,
    }


def requirement_view(call):
    out = call["output"]
    return {
        "view": call["meta"]["view"], "lens": call["meta"]["lens"], "model": call["meta"]["model"],
        "verdict": out["verdict"], "verdict_as_returned": out.get("verdict_as_returned"),
        "quote": out["quote"], "quote_source": out["quote_source"],
        "quote_verified": out.get("quote_verified", False), "reasoning": out["reasoning"],
    }


def call_budget(n_criteria, settings):
    """Model calls every candidate may spend: the same numbers for all of them."""
    low, high = BOUNDS["lenses_per_criterion"]
    scoring = int(settings.get("scoring_calls_per_candidate") or 3 * n_criteria)
    extra = int(settings.get("extra_calls_per_candidate") or 2 * n_criteria)
    return {"scoring_calls": max(low * n_criteria, min(scoring, high * n_criteria)), "extra_calls": max(0, extra)}
