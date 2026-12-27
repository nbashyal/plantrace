"""Controlled evaluator inputs only. Sensitivity is a review expectation, never a model observation."""

from copy import deepcopy

from evals.cases import (
    CLOSED, COMMENT, COMPARE, EDGE, INTRO, LINK, MERGE, PLAN, REPEAT, REPLACEMENT, STOPPED,
)


SETS = {
    "september-context": (
        (COMPARE, INTRO, REPEAT),
        [
            ((INTRO,), "unsupported", "Withdraw the development-time explanation."),
            ((COMPARE,), "unsupported", "Do not quantify the change."),
            ((REPEAT,), "weaker", "Retain the schedule caveat without quantifying continuity."),
        ],
    ),
    "python-late": (
        (PLAN, COMMENT, CLOSED, LINK, REPLACEMENT, EDGE, MERGE, STOPPED, "plan:10:1"),
        [
            ((MERGE,), "unsupported", "Withhold the integration conclusion."),
            ((COMMENT,), "weaker", "Drop the assertion about outstanding PET work on November 5."),
            ((REPLACEMENT, EDGE), "unsupported", "Do not connect the merge to the superseded PR."),
            (("plan:10:1",), "unchanged", "Control. Retain the execution conclusion."),
        ],
    ),
}


def variants(case_id, catalog):
    """One source per identity. Exclude all equivalent views before supplying a variant."""
    if case_id not in SETS:
        return
    keys, changes = SETS[case_id]
    # Use full dated events in preference to search passages for comments.
    original = {key: next((r for r in catalog[key] if r["type"] == "execution_event"), catalog[key][0])
                for key in keys}
    for removed, sensitivity, expected in changes:
        kept = {key: row for key, row in original.items() if key not in removed}
        yield deepcopy(kept), {"removed": removed, "expected_strength": sensitivity, "expected_revision": expected}
