"""Per-call events for the reports, built from the CanyonOS trace of one request.

CanyonOS records every agent call as a span with its parent and times; a stage call that used a
model carries that model's cost and tokens itself. A model span of its own, when one appears,
counts toward the stage call above it. A stage call belongs to the candidate whose
CandidateAgent.screen call sent it, or to the run."""

STAGES = {
    "DocumentAgent.read_docx": "ingest_docs",
    "PlanAgent.requirements": "requirements",
    "PlanAgent.rubric_criteria": "rubric_criteria",
    "PlanAgent.rubric_weights": "rubric_weights",
    "PlanAgent.run_plan": "run_plan",
    "DocumentAgent.read_resume": "ingest_resume",
    "LogisticsAgent.scan_resume": "logistics_scan",
    "LogisticsAgent.read_answers": "logistics_answers",
    "AdversaryAgent.inspect": "adversary",
    "TriageAgent.triage": "triage",
    "RequirementJudge.judge": "requirement_check",
    "CriterionScorer.score": "criterion_score",
}
ROOT = "Workflow.screen"
CANDIDATE = "CandidateAgent.screen"
RUN_OWNER = "_run"
UNATTRIBUTED = "_unattributed"


def agent_function(name):
    parts = (name or "").split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else name or ""


def _spans(trace, futures):
    spans = {}
    for future in futures:
        spans[future["id"]] = {
            "id": future["id"], "parent": future.get("parent_id"), "name": agent_function(future.get("function")),
            "start_ms": future.get("started_at"), "end_ms": future.get("finished_at"), "model": future.get("model"),
            "input_tokens": future.get("input_tokens") or 0, "output_tokens": future.get("output_tokens") or 0,
            "cost": 0.0, "failed": bool(future.get("failed")), "kind": "model" if future.get("model") else "harness",
            "error": None,
        }
    for block in trace.get("blocks", []):
        span = spans.setdefault(block["future_id"], {
            "id": block["future_id"], "parent": None, "name": agent_function(block["label"]),
            "start_ms": None, "end_ms": None, "model": block.get("model"),
            "input_tokens": 0, "output_tokens": 0, "cost": 0.0, "failed": False, "kind": block.get("kind"), "error": None,
        })
        span["kind"] = block.get("kind") or span["kind"]
        span["cost"] = float(block.get("total_cost") or 0)
        span["input_tokens"] = block.get("input_token_count") or span["input_tokens"]
        span["output_tokens"] = block.get("output_token_count") or span["output_tokens"]
        span["failed"] = span["failed"] or bool(block.get("failed"))
        span["error"] = block.get("error_message")
        span["offset_ms"] = block.get("started_offset_ms")
        span["duration_ms"] = block.get("execution_time_ms")
    return spans


def _ancestors(spans, span):
    seen = set()
    while span and span["parent"] in spans and span["parent"] not in seen:
        seen.add(span["parent"])
        span = spans[span["parent"]]
        yield span


