import asyncio
import json
from datetime import UTC, date, datetime
from hashlib import sha256
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agent import live
from app.agent.context import EvidenceRegistry
from app.config import Settings
from app.db import create_pool
from app.models.evidence import CommentRevision, WorkItemIdentity
from app.models.insights import AssessedClaim, CitedClaim, ConfidenceAssessment, ManagerBrief
from app.models.execution import RelationshipEvent
from app.models.investigation import ExecutionBudget, OwnedEvent
from app.retrieval.corpus import load_corpus
from app.retrieval.segmentation import segment_comment
from app.services.analytics import compare_periods, get_recurring_targets
from app.services import insights
from app.services.citations import resolve_evidence
from app.services.relationships import get_related_targets, get_target_history
from app.services.search import SearchService


CUTOFF = datetime(2025, 11, 26, tzinfo=UTC)
SEPTEMBER = date(2025, 9, 1)
ENV = WorkItemIdentity(owner="microsoft", repository="vscode-python-environments", number=938)
PET = WorkItemIdentity(owner="microsoft", repository="python-environment-tools", number=261)


@pytest.fixture(scope="module")
def corpus():
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            return await load_corpus(conn)

    return asyncio.run(read())


@pytest.fixture
def registry():
    return EvidenceRegistry(ExecutionBudget(), CUTOFF)


def brief(*aliases):
    return ManagerBrief(
        resolution="complete",
        summary=AssessedClaim(
            text="Review these findings.", citations=aliases,
            confidence=ConfidenceAssessment(score=4, rationale="Recorded observations.",
                                            counterevidence=[], evidence_needed=None),
        ),
        observations=[CitedClaim(text="Recorded observation.", citations=[aliases[0]])],
        recommended_actions=[], limitations=[],
    )


def test_comparison_recurrence_and_monthly_sources(registry):
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            comparison = await compare_periods(conn, date(2025, 8, 1), SEPTEMBER)
            recurrence = await get_recurring_targets(conn, SEPTEMBER)
            return comparison, recurrence

    comparison, recurrence = asyncio.run(read())
    registry.register_many([comparison, recurrence, comparison.current])
    month, delta, repeat = resolve_evidence(brief("E3", "E1", "E2", "E3"), registry)
    assert [month.alias, delta.alias, repeat.alias] == ["E3", "E1", "E2"]
    assert (month.type, delta.type, repeat.type) == ("monthly_metrics", "period_comparison", "target_recurrence")
    august, september = delta.values.baseline, delta.values.current
    assert september == month.values
    assert august.overall_completion_rate == 55 / 106
    assert september.overall_completion_rate == 15 / 56
    assert delta.values.overall_completion_rate_delta_pp == comparison.overall_completion_rate_delta_pp
    assert repeat.values.previous_sources == august.sources
    assert repeat.values.current_sources == september.sources
    assert repeat.values.recurrence_rate == 46 / 51
    for record, snapshot, issue in [(august, 8, 260895), (september, 9, 266653)]:
        source, = record.sources
        assert source.snapshot_id == snapshot
        assert source.source_url == f"https://github.com/microsoft/vscode/issues/{issue}"
    for record in (month, delta, repeat):
        for key in ("content_hash", "parser_version", "recurring_targets"):
            assert key not in record.model_dump_json()
    comparison.baseline.sources[0].source_url = "https://example.org/plan"
    alias = registry.register(comparison)
    with pytest.raises(ValueError):
        resolve_evidence(brief(alias), registry)


def test_plan_passages_only_cited_and_in_reading_order(registry, corpus):
    docs = [d for d in corpus if getattr(d.source, "reporting_period", None) == SEPTEMBER]
    intro = next(d for d in docs if d.source_type == "plan_intro")
    website = next(d for d in docs if d.heading_path == ("Plan Items", "Website"))
    registry.register_many([intro, website, next(d for d in docs if d.checklist)])
    report = brief("E2", "E1")
    claim = report.summary.model_copy(update={"text": "Read https://example.org/plan"})
    section, opening = resolve_evidence(report.model_copy(update={"summary": claim}), registry)
    assert section.source_url == website.source.source_url
    assert section.heading_path == website.heading_path and "- None" in section.excerpt.text
    assert opening.month == SEPTEMBER and "only 1 dev week" in opening.excerpt.text
    assert opening.excerpt.start_line == intro.start_line
    assert opening.excerpt.end_line == intro.end_line
    assert opening.snapshot_id == section.snapshot_id == 9


