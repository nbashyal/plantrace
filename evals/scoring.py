"""Observable dimensions only. Matching an evidence identity cannot verify prose."""

from collections import Counter
from datetime import UTC

from pydantic import TypeAdapter, ValidationError

from app.models.citations import ResolvedEvidence
from app.models.evidence import WorkItemIdentity
from app.models.insights import ManagerBrief


PUBLIC = TypeAdapter(ResolvedEvidence)


def canonical(t):
    if isinstance(t, dict):
        t = WorkItemIdentity.model_validate(t)
    return f"{t.owner}/{t.repository}#{t.number}"


def stamp(when):
    return when.astimezone(UTC).isoformat().replace("+00:00", "Z")


def snapshots(sources):
    return ",".join(str(s.snapshot_id) for s in sources) or "missing"


def identity(row):
    """Keys for the frozen baseline. Alias, direction of lookup and retrieval rank are immaterial."""
    match row.type:
        case "monthly_metrics":
            return f"monthly:{snapshots(row.values.sources)}"
        case "period_comparison":
            return f"comparison:{snapshots(row.values.baseline.sources)}:{snapshots(row.values.current.sources)}"
        case "target_recurrence":
            return f"recurrence:{snapshots(row.values.previous_sources)}:{snapshots(row.values.current_sources)}"
        case "plan_intro" | "plan_section" | "checklist_item":
            return f"plan:{row.snapshot_id}:{row.excerpt.start_line}"
        case "work_item":
            return f"work:{canonical(row.target)}:{row.snapshot_id}:{row.excerpts[0].part}"
        case "relationship":
            return f"{row.event_type}:{canonical(row.source)}>{canonical(row.destination)}@{stamp(row.occurred_at)}"
        case "comment" | "execution_event" if row.type == "comment" or row.event_type == "commented":
            return f"comment:{canonical(row.target)}:{row.source_url.split('#issuecomment-')[1]}@{stamp(row.updated_at)}"
        case "execution_event":
            return f"{row.event_type}:{canonical(row.target)}@{stamp(row.occurred_at)}"
    raise ValueError("Unknown evidence type")


def groups(case, keys):
    missing = [name for name, paths in case.required.items() if not any(set(path) <= keys for path in paths)]
    return {"missing": missing, "recall": (len(case.required) - len(missing)) / len(case.required),
            "optional": sorted(set(case.optional) & keys),
            "counterevidence": sorted(set(case.counterevidence) & keys)}


def usage(decisions):
    def total(key):
        values = [d.get(key) for d in decisions]
        return sum(values) if values and None not in values else None

    totals = {k: total(k) for k in ("input_tokens", "cached_input_tokens", "output_tokens",
                                    "reasoning_tokens", "latency_ms")}
    inp, out = totals["input_tokens"], totals["output_tokens"]
    totals["total_tokens"] = None if None in (inp, out) else inp + out
    return totals


def behavior(state):
    calls = state.tool_calls
    remaining = state.remaining()
    limits = state.budget
    queried = {canonical(call.arguments["target"]) for call in calls
               if call.name == "get_target_history" and call.outcome not in ("invalid_arguments", "unauthorized", "duplicate")}
    depths = {canonical(t): limits.max_graph_depth - state.remaining(t)["graph_hops"] for t in state.discovered_targets}
    return {
        "outcomes": dict(Counter(c.outcome for c in calls)),
        "calls": len(calls), "decisions": limits.max_model_decisions - remaining["model_decisions"],
        "budget": limits.model_dump(), "evidence_bytes": state.registry.bytes_used,
        "max_discovered_depth": max(depths.values(), default=None),
        "max_queried_depth": max((depths[t] for t in queried), default=None),
        "unqueried": sorted(depths.keys() - queried),
        "history": {canonical(c.arguments["target"]): c.details["coverage"] for c in calls
                    if c.name == "get_target_history" and "coverage" in c.details},
    }


def score(case, result, catalog, *, acquired=None, unsupported=None):
    """Compare public records with independently projected eligible rows, including exact values."""
    raw = result.get("brief")
    finished = result["termination_reason"] == "finished"
    missing = [k for k in ("summary", "hypothesis")
               if isinstance(raw, dict) and isinstance(raw.get(k), dict) and not raw[k].get("confidence")]
    try:
        brief = ManagerBrief.model_validate(raw) if finished else None
    except ValidationError:
        brief = None
    refs = list(brief.citations) if brief else []
    verified = {}
    rows = result.get("evidence", [])
    for row in rows:
        try:
            record = PUBLIC.validate_python(row)
            key = identity(record)
            # An alias is local. All other fields must match an eligible stored representation.
            if {k: v for k, v in row.items() if k != "alias"} in catalog.get(key, []):
                verified[record.alias] = key
        except (ValidationError, ValueError, IndexError, AttributeError):
            continue
    claims = []
    if brief:
        claims = [c for c in (brief.summary, *brief.observations, brief.hypothesis, *brief.recommended_actions) if c]
    cited = {verified[a] for a in refs if a in verified}
    confidence = {}
    challenges = set()
    for name in ("summary", "hypothesis"):
        claim = getattr(brief, name, None)
        if claim:
            challenges.update(verified[a] for a in claim.confidence.counterevidence if a in verified)
            value = claim.confidence.score
            bounds = getattr(case, name + "_range")
            confidence[name] = {
                "score": value, "range": bounds, "in_range": bounds[0] <= value <= bounds[1] if bounds else None,
                "high_unsupported": None if unsupported is None else value >= 4 and name in unsupported,
            }
    structurally_valid = brief is not None if finished else raw is None
    return {
        "termination": result["termination_reason"], "structure_valid": structurally_valid,
        "resolution": brief.resolution if brief else None,
        "resolution_agreement": brief.resolution in case.resolutions if brief and finished else None,
        "limitations_stated": bool(brief.limitations) if brief else None,
        "acquired": groups(case, acquired) if acquired is not None else None,
        "cited": groups(case, cited), "marked_counterevidence": sorted(challenges),
        "citation_integrity": (structurally_valid and len(verified) == len(rows)
                               and refs == result.get("citations") == [r.get("alias") for r in rows]),
        "unresolved": sorted(set(refs) - verified.keys()),
        "claims_with_resolved_support": sum(set(c.citations) <= verified.keys() for c in claims),
        "claims": len(claims), "missing_confidence": missing, "confidence": confidence,
        "usage": usage(result.get("decisions", [])), "semantic_review": "required",
    }
