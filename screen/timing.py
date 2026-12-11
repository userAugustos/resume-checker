from collections import defaultdict


def critical_path(events, end_id=None):
    """Walk back from end_id (default: the node that ended last), always to the dependency that
    finished last. That chain is what the end waited for."""
    by_id = {e["id"]: e for e in events}
    if not by_id:
        return []
    current = by_id.get(end_id) or max(events, key=lambda e: e["end"])
    path = [current]
    seen = {current["id"]}
    while True:
        deps = [by_id[d] for d in current["deps"] if d in by_id and d not in seen]
        if not deps:
            break
        current = max(deps, key=lambda e: e["end"])
        seen.add(current["id"])
        path.append(current)
    return list(reversed(path))


def path_rows(path):
    rows = []
    previous_end = 0.0
    for event in path:
        rows.append({
            "id": event["id"],
            "owner": event["owner"],
            "stage": event["stage"],
            "phase": event["phase"],
            "start": event["start"],
            "end": event["end"],
            "seconds": round(event["end"] - event["start"], 3),
            "waited_before": round(max(0.0, event["start"] - previous_end), 3),
            "cached": event["cached"],
        })
        previous_end = event["end"]
    return rows


def stage_totals(events, run_path_ids):
    totals = defaultdict(lambda: {
        "calls": 0, "cached": 0, "errors": 0, "input_tokens": 0, "output_tokens": 0,
        "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0, "call_seconds": 0.0,
        "first_start": None, "last_end": None, "critical_seconds": 0.0, "owners": set(),
    })
    for event in events:
        row = totals[event["stage"]]
        usage = event.get("usage") or {}
        row["calls"] += 1
        row["cached"] += 1 if event["cached"] else 0
        row["errors"] += 1 if event.get("error") else 0
        row["input_tokens"] += usage.get("input_tokens", 0)
        row["output_tokens"] += usage.get("output_tokens", 0)
        row["cache_read_tokens"] += usage.get("cache_read_input_tokens", 0)
        row["cache_write_tokens"] += usage.get("cache_creation_input_tokens", 0)
        row["cost_usd"] += event["cost_usd"]
        row["call_seconds"] += event["end"] - event["start"]
        row["first_start"] = event["start"] if row["first_start"] is None else min(row["first_start"], event["start"])
        row["last_end"] = event["end"] if row["last_end"] is None else max(row["last_end"], event["end"])
        if event["id"] in run_path_ids:
            row["critical_seconds"] += event["end"] - event["start"]
        row["owners"].add(event["owner"])
    return totals


def owner_totals(events):
    totals = defaultdict(lambda: {"calls": 0, "cached": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "stored_cost_usd": 0.0, "first_start": None, "last_end": None})
    for event in events:
        row = totals[event["owner"]]
        usage = event.get("usage") or {}
        row["calls"] += 1
        row["cached"] += 1 if event["cached"] else 0
        row["input_tokens"] += usage.get("input_tokens", 0)
        row["output_tokens"] += usage.get("output_tokens", 0)
        row["stored_cost_usd"] += event["cost_usd"]
        row["cost_usd"] += event["cost_usd"] if not event["cached"] else 0.0
        row["first_start"] = event["start"] if row["first_start"] is None else min(row["first_start"], event["start"])
        row["last_end"] = event["end"] if row["last_end"] is None else max(row["last_end"], event["end"])
    return totals


def owner_critical_path(events, owner):
    own = [e for e in events if e["owner"] == owner]
    if not own:
        return []
    last = max(own, key=lambda e: e["end"])
    return critical_path(events, last["id"])