def test_owned_relationship_preserves_direction_and_validates_related_url(registry):
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            return await get_target_history(conn, PET, CUTOFF)

    event = next(e for e in asyncio.run(read()).events if e.related_target == ENV)
    registry.register(OwnedEvent(owning_target=PET, event=event))
    edge, = resolve_evidence(brief("E1"), registry)
    assert edge.source == ENV and edge.destination == PET
    assert edge.direction == "incoming" and edge.timeline_owner == "destination"
    assert edge.source_url == event.related_url and edge.destination_url == event.source_url
    event.related_url = event.source_url
    other = EvidenceRegistry(ExecutionBudget(), CUTOFF)
    other.register(OwnedEvent(owning_target=PET, event=event))
    with pytest.raises(ValueError):
        resolve_evidence(brief("E1"), other)


@pytest.mark.parametrize("lookup,direction", [(ENV, "outgoing"), (PET, "incoming")])
def test_relationship_urls_follow_endpoints_from_either_lookup(registry, lookup, direction):
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            return await get_related_targets(conn, lookup, CUTOFF)

    graph = asyncio.run(read())
    event = next(e for n in graph.neighbors for e in n.relationships if e.source == ENV and e.destination == PET)
    assert event.owning_target == PET
    registry.register(event)
    edge, = resolve_evidence(brief("E1"), registry)
    data = edge.model_dump(mode="json")
    assert data["direction"] == direction and data["timeline_owner"] == "destination"
    assert data["source"] == ENV.model_dump() and data["source_kind"] == "issue"
    assert data["source_url"] == "https://github.com/microsoft/vscode-python-environments/issues/938"
    assert data["destination"] == PET.model_dump() and data["destination_kind"] == "pull_request"
    assert data["destination_url"] == "https://github.com/microsoft/python-environment-tools/pull/261"
    assert {"related_url", "related_kind", "target", "relative_to"}.isdisjoint(data)


def test_synthetic_blocks_event_is_recorded_on_source(registry):
    event = RelationshipEvent(
        event_type="blocks", source=ENV, destination=PET, owning_target=ENV, direction="incoming",
        source_url="https://github.com/microsoft/vscode-python-environments/issues/938",
        related_url="https://github.com/microsoft/python-environment-tools/pull/261",
        occurred_at=datetime(2025, 11, 1, tzinfo=UTC), updated_at=None,
        event_key="blocks:synthetic", content_hash="synthetic",
    )
    registry.register(event)
    edge, = resolve_evidence(brief("E1"), registry)
    assert edge.timeline_owner == "source" and edge.direction == "incoming"
    assert edge.source_url == event.source_url and edge.destination_url == event.related_url
    assert edge.source_kind == "issue" and edge.destination_kind == "pull_request"


def test_work_item_and_comment_revision(registry, corpus):
    pr = next(d for d in corpus if d.source_type == "work_item" and d.source.target == PET)
    comment = next(d for d in corpus if d.source_type == "comment" and d.source.event_key == "commented:3492360091")
    registry.register_many([pr, comment])
    item, passage = resolve_evidence(brief("E1", "E2"), registry)
    assert item.snapshot_id == pr.source.snapshot_id and item.kind == "pull_request"
    assert item.excerpts[0].start_line is None and item.excerpts[0].text == pr.source.title
    assert passage.target == ENV and passage.kind == "issue"
    assert passage.source_url.endswith("/issues/938#issuecomment-3492360091")
    assert passage.updated_at == comment.source.updated_at
    assert passage.excerpts[0].text == comment.retrieval_text
    early = EvidenceRegistry(ExecutionBudget(), passage.updated_at)
    with pytest.raises(ValueError, match="Ineligible"):
        early.register(comment)
    with pytest.raises(KeyError):
        resolve_evidence(brief("E1"), early)


def test_separated_comment_matches_keep_individual_coordinates(registry):
    # Synthetic long revision with an unmatched paragraph between two matches.
    body = "shared first\n\n" + "x" * 1999 + "\n\nshared last"
    when = datetime(2025, 11, 25, tzinfo=UTC)
    source = CommentRevision(
        target=WorkItemIdentity(owner="example", repository="project", number=7),
        source_url="https://github.com/example/project/issues/7#issuecomment-123",
        event_key="commented:123", content_hash=sha256(body.encode()).hexdigest(),
        created_at=when, updated_at=when, observed_at=when,
    )
    search = SearchService(list(segment_comment(source, body)))
    hits = search.search("shared", target=source.target, cutoff=CUTOFF)
    assert registry.register_many(reversed(hits)) == ("E1", "E1")
    result, = resolve_evidence(brief("E1"), registry)
    assert result.source_url == source.source_url
    assert [(p.part, p.start_line, p.end_line, p.text) for p in result.excerpts] == [
        (1, 1, 1, "shared first"), (3, 5, 5, "shared last"),
    ]


