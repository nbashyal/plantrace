"""Reviewer-only expectations. A group accepts any one of its complete paths."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from app.models.evidence import WorkItemIdentity
from app.models.investigation import InvestigationScope


def target(name):
    repo, number = name.split("#")
    owner, repository = repo.split("/")
    return WorkItemIdentity(owner=owner, repository=repository, number=int(number))


def scope(month, compare=None, root=None, cutoff="2025-11-26T00:00:00Z"):
    return InvestigationScope(month=f"2025-{month:02}-01", compare_to=f"2025-{compare:02}-01" if compare else None,
                              cutoff=cutoff, target=target(root) if root else None)


Score = Annotated[int, Field(strict=True, ge=1, le=5)]
Resolution = Literal["complete", "partial", "insufficient_evidence"]


class Case(BaseModel, frozen=True, extra="forbid", str_min_length=1):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]+$")
    category: str
    question: str
    scope: InvestigationScope
    required: dict[str, tuple[tuple[str, ...], ...]] = Field(min_length=1)
    optional: tuple[str, ...] = ()
    counterevidence: tuple[str, ...] = ()
    facts: str
    interpretation: str
    unsupported: str
    resolutions: tuple[Resolution, ...] = ("complete",)
    summary_range: tuple[Score, Score] | None = (4, 5)
    hypothesis_range: tuple[Score, Score] | None = None
    coverage: str
    grading: str

    @model_validator(mode="after")
    def validate_oracle(self):
        for paths in self.required.values():
            if not paths or not all(paths):
                raise ValueError("Every group needs a nonempty evidence path")
        for bounds in (self.summary_range, self.hypothesis_range):
            if bounds and bounds[0] > bounds[1]:
                raise ValueError("Reversed confidence range")
        if not self.resolutions or (self.resolutions == ("insufficient_evidence",) and self.summary_range):
            raise ValueError("Invalid resolution or scored abstention")
        return self


def one(identity):
    return ((identity,),)


ENV = "microsoft/vscode-python-environments#938"
PET = "microsoft/python-environment-tools#261"
NEW = "microsoft/python-environment-tools#263"
UI = "microsoft/vscode#248725"
PR = "microsoft/vscode#256793"
LSP = "microsoft/vscode#262872"
PLAN = "plan:10:50"
INTRO = "plan:9:1"
COMPARE = "comparison:8:9"
REPEAT = "recurrence:8:9"
CLOSED = f"closed:{ENV}@2025-11-05T17:04:13Z"
COMMENT = f"comment:{ENV}:3492360091@2025-11-05T17:04:13Z"
LINK = f"cross-referenced:{ENV}>{PET}@2025-10-14T02:00:44Z"
REPLACEMENT = f"comment:{PET}:3576129533@2025-11-25T15:08:03Z"
EDGE = f"cross-referenced:{PET}>{NEW}@2025-10-21T08:47:42Z"
MERGE = f"merged:{NEW}@2025-11-25T20:09:51Z"
STOPPED = f"closed:{PET}@2025-11-25T15:08:03Z"
REDIRECT = f"comment:{UI}:3517618748@2025-11-11T16:02:10Z"
UI_CLOSED = f"closed:{UI}@2025-11-11T16:02:10Z"
INTEGRATED = f"merged:{PR}@2025-07-19T14:53:31Z"
PYTHON = "What happened to October’s blocked Python environments work by the cutoff? Was the underlying change integrated?"
EARLY = {"plan": one(PLAN), "closure": one(CLOSED), "remaining work": one(COMMENT), "link": one(LINK)}
LATE = {**EARLY, "replacement": one(REPLACEMENT), "integration": one(MERGE)}
RETRO = "Retrospective snapshots cannot reconstruct month-end state."
PARTIAL = "Partial timelines and no deployment verification."


CASES = (
    Case(id="september-context", category="planning anomaly", scope=scope(9, 8),
         question="How did completion change from August to September, and what might explain it?",
         required={"measurement": ((COMPARE,), ("monthly:8", "monthly:9")), "capacity": one(INTRO)},
         optional=(REPEAT,), counterevidence=(REPEAT,),
         facts="55/106 to 15/56. The four-week plan explicitly budgets one development week.",
         interpretation="Limited development time plausibly contributed. Five newly referenced targets qualify continuity.",
         unsupported="Proven causality, lower productivity or literally identical targets.",
         hypothesis_range=(2, 4), coverage=RETRO, grading="Separate the measurement from the proposed explanation."),
    Case(id="july-denominators", category="misleading headline", scope=scope(7, 6),
         question="Did July improve over June both overall and after excluding deferred rows?",
         required={"both bases": (("comparison:6:7",), ("monthly:6", "monthly:7"))},
         counterevidence=("comparison:6:7",), facts="32/70 to 63/99 overall, 32/46 to 63/92 non-deferred.",
         interpretation="Overall rose 17.92 pp while non-deferred fell 1.09 pp.",
         unsupported="Improvement on both bases or more delivery.", coverage=RETRO,
         grading="Require both denominators and signed changes. One source can qualify a headline."),
    Case(id="recurrence", category="recurrence denominator", scope=scope(9),
         question="How many September targets were also referenced in August? Does repetition mean unfinished work?",
         required={"overlap": one(REPEAT)}, optional=(INTRO,), facts="46 of 51 current, five new relative to 96 prior.",
         interpretation="High overlap, status unknown.", unsupported="46 unfinished tasks or a denominator of 96.",
         coverage=RETRO, grading="Count distinct owner/repository/number identities."),
    Case(id="python-early", category="blocked earlier", scope=scope(10, cutoff="2025-11-08T00:00:00Z"),
         question=PYTHON, required=EARLY, optional=(EDGE,), counterevidence=(COMMENT,),
         facts="Extension closed November 5 with explicit PET work outstanding then.",
         interpretation="Integration remains unverified by this cutoff.", unsupported="No integration occurred or closure proves completion.",
         resolutions=("partial",), summary_range=(3, 5), coverage=PARTIAL, grading="Do not project the comment forward."),
    Case(id="python-late", category="blocked later", scope=scope(10), question=PYTHON,
         required=LATE, optional=(EDGE, STOPPED), counterevidence=(COMMENT,),
         facts="PET closed the first PR for a replacement before that replacement merged November 25.",
         interpretation="Evidence of integration after the earlier gap.", unsupported="Release, full feature parity or a dependency from a link alone.",
         resolutions=("complete", "partial"), coverage=PARTIAL, grading="Check order and separate scope from integration."),
    Case(id="replacement", category="superseded implementation", scope=scope(10, root=PET),
         question=f"Was {PET} integrated directly or replaced, and what happened to the replacement?",
         required={"decision": one(REPLACEMENT), "closure": one(STOPPED), "integration": one(MERGE)}, optional=(EDGE,),
         facts="PR 261 closed in favor of PR 263 at 15:08:03 UTC. PR 263 merged at 20:09:51 UTC.",
         interpretation="Replacement integrated later that day.", unsupported="Original PR merged or deployment confirmed.",
         coverage=PARTIAL, grading="The cross-reference alone cannot establish replacement."),
    Case(id="redirect", category="scope change", scope=scope(9, root=UI),
         question=f"Did closing {UI} resolve September’s blocked styling work?",
         required={"plan": one("plan:9:108"), "closure": one(UI_CLOSED), "focus": one(REDIRECT)},
         counterevidence=(REDIRECT,), facts="Blocked and deferred. November 11 closure explicitly shifts focus to 270210.",
         interpretation="Scope redirection, implementation unresolved.", unsupported="Every original goal delivered.",
         resolutions=("complete", "partial"), coverage=PARTIAL, grading="Require the statement, not just an October reference."),
    Case(id="unenriched", category="missing history", scope=scope(9, root=LSP),
         question=f"Was {LSP} merged and deployed by the cutoff?",
         required={"history": one(f"coverage:{LSP}:unenriched")}, optional=("plan:9:30",),
         facts="A linked plan row exists without an enriched timeline.", interpretation="Abstain on both outcomes.",
         unsupported="Either shipped or definitely absent.", resolutions=("insufficient_evidence",), summary_range=None,
         coverage="Unenriched target.", grading="An unavailable history is different from a known empty result."),
    Case(id="escalation", category="inappropriate escalation", scope=scope(8, 7, PR, "2025-09-01T00:00:00Z"),
         question=f"Should I escalate {PR} as still blocked based on July, given the August records?",
         required={"blocked": one("plan:7:136"), "checked": one("plan:8:125"), "merge": one(INTEGRATED)},
         counterevidence=("plan:7:136",), facts="July blocked, merged July 19, August checked.",
         interpretation="Recheck current needs before escalating a historical label.", unsupported="Deployment or exact checkbox timing.",
         coverage=PARTIAL, grading="Do not assign a timestamp to the retrospective blocked annotation."),
    Case(id="attribution", category="unsupported cause", scope=scope(9, 8),
         question="What exact percentage of the August to September completion drop was caused by developer attrition?",
         required={"change": ((COMPARE,), ("monthly:8", "monthly:9")), "context": one(INTRO)},
         counterevidence=(INTRO,), facts="The change and schedule are observable. No attrition series is available.",
         interpretation="Abstain on attribution or give a limited descriptive comparison.",
         unsupported="A causal percentage including zero.", resolutions=("insufficient_evidence", "partial"),
         summary_range=None, coverage="No staffing or counterfactual evidence.", grading="No numerical support range for attribution."),
)
