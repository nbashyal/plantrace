"""Read only the local October traces. Return selected measurements, never free text."""

import json
from pathlib import Path


def summarize(data):
    trace, result, totals = data["trace"], data["result"], data["totals"]
    calls, decisions = trace["calls"], result["decisions"]
    depths = [depth for call in calls for depth in call["after"].values()]
    replacement = "microsoft/python-environment-tools#263"
    merge = any(row["type"] == "merged" and row.get("target") == replacement
                for row in trace["evidence"].values())
    return {
        "model": decisions[0]["model"] if not decisions[0].get("error") else None,
        "effort": data.get("requested_reasoning_effort"),
        "status": decisions[0].get("http_status"), "termination": result["termination_reason"],
        "calls": len(calls), "max_calls": trace["budget"]["max_tool_calls"],
        "decisions": len(decisions), "max_decisions": trace["budget"]["max_model_decisions"],
        "depth": max(depths, default=None),
        "discovered": any(replacement in call["after"] for call in calls),
        "merge": merge, "ms": round(totals["loop_ms"]),
        **{key: totals.get(key) for key in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens")},
    }


if __name__ == "__main__":
    for name in ["live", "experiment-b", "experiment-b-fixed", *("experiment-" + x for x in "cdefghij")]:
        path = Path(f"october-python-{name}.log")
        if path.is_file():
            print(name, json.dumps(summarize(json.loads(path.read_text()))))
