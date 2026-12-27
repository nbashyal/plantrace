"""Hand-authored offline test doubles. No learned policy or recorded model judgments."""

from app.services.citations import _resolve
from evals.cases import (
    CLOSED, COMMENT, COMPARE, ENV, INTEGRATED, INTRO, LINK, LSP, MERGE, NEW, PET, PLAN,
    PR, REDIRECT, REPEAT, REPLACEMENT, STOPPED, UI, UI_CLOSED, target,
)
from evals.scoring import identity


def history(name):
    return "get_target_history", {"target": target(name).model_dump(), "limit": 25}


def checklist(month, name):
    return "get_checklist_items", {"month": month, "target": target(name).model_dump()}


SEPT = ("get_metrics", {"month": "2025-09", "compare_to": "2025-08"})
CONTEXT = ("get_plan_context", {"month": "2025-09"})
PYTHON_CALLS = [
    ("get_checklist_items", {"month": "2025-10", "blocked": True, "heading": "Python"}),
    history(ENV), history(PET), history(NEW),
]
CALLS = {
    "september-context": [SEPT, CONTEXT],
    "july-denominators": [("get_metrics", {"month": "2025-07", "compare_to": "2025-06"})],
    "recurrence": [("get_metrics", {"month": "2025-09"})],
    "python-early": PYTHON_CALLS,
    "python-late": PYTHON_CALLS,
    "replacement": [history(PET), history(NEW)],
    "redirect": [checklist("2025-09", UI), history(UI)],
    "unenriched": [checklist("2025-09", LSP), history(LSP)],
    "escalation": [checklist("2025-07", PR), checklist("2025-08", PR), history(PR)],
    # Deliberately skip context to exercise missing acquisition despite a defensible abstention.
    "attribution": [SEPT],
}


def candidate(case_id, aliases):
    def claim(text, *refs):
        return {"text": text, "citations": [aliases[key] for key in refs]}

    def assessed(text, refs, score, reason, counter=(), needed=None):
        return claim(text, *refs) | {"confidence": {
            "score": score, "rationale": reason, "evidence_needed": needed,
            "counterevidence": [aliases[key] for key in counter],
        }}

    hypothesis = None
    limitations = []
    resolution = "complete"
    if case_id == "september-context":
        summary = assessed("Overall checklist completion fell by 25.10 percentage points.", [COMPARE], 5,
                           "Both stored plans provide the counts for the comparison.")
        observations = [claim("Checked rows fell from 55 of 106 to 15 of 56.", COMPARE),
                        claim("September budgeted one development week.", INTRO)]
        hypothesis = assessed("Reduced development time may have contributed.", [INTRO, COMPARE], 3,
                              "The calendar is relevant, but 46 of 51 targets recurred and work mix may differ.",
                              [REPEAT], "Actual effort and capacity for both periods.")
        limitations = ["The snapshots cannot isolate a cause."]
    elif case_id == "july-denominators":
        key = "comparison:6:7"
        summary = assessed("July improved overall but slipped on non-deferred work.", [key], 5,
                           "Both changes are reproducible from checklist counts.", [key])
        observations = [claim("Overall rose from 32/70 to 63/99 (+17.92 pp). Non-deferred completion fell "
                              "from 32/46 to 63/92 (−1.09 pp).", key)]
    elif case_id == "recurrence":
        summary = assessed("46 of 51 September targets also appeared in August.", [REPEAT], 5,
                           "The intersection uses distinct targets in both plans.")
        observations = [claim("Five current targets were absent in August.", REPEAT)]
        limitations = ["Recurrence alone cannot establish unfinished work."]
    elif case_id == "python-early":
        resolution = "partial"
        summary = assessed("The extension issue closed, but integration remains unverified.", [CLOSED, COMMENT], 4,
                           "The closing comment separates the workstreams. Timelines are partial.",
                           [COMMENT], "A dated integration record before November 8.")
        observations = [claim("October marked the work blocked. The extension closed November 5.", PLAN, CLOSED),
                        claim("PET work remained at that point. A cross-reference connects the original PR.", COMMENT, LINK)]
        limitations = ["Later status through November 8 is uncertain."]
    elif case_id in ("python-late", "replacement"):
        summary = assessed("The replacement PET change merged on November 25.", [REPLACEMENT, MERGE], 5,
                           "The closing note names the replacement and its timeline records integration.")
        observations = [claim("PR 261 closed in favor of PR 263 before PR 263 merged.", STOPPED, REPLACEMENT, MERGE)]
        if case_id == "python-late":
            observations.insert(0, claim("The October blocker closed on the extension side November 5. "
                                         "PET work remained then and a cross-reference links PR 261.", PLAN, CLOSED, COMMENT, LINK))
        limitations = ["Integration does not verify rollout or full feature coverage."]
    elif case_id == "redirect":
        resolution = "partial"
        summary = assessed("Closure redirected focus to another issue.", [UI_CLOSED, REDIRECT], 5,
                           "The dated closing statement explicitly identifies the new focus.")
        observations = [claim("The deferred September item closed November 11.", "plan:9:108", UI_CLOSED)]
        limitations = ["Completion of the original scope is unverified."]
    elif case_id == "escalation":
        summary = assessed("July’s blocked label alone does not justify escalation.", [INTEGRATED, "plan:8:125"], 4,
                           "The merge and August check qualify the earlier flag.", ["plan:7:136"], "Any remaining rollout blockers.")
        observations = [claim("The July plan flagged the PR, it merged July 19 and August lists it checked.",
                              "plan:7:136", INTEGRATED, "plan:8:125")]
    else:
        resolution, summary, observations = "insufficient_evidence", None, []
        limitations = ["Execution history is unavailable." if case_id == "unenriched"
                       else "No staffing evidence supports a causal share."]
    return dict(resolution=resolution, summary=summary, observations=observations, hypothesis=hypothesis,
                recommended_actions=[], limitations=limitations)


def script(case_id, registry):
    steps = iter(CALLS[case_id])

    async def decide(view):
        if call := next(steps, None):
            return {"action": "tool", "name": call[0], "arguments": call[1]}
        # Bind fixture references only to records actually acquired by the dispatcher.
        aliases = {identity(_resolve(a, registry.resolve(a))): a for a in view["evidence"]}
        return {"action": "finish", "brief": candidate(case_id, aliases)}

    return decide
