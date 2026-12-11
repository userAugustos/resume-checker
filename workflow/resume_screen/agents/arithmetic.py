import math
import statistics

TIER_POINTS = {"essential": 4, "major": 3, "moderate": 2, "minor": 1}
POINTS_TIER = {points: tier for tier, points in TIER_POINTS.items()}
SINGLE_VIEW_SD = 1.0
NO_EVIDENCE_VALUE = 0


def weights_from_tiers(criteria, weight_views):
    """Median tier across the independent readings, then points normalised to 100."""
    rows = []
    for criterion in criteria:
        readings = []
        for view in weight_views:
            match = next((t for t in view["tiers"] if t["criterion_id"] == criterion["id"]), None)
            if match:
                readings.append({"view": view["view"], **match})
        points = [TIER_POINTS[r["tier"]] for r in readings] or [TIER_POINTS["moderate"]]
        median_points = statistics.median_low(points)
        rows.append({
            "criterion": criterion,
            "readings": readings,
            "median_points": median_points,
            "tier": POINTS_TIER[median_points],
        })
    total_points = sum(r["median_points"] for r in rows)
    for row in rows:
        row["weight"] = round(100 * row["median_points"] / total_points, 4)
    return rows


def view_value(view):
    if not view["quote_verified"]:
        return None
    if view["no_evidence"]:
        return NO_EVIDENCE_VALUE
    return view["score"]


def criterion_summary(views):
    """Mean of the valid views, its spread and standard error, and the representative quote:
    the verified quote of the view closest to the mean."""
    valid = [(v, view_value(v)) for v in views]
    valid = [(v, value) for v, value in valid if value is not None]
    if not valid:
        return {"score": None, "n": 0, "spread": None, "se": SINGLE_VIEW_SD * 5, "quote": None, "views": views}
    values = [value for _, value in valid]
    mean = sum(values) / len(values)
    sd = statistics.stdev(values) if len(values) > 1 else SINGLE_VIEW_SD
    with_quote = [(v, value) for v, value in valid if v.get("quote")]
    representative = min(with_quote or valid, key=lambda item: (abs(item[1] - mean), item[0]["view"]))[0]
    return {
        "score": mean,
        "n": len(values),
        "spread": max(values) - min(values),
        "se": sd / math.sqrt(len(values)),
        "quote": representative.get("quote") or None,
        "quote_view": representative["view"],
        "no_evidence": all(v["no_evidence"] for v, _ in valid),
        "views": views,
    }


def candidate_total(weight_rows, summaries):
    total = 0.0
    variance = 0.0
    for row in weight_rows:
        summary = summaries[row["criterion"]["id"]]
        score = summary["score"] if summary["score"] is not None else 0.0
        factor = row["weight"] / 5
        total += factor * score
        variance += (factor * summary["se"]) ** 2
    return round(total, 4), math.sqrt(variance)


def variance_contributions(weight_rows, summaries):
    contributions = []
    for row in weight_rows:
        summary = summaries[row["criterion"]["id"]]
        factor = row["weight"] / 5
        contributions.append(((factor * summary["se"]) ** 2, row["criterion"]["id"]))
    return sorted(contributions, reverse=True)


def rank(candidates, weight_rows):
    """Order by total, then by score on each criterion from the heaviest down, then by key.
    candidates: list of dicts with key, total and summaries."""
    order = sorted(weight_rows, key=lambda r: -r["weight"])

    def sort_key(c):
        by_weight = [-(c["summaries"][r["criterion"]["id"]]["score"] or 0) for r in order]
        return (-c["total"], *by_weight, c["key"])

    ranked = sorted(candidates, key=sort_key)
    for position, candidate in enumerate(ranked, start=1):
        candidate["rank"] = position
    return ranked


def close_calls(ranked, margin_points):
    """Adjacent pairs whose gap is inside the margin plus their combined noise."""
    pairs = []
    for upper, lower in zip(ranked, ranked[1:]):
        gap = upper["total"] - lower["total"]
        noise = math.sqrt(upper["se"] ** 2 + lower["se"] ** 2)
        if gap < margin_points + noise:
            pairs.append({"upper": upper["key"], "lower": lower["key"], "gap": round(gap, 3), "noise": round(noise, 3)})
    return pairs


def requirement_verdict(views):
    """A tie-break runs only when the checks disagreed, and its job is to settle them, so its
    verdict is final. Otherwise the strict majority wins."""
    tiebreaks = [v for v in views if v["lens"] == "tiebreak"]
    if tiebreaks:
        return tiebreaks[-1]["verdict"]
    verdicts = [v["verdict"] for v in views]
    counts = {verdict: verdicts.count(verdict) for verdict in set(verdicts)}
    top = max(counts.values())
    leaders = [v for v, c in counts.items() if c == top]
    if len(leaders) == 1 and top > len(verdicts) / 2:
        return leaders[0]
    return "unclear"


def views_disagree(views):
    return len({v["verdict"] for v in views}) > 1


def build_table(candidates, criteria, requirements, weight_rows):
    rows = []
    for key, candidate in candidates.items():
        summaries = {c["id"]: criterion_summary(candidate.get("views", {}).get(c["id"], [])) for c in criteria}
        total, se = candidate_total(weight_rows, summaries)
        verdicts = {}
        for requirement in requirements:
            views = candidate.get("requirement_views", {}).get(requirement["id"], [])
            verdict = requirement_verdict(views) if views else "unclear"
            pending = verdict == "unclear" and requirement["logistics_topic"] != "none"
            verdicts[requirement["id"]] = {"verdict": verdict, "pending_answer": pending, "views": views}
        missed = [
            rid for rid, r in verdicts.items()
            if r["verdict"] == "not_met" or (r["verdict"] == "unclear" and not r["pending_answer"])
        ]
        rows.append({
            "key": key, "total": total, "se": se, "summaries": summaries, "requirements": verdicts,
            "missed": missed, "incomplete": not candidate.get("complete", False),
        })
    eligible = [r for r in rows if not r["missed"] and not r["incomplete"]]
    held = sorted([r for r in rows if r["missed"] or r["incomplete"]], key=lambda r: (-r["total"], r["key"]))
    return {"ranked": rank(eligible, weight_rows), "held": held}
