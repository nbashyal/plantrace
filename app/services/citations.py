"""Project only cited records from one investigation. No network or database reads."""

import re

from app.agent.context import CommentMatches, EvidenceRegistry
from app.models.citations import (
    CitedComparison, CitedMonth, CitedRecurrence, EventEvidence, Excerpt, Kind,
    NumericalEvidence, PassageEvidence, PlanningEvidence, RelationshipEvidence, ResolvedEvidence,
)
from app.models.evidence import (
    MAX_PASSAGE_CHARS, CommentRevision, Evidence, PlanSnapshot, WorkItemIdentity, WorkItemSnapshot,
)
from app.models.execution import RelationshipEvent
from app.models.insights import ManagerBrief
from app.models.investigation import EvidenceRecord, OwnedEvent
from app.models.metrics import MonthlyMetrics, PeriodComparison, RecurrenceSummary
from app.services.relationships import relationship_endpoints


def _kind(url: str, target: WorkItemIdentity, comment_key: str | None = None) -> Kind:
    """Check the stored URL against its identity before publishing it verbatim."""
    match = re.fullmatch(
        r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/(issues|pull)/([1-9][0-9]*)"
        r"(?:#issuecomment-([1-9][0-9]*))?", url,
    )
    if not match or match[2] in (".", "..") or (
        match[1].lower(), match[2].lower(), match[4]
    ) != (target.owner, target.repository, str(target.number)):
        raise ValueError("Invalid GitHub target URL")
    if comment_key != (f"commented:{match[5]}" if match[5] else None):
        raise ValueError("Invalid comment reference")
    return "pull_request" if match[3] == "pull" else "issue"


def _excerpt(doc: Evidence) -> Excerpt:
    return Excerpt(text=doc.retrieval_text, part=doc.part, start_line=doc.start_line, end_line=doc.end_line)


def _passage(alias: str, record: Evidence | CommentMatches) -> PlanningEvidence | PassageEvidence:
    parts = record.passages if isinstance(record, CommentMatches) else (record,)
    doc = parts[0]
    ref = doc.source
    if isinstance(ref, PlanSnapshot):
        return PlanningEvidence(
            alias=alias, type=doc.source_type, source_url=ref.source_url, month=ref.reporting_period,
            snapshot_id=ref.snapshot_id, observed_at=ref.observed_at, excerpt=_excerpt(doc),
            heading_path=doc.heading_path,
            parent_line_number=doc.checklist.parent_line_number if doc.checklist else None,
            linked_targets=doc.checklist.linked_targets if doc.checklist else (),
        )

    key = ref.event_key if isinstance(ref, CommentRevision) else None
    kind = _kind(ref.source_url, ref.target, key)
    if isinstance(ref, WorkItemSnapshot) and kind != ref.kind:
        raise ValueError("Inconsistent work-item kind")
    if any(part.source.source_url != ref.source_url for part in parts):
        raise ValueError("Inconsistent comment sources")
    return PassageEvidence(
        alias=alias, type=doc.source_type, source_url=ref.source_url, target=ref.target, kind=kind,
        snapshot_id=ref.snapshot_id if isinstance(ref, WorkItemSnapshot) else None,
        created_at=ref.created_at, updated_at=ref.updated_at, excerpts=tuple(map(_excerpt, parts)),
    )


def _event(alias: str, record: OwnedEvent | RelationshipEvent) -> EventEvidence | RelationshipEvidence:
    owner = record.owning_target
    event = record.event if isinstance(record, OwnedEvent) else record
    key = event.event_key if event.event_type == "commented" else None
    owner_kind = _kind(event.source_url, owner, key)
    common = dict(
        alias=alias, event_type=event.event_type, occurred_at=event.occurred_at, updated_at=event.updated_at,
    )
    if isinstance(event, RelationshipEvent):
        source, destination, direction = event.source, event.destination, event.direction
        related = destination if owner == source else source
    elif event.related_target:
        related = event.related_target
        source, destination = relationship_endpoints(owner, related, event.event_type)
        direction = "outgoing" if source == owner else "incoming"
    else:
        text = event.body if event.event_type == "commented" else None
        if text and len(text) > MAX_PASSAGE_CHARS:
            text = text[:MAX_PASSAGE_CHARS - 1] + "…"
        return EventEvidence(
            type="execution_event", target=owner, source_url=event.source_url, kind=owner_kind,
            excerpt=text, milestone_title=event.milestone_title, **common,
        )

    if (not event.related_url or source == destination
            or (source, destination) != relationship_endpoints(owner, related, event.event_type)):
        raise ValueError("Invalid relationship endpoints")
    # Stored URLs follow timeline ownership. Public URLs follow the directed endpoints.
    endpoints = {
        owner: (event.source_url, owner_kind),
        related: (event.related_url, _kind(event.related_url, related)),
    }
    source_url, source_kind = endpoints[source]
    destination_url, destination_kind = endpoints[destination]
    return RelationshipEvidence(
        type="relationship", direction=direction, timeline_owner="source" if owner == source else "destination",
        source=source, source_url=source_url, source_kind=source_kind,
        destination=destination, destination_url=destination_url, destination_kind=destination_kind, **common,
    )


def _resolve(alias: str, record: EvidenceRecord | CommentMatches) -> ResolvedEvidence:
    if isinstance(record, (Evidence, CommentMatches)):
        return _passage(alias, record)
    if isinstance(record, (OwnedEvent, RelationshipEvent)):
        return _event(alias, record)
    if isinstance(record, MonthlyMetrics):
        return NumericalEvidence(alias=alias, type="monthly_metrics",
                                 values=CitedMonth.model_validate(record, from_attributes=True))
    if isinstance(record, PeriodComparison):
        return NumericalEvidence(alias=alias, type="period_comparison",
                                 values=CitedComparison.model_validate(record, from_attributes=True))
    if isinstance(record, RecurrenceSummary):
        return NumericalEvidence(alias=alias, type="target_recurrence",
                                 values=CitedRecurrence.model_validate(record, from_attributes=True))
    raise TypeError("Unsupported evidence record")


def resolve_evidence(brief: ManagerBrief, registry: EvidenceRegistry) -> list[ResolvedEvidence]:
    """Follow first citation order and fail the whole result on an unknown alias."""
    return [_resolve(alias, registry.resolve(alias)) for alias in brief.citations]