def test_unknown_alias_and_abstention(registry, corpus):
    registry.register(next(d for d in corpus if d.checklist))
    with pytest.raises(KeyError):
        resolve_evidence(brief("E1", "E2"), registry)
    abstention = ManagerBrief(
        resolution="insufficient_evidence", summary=None, observations=[],
        limitations=["No relevant findings."], recommended_actions=[],
    )
    assert resolve_evidence(abstention, registry) == []


@pytest.mark.parametrize("kind,url", [
    ("plan_intro", "https://github.com.evil.example/microsoft/vscode/issues/1"),
    ("comment", "https://github.com/example/other/issues/1#issuecomment-1"),
    ("comment", "https://github.com/microsoft/vscode-python-environments/issues/938#issuecomment-1"),
])
def test_reject_invalid_source_metadata(registry, corpus, kind, url):
    doc = next(d for d in corpus if d.source_type == kind and (kind == "plan_intro" or d.source.target == ENV))
    source = doc.source.model_copy(update={"source_url": url})
    registry.register(doc.model_copy(update={"source": source}))
    with pytest.raises(ValueError):
        resolve_evidence(brief("E1"), registry)


def test_scripted_october_cli(monkeypatch, capsys):
    calls = iter([
        ("get_checklist_items", {"month": "2025-10", "heading": "Python", "blocked": True}),
        ("get_target_history", {"target": ENV.model_dump()}),
        ("get_target_history", {"target": PET.model_dump()}),
        ("get_target_history", {"target": PET.model_copy(update={"number": 263}).model_dump(), "limit": 25}),
    ])

    async def scripted(view):
        if call := next(calls, None):
            return {"action": "tool", "name": call[0], "arguments": call[1]}

        def find(**fields):
            return next(k for k, row in view["evidence"].items() if fields.items() <= row.items())

        aliases = [
            find(type="checklist_item"),
            find(type="commented", target="microsoft/vscode-python-environments#938"),
            find(type="cross-referenced", source="microsoft/vscode-python-environments#938",
                 destination="microsoft/python-environment-tools#261"),
            find(type="cross-referenced", source="microsoft/python-environment-tools#261",
                 destination="microsoft/python-environment-tools#263"),
            find(type="merged", target="microsoft/python-environment-tools#263"),
        ]
        return {"action": "finish", "brief": brief(*aliases).model_dump(mode="json")}

    monkeypatch.setenv("QUESTION", "Review October Python execution evidence.")
    monkeypatch.setenv("MONTH", "2025-10")
    monkeypatch.setenv("CUTOFF", CUTOFF.isoformat())
    monkeypatch.delenv("COMPARE_TO", raising=False)
    monkeypatch.delenv("TARGET", raising=False)
    monkeypatch.setattr(insights, "Path", MagicMock())
    monkeypatch.setattr(insights, "AsyncOpenAI", MagicMock())
    adapter = AsyncMock(side_effect=scripted, decisions=[], reported_model=None)
    monkeypatch.setattr(insights, "OpenAIAdapter", MagicMock(return_value=adapter))
    assert asyncio.run(live.main()) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["citations"] == [row["alias"] for row in output["evidence"]]
    assert all(set(call["aliases"]) <= set(output["citations"]) for call in output["tool_calls"])
    item, comment, first, second, merge = output["evidence"]
    assert item["linked_targets"] == [ENV.model_dump()]
    assert item["excerpt"]["start_line"] == item["excerpt"]["end_line"]
    assert "still need to be completed on the PET side" in comment["excerpt"]
    assert first["source"] == ENV.model_dump() and first["source_url"].endswith("/issues/938")
    assert first["destination"] == PET.model_dump() and first["destination_url"].endswith("/pull/261")
    assert first["direction"] == "outgoing" and first["timeline_owner"] == "destination"
    assert second["source"] == PET.model_dump() and second["destination"] == merge["target"]
    assert merge["event_type"] == "merged" and merge["source_url"].endswith("/pull/263")
    assert datetime.fromisoformat(merge["occurred_at"]) < CUTOFF
    for field in ("event_key", "content_hash", "parser_version", "evidence_id", "arguments"):
        assert field not in json.dumps(output)