def build_events(trace, futures, result, sent_order):
    """(events, notes, cost not tied to a stage call). sent_order is the candidate keys in the order the Workflow sent their
    CandidateAgent.screen calls, which is the order of the resumes it was given."""
    spans = _spans(trace, futures)
    in_request = {b["future_id"] for b in trace.get("blocks", [])}
    root = next((s for s in spans.values() if s["name"] == ROOT and s["id"] in in_request), None)
    if root is None:
        return [], ["The trace has no Workflow.screen call, so no per-call figures are shown."], 0.0
    request = {root["id"]} | {s["id"] for s in spans.values() if any(a["id"] == root["id"] for a in _ancestors(spans, s))}
    request |= in_request
    origin = root.get("start_ms") or 0
    notes = []

    candidates = sorted((s for s in spans.values() if s["id"] in request and s["name"] == CANDIDATE), key=lambda s: (s["start_ms"] or 0, s["id"]))
    owner_of_candidate_span = {}
    if len(candidates) == len(sent_order):
        owner_of_candidate_span = {s["id"]: key for s, key in zip(candidates, sent_order)}
    elif candidates:
        notes.append(f"The trace has {len(candidates)} CandidateAgent calls for {len(sent_order)} resumes; their costs are shown under the run.")

    close_slots = [
        (target["candidate"], f"close_call_{round_['round']}")
        for round_ in result.get("close_call_rounds", [])
        for target in round_["targets"]
        for _ in range(target["views_added"])
    ]
    close_spans = sorted(
        (s for s in spans.values() if s["id"] in request and s["name"] == "CriterionScorer.score" and s["parent"] == root["id"]),
        key=lambda s: (s["start_ms"] or 0, s["id"]),
    )
    close_owner = {}
    if len(close_spans) == len(close_slots):
        close_owner = {s["id"]: slot for s, slot in zip(close_spans, close_slots)}
    elif close_spans:
        notes.append("The close-call calls in the trace do not match the rounds in the result; their costs are shown under the run.")

    events = {}
    for span in spans.values():
        if span["id"] not in request or span["name"] not in STAGES:
            continue
        owner, phase = RUN_OWNER, "base"
        if span["id"] in close_owner:
            owner, phase = close_owner[span["id"]]
        else:
            for ancestor in _ancestors(spans, span):
                if ancestor["id"] in owner_of_candidate_span:
                    owner = owner_of_candidate_span[ancestor["id"]]
                    break
        start_ms = span["start_ms"] if span["start_ms"] is not None else origin + (span.get("offset_ms") or 0)
        end_ms = span["end_ms"] if span["end_ms"] is not None else start_ms + (span.get("duration_ms") or 0)
        events[span["id"]] = {
            "id": span["id"], "owner": owner, "stage": STAGES[span["name"]], "phase": phase,
            "start": round((start_ms - origin) / 1000, 3), "end": round((end_ms - origin) / 1000, 3),
            "cost_usd": span["cost"], "usage": {"input_tokens": span["input_tokens"], "output_tokens": span["output_tokens"]},
            "models": set(), "error": span["error"] if span["failed"] else None, "cached": False, "deps": [],
        }

    unattributed = 0.0
    for span in spans.values():
        if span["id"] not in request or span["kind"] != "model" or span["id"] in events:
            continue
        stage = next((a for a in _ancestors(spans, span) if a["id"] in events), None)
        if stage is None:
            unattributed += span["cost"]
            continue
        event = events[stage["id"]]
        event["cost_usd"] += span["cost"]
        event["usage"]["input_tokens"] += span["input_tokens"]
        event["usage"]["output_tokens"] += span["output_tokens"]
        if span["model"]:
            event["models"].add(span["model"])
    if unattributed:
        notes.append(f"${unattributed:.4f} of model calls had no stage call above them in the trace; it is counted under the run only.")

    _label_phases(list(events.values()), result)
    _infer_waits(list(events.values()))
    for event in events.values():
        event["models"] = sorted(event["models"])
    return sorted(events.values(), key=lambda e: (e["start"], e["id"])), notes, unattributed


def _label_phases(events, result):
    """Within one candidate, base scoring views come before disagreement views, and the planned
    requirement checks before the tie-breaks; the result says how many of each there were."""
    requirement_views = result["plan"]["requirement_views"] * len(result["requirements"])
    for key, candidate in result["candidates"].items():
        own = sorted((e for e in events if e["owner"] == key), key=lambda e: e["start"])
        base_scores = sum(1 for views in candidate.get("views", {}).values() for v in views if v["phase"] == "base")
        scores = [e for e in own if e["stage"] == "criterion_score" and not e["phase"].startswith("close_call")]
        for index, event in enumerate(scores):
            event["phase"] = "base" if index < base_scores else "disagreement"
        checks = [e for e in own if e["stage"] == "requirement_check"]
        for index, event in enumerate(checks):
            event["phase"] = "base" if index < requirement_views else "tiebreak"


def _infer_waits(events, tolerance=0.05):
    """A call's predecessors are the calls of its own candidate, or of the run, that finished
    before it started; a close-call view waits for every candidate. Walking back to the latest
    of them gives the critical path."""
    for event in events:
        open_to_all = event["phase"].startswith("close_call")
        event["deps"] = [
            other["id"] for other in events
            if other is not event and other["end"] <= event["start"] + tolerance
            and (open_to_all or other["owner"] in (event["owner"], RUN_OWNER))
        ]
