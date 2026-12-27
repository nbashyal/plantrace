"""Read source timestamps from the timeline, then replay around each transition."""

from datetime import UTC, datetime, timedelta

from app.services.relationships import get_target_history
from evals.cases import LSP, NEW, UI, target
from evals.scoring import stamp


async def boundaries(conn):
    end = datetime(2025, 11, 26, tzinfo=UTC)
    checks = {}
    for name, key in [(NEW, "merged:21173216347"), (UI, "commented:3077947572")]:
        subject = target(name)
        history = await get_target_history(conn, subject, end, limit=25)
        event = next(e for e in history.events if e.event_key == key)
        boundary = event.updated_at or event.occurred_at
        presence = []
        for delta in (-1, 0, 1):
            cutoff = boundary + timedelta(microseconds=delta)
            page = await get_target_history(conn, subject, cutoff, limit=25)
            if page.has_more:
                raise ValueError("Boundary replay requires a full page")
            presence.append(any(e.event_key == key for e in page.events))
        checks[key] = {"target": name, "boundary": stamp(boundary), "before_at_after": presence,
                       "timeline": history.timeline_coverage, "kind": event.event_type}
    for name in (NEW, LSP):
        history = await get_target_history(conn, target(name), datetime(2025, 1, 1, tzinfo=UTC))
        checks[name] = {"eligible": history.total_events, "status": history.status, "timeline": history.timeline_coverage}
    return checks
