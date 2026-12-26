import asyncio
from datetime import date, timedelta

import pytest

from app.config import Settings
from app.db import create_pool
from app.models.evidence import ChecklistResult, WorkItemIdentity
from app.retrieval.corpus import load_corpus
from app.services.evidence import EvidenceService


SEPTEMBER = date(2025, 9, 23)
OCTOBER = date(2025, 10, 1)


@pytest.fixture(scope="module")
def corpus():
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            return await load_corpus(conn)

    return asyncio.run(read())


@pytest.fixture(scope="module")
def service(corpus):
    return EvidenceService(corpus[::-1])


def test_context_in_source_order(service, corpus):
    intro, endgame, website = service.get_plan_context(SEPTEMBER)
    assert intro.source_type == "plan_intro"
    assert "only 1 dev week" in intro.retrieval_text
    assert endgame.heading_path == ("Endgame",)
    assert website.source_type == "plan_section"
    assert website.heading_path == ("Plan Items", "Website")
    assert website.retrieval_text == "Plan Items > Website\n- None"
    assert website.start_line == website.end_line == 99
    assert website.source.retrospective and website.source.snapshot_id == 9
    assert any(d is website for d in corpus)
    may = service.get_plan_context(date(2025, 5, 31))
    assert "extend the iteration by one week" in may[0].retrieval_text


def test_blocked_items_include_unlinked_observations(service):
    result = service.get_checklist_items(SEPTEMBER, blocked=True)
    assert result.total_matches == 3 and not result.has_more
    assert [d.start_line for d in result.items] == [66, 107, 108]
    active, unlinked, deferred = result.items
    assert not unlinked.checklist.linked_targets
    assert service.get_checklist_items(SEPTEMBER, blocked=True, deferred=True).items == [
        unlinked, deferred
    ]
    assert service.get_checklist_items(SEPTEMBER, blocked=True, deferred=False).items == [active]
    assert service.get_checklist_items(SEPTEMBER, blocked=False).total_matches == 53
    assert service.get_checklist_items(SEPTEMBER, checked=False).total_matches == 41
    assert service.get_checklist_items(SEPTEMBER, checked=True).total_matches == 15


@pytest.mark.parametrize("number, deferred, line", [(248725, True, 108), (251621, False, 66)])
def test_combined_filters_and_identity(service, corpus, number, deferred, line):
    target = WorkItemIdentity(owner="microsoft", repository="vscode", number=number)
    result = service.get_checklist_items(
        SEPTEMBER, checked=False, blocked=True, deferred=deferred,
        heading="dEfErReD" if deferred else "ai", target=target,
    )
    assert result.total_matches == 1
    (original,) = (
        d for d in corpus if d.checklist and d.source.snapshot_id == 9 and d.start_line == line
    )
    assert result.items[0] is original
    assert service.get_checklist_items(SEPTEMBER, target=target, blocked=False).items == []


def test_cross_repository_target_and_parent(service):
    target = WorkItemIdentity(owner="microsoft", repository="vscode-python-environments", number=938)
    (doc,) = service.get_checklist_items(OCTOBER, target=target, heading="pYtHon").items
    assert doc.start_line == 50
    assert doc.checklist.parent_line_number == 48
    assert doc.checklist.parent_description in doc.retrieval_text
    assert doc in service.get_checklist_items(OCTOBER, heading="languages", limit=25).items
    for change in ({"repository": "vscode"}, {"owner": "other"}):
        wrong = target.model_copy(update=change)
        assert service.get_checklist_items(OCTOBER, target=wrong).total_matches == 0


def test_pagination_and_stable_order(service, corpus):
    expected = [d for d in corpus if d.checklist and d.source.snapshot_id == 9]
    first = service.get_checklist_items(SEPTEMBER)
    assert first.total_matches == 56 and first.has_more
    assert first.items == expected[:10]
    pages = [service.get_checklist_items(SEPTEMBER, offset=n, limit=25) for n in (0, 25, 50, 56)]
    assert [page.has_more for page in pages] == [True, True, False, False]
    assert all(page.total_matches == 56 for page in pages)
    assert [doc for page in pages for doc in page.items] == expected
    filtered = service.get_checklist_items(SEPTEMBER, blocked=True, offset=1, limit=1)
    assert filtered.total_matches == 3 and filtered.has_more
    assert [d.start_line for d in filtered.items] == [107]


@pytest.mark.parametrize("invalid", [
    {"limit": 0}, {"limit": 26}, {"limit": True}, {"limit": 2.5},
    {"offset": -1}, {"offset": False}, {"offset": 0.5},
])
def test_invalid_pagination(service, invalid):
    with pytest.raises(ValueError):
        service.get_checklist_items(SEPTEMBER, **invalid)


def test_missing_month_and_available_empty_results(service):
    missing = date(2025, 12, 31)
    for method in (service.get_plan_context, service.get_checklist_items):
        with pytest.raises(LookupError, match="2025-12"):
            method(missing)
    empty = ChecklistResult(total_matches=0, items=[], has_more=False)
    assert service.get_checklist_items(SEPTEMBER, checked=True, deferred=True) == empty
    context_only = EvidenceService(service.get_plan_context(SEPTEMBER))
    assert context_only.get_checklist_items(SEPTEMBER) == empty


def test_latest_snapshot_precedes_period_filter_and_repository_is_scoped(service):
    intro = service.get_plan_context(SEPTEMBER)[0]

    def revision(**changes):
        return intro.model_copy(update={"source": intro.source.model_copy(update=changes)})

    older = revision(snapshot_id=99, observed_at=intro.source.observed_at - timedelta(days=1))
    corrected = revision(snapshot_id=12, reporting_period=OCTOBER)
    other = revision(snapshot_id=13, source_url="https://github.com/microsoft/vscode-other/issues/266653")
    second = revision(snapshot_id=14, reporting_period=OCTOBER,
                      source_url="https://github.com/microsoft/vscode/issues/123")
    subset = EvidenceService([other, second, corrected, older, intro])
    assert subset.get_plan_context(OCTOBER) == [corrected, second]
    with pytest.raises(LookupError):
        subset.get_plan_context(SEPTEMBER)


def test_split_checklist_counts_once(service):
    first = service.get_checklist_items(SEPTEMBER).items[0]
    continuation = first.model_copy(update={"part": 2, "retrieval_text": "continued"})
    result = EvidenceService([continuation, first]).get_checklist_items(SEPTEMBER)
    assert result.total_matches == 1 and result.items[0] is first
