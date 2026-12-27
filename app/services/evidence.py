import re
from datetime import date

from app.models.evidence import ChecklistResult, Evidence, PlanSnapshot, WorkItemIdentity


_PLAN_URL = re.compile(r"https://github\.com/microsoft/vscode/issues/[0-9]+")


def latest_plan_snapshots(documents: list[Evidence]) -> set[PlanSnapshot]:
    """Select the latest microsoft/vscode snapshot per plan before filtering by month."""
    latest: dict[str, PlanSnapshot] = {}
    for doc in documents:
        source = doc.source
        if not isinstance(source, PlanSnapshot) or not _PLAN_URL.fullmatch(source.source_url):
            continue
        previous = latest.get(source.source_url)
        if previous is None or (source.observed_at, source.snapshot_id) > (
            previous.observed_at, previous.snapshot_id
        ):
            latest[source.source_url] = source
    return set(latest.values())


class EvidenceService:
    """Read the latest retrospective plans represented in the supplied corpus."""

    def __init__(self, documents: list[Evidence]):
        latest = latest_plan_snapshots(documents)
        by_snapshot: dict[int, list[Evidence]] = {}
        for doc in documents:
            source = doc.source
            if isinstance(source, PlanSnapshot) and source in latest:
                by_snapshot.setdefault(source.snapshot_id, []).append(doc)

        self._months: dict[date, list[Evidence]] = {}
        for source in sorted(latest, key=lambda s: s.snapshot_id):
            docs = by_snapshot[source.snapshot_id]
            docs.sort(key=lambda d: (d.start_line, d.part))
            self._months.setdefault(source.reporting_period, []).extend(docs)

    def _plan(self, month: date) -> list[Evidence]:
        period = month.replace(day=1)
        if period not in self._months:
            raise LookupError(f"No planning evidence for {period:%Y-%m}")
        return self._months[period]

    def get_plan_context(self, month: date) -> list[Evidence]:
        return [
            doc for doc in self._plan(month)
            if doc.source_type in {"plan_intro", "plan_section"}
        ]

    def get_checklist_items(
        self,
        month: date,
        *,
        checked: bool | None = None,
        deferred: bool | None = None,
        blocked: bool | None = None,
        heading: str | None = None,
        target: WorkItemIdentity | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> ChecklistResult:
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("limit must be an integer between 1 and 25")
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if heading is not None:
            heading = heading.strip().casefold()

        matches = []
        for doc in self._plan(month):
            item = doc.checklist
            # Each split passage carries the entire structured observation.
            if item is None or doc.part != 1:
                continue
            if checked is not None and item.checked != checked:
                continue
            if deferred is not None and item.deferred != deferred:
                continue
            if blocked is not None and ("blocked" in item.annotations) != blocked:
                continue
            if heading is not None and not any(h.casefold() == heading for h in doc.heading_path):
                continue
            if target is not None and target not in item.linked_targets:
                continue
            matches.append(doc)

        end = offset + limit
        return ChecklistResult(
            total_matches=len(matches), items=matches[offset:end], has_more=end < len(matches)
        )
