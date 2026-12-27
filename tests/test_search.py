import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest

from app.config import Settings
from app.db import create_pool
from app.models.evidence import WorkItemIdentity
from app.retrieval.corpus import load_corpus
from app.retrieval.lexical import tokenize
from app.services.search import SearchService


TARGET = WorkItemIdentity(owner="microsoft", repository="vscode", number=248725)


@pytest.fixture(scope="module")
def corpus():
    async def read():
        async with create_pool(Settings()) as pool, pool.connection() as conn:
            return await load_corpus(conn)

    return asyncio.run(read())


@pytest.fixture(scope="module")
def service(corpus):
    return SearchService(corpus)


def test_technical_terms_and_issue_numbers():
    assert tokenize("python-envs.alwaysUseUv my_var C++ C# vscode#248725") == [
        "python-envs.alwaysuseuv", "my_var", "c++", "c#", "vscode", "248725",
    ]
    assert tokenize("#248725") == tokenize("248725")


@pytest.mark.parametrize(
    "query, month, kind, line, excerpt",
    [
        ("development week", 9, "plan_intro", 1, "only 1 dev week"),
        ("custom instructions", 11, "checklist_item", 71, "custom instructions"),
        ("extend iteration", 5, "plan_intro", 1, "extend the iteration by one week"),
        ("Website", 9, "plan_section", 99, "Website\n- None"),
    ],
)
def test_monthly_queries(service, corpus, query, month, kind, line, excerpt):
    hits = service.search(query, month=date(2025, month, 15))
    first = hits[0]
    assert first.rank == 1 and first.score > 0
    doc = first.evidence
    assert doc.source_type == kind
    assert doc.source.reporting_period == date(2025, month, 1)
    assert doc.start_line == line
    assert excerpt in doc.retrieval_text
    assert any(doc is original for original in corpus)
    assert all(set(tokenize(query)).intersection(tokenize(h.evidence.retrieval_text)) for h in hits)


def test_month_defaults_to_planning_before_scoring(service):
    month = date(2025, 11, 1)
    query = "custom instructions"
    hits = service.search(query, month=month)
    assert hits == service.search(
        query, month=month, source_types={"plan_intro", "plan_section", "checklist_item"}
    )
    assert all(hit.evidence.source.reporting_period == month for hit in hits)
    assert service.search("closing focus", month=date(2025, 12, 1)) == []


def test_only_latest_scoped_plans_affect_top_one_and_score(corpus):
    intro = next(d for d in corpus if d.source_type == "plan_intro" and d.source.snapshot_id == 9)
    month = intro.source.reporting_period

    def matching(**changes):
        return intro.model_copy(update={
            "source": intro.source.model_copy(update=changes), "retrieval_text": "week " * 20,
        })

    foreign = matching(snapshot_id=100, source_url="https://github.com/other/vscode/issues/1")
    older = matching(snapshot_id=101, observed_at=intro.source.observed_at - timedelta(days=1))
    other_month = matching(
        snapshot_id=102, reporting_period=date(2025, 10, 1),
        source_url="https://github.com/microsoft/vscode/issues/2",
    )
    expected = SearchService([intro]).search("week", month=month, top_k=1)
    service = SearchService([foreign, older, other_month, intro])
    (hit,) = service.search("week", month=month, top_k=1)
    assert hit.evidence is intro and hit.score == expected[0].score

    # A corrected period must retire the old snapshot before filtering by month.
    corrected = matching(snapshot_id=103, reporting_period=date(2025, 10, 1))
    assert SearchService([intro, corrected]).search("week", month=month) == []


def test_explicit_monthly_execution_scope_respects_target_and_cutoff(service):
    scope = dict(month=date(2025, 9, 1), target=TARGET, source_types={"checklist_item", "comment"})
    assert service.search("closing focus", cutoff=datetime(2025, 11, 8, tzinfo=UTC), **scope) == []
    hits = service.search("closing focus", cutoff=datetime(2025, 11, 12, tzinfo=UTC), **scope)
    assert hits[0].evidence.source.event_key == "commented:3517618748"
    assert service.search("#248725", **scope)[0].evidence.start_line == 108


def test_target_and_execution_cutoff(service):
    query = "closing focus"
    assert service.search(query, target=TARGET, cutoff=datetime(2025, 11, 8, tzinfo=UTC)) == []
    hits = service.search(query, target=TARGET, cutoff=datetime(2025, 11, 12, tzinfo=UTC))
    doc = hits[0].evidence
    assert doc.source.target == TARGET
    assert doc.source.event_key == "commented:3517618748"
    assert doc.source.source_url.endswith("/248725#issuecomment-3517618748")
    assert service.search(query, target=TARGET, cutoff=doc.source.created_at) == []


def test_checklist_target_and_retrospective_month(service):
    (hit,) = service.search(
        "#248725", month=date(2025, 9, 1), target=TARGET,
        source_types={"checklist_item"}, cutoff=datetime(2025, 9, 1, tzinfo=UTC),
    )
    assert hit.evidence.start_line == 108
    assert hit.evidence.source.retrospective
    assert TARGET in hit.evidence.checklist.linked_targets
    assert service.search("Website", target=TARGET, source_types={"plan_section"}) == []


def test_scope_excludes_other_repositories_and_later_revisions_before_scoring(corpus):
    comment = next(d for d in corpus if getattr(d.source, "event_key", "") == "commented:3517618748")
    other = TARGET.model_copy(update={"repository": "another-repo"})
    other_repo = comment.model_copy(update={"source": comment.source.model_copy(update={"target": other})})
    cutoff = datetime(2025, 11, 12, tzinfo=UTC)
    edited = comment.model_copy(update={"source": comment.source.model_copy(update={"updated_at": cutoff})})
    service = SearchService([other_repo, edited, comment])
    (hit,) = service.search("closing focus", target=TARGET, cutoff=cutoff)
    assert hit.evidence is comment
    assert hit.score == SearchService([comment]).search("closing focus")[0].score
    assert service.search("closing focus", target=other)[0].evidence is other_repo


def test_single_candidate_and_source_types(service, corpus):
    intro = next(d for d in corpus if d.source_type == "plan_intro" and d.source.snapshot_id == 9)
    (hit,) = service.search("WEEK", month=date(2025, 9, 1), source_types={"plan_intro"})
    assert hit.evidence is intro
    assert hit.score > 0
    assert [hit] == SearchService([intro]).search("week")
    assert service.search("week", source_types=set()) == []
    assert SearchService([intro]).search("unrelated") == []


def test_ties_are_ordered_by_evidence_id(corpus):
    docs = [d for d in corpus if d.retrieval_text == "Plan Items > Website\n- None"]
    assert len(docs) == 2
    hits = SearchService(docs).search("website")
    assert hits == SearchService(docs[::-1]).search("website")
    assert hits[0].score == hits[1].score > 0
    assert hits[0].evidence.evidence_id < hits[1].evidence.evidence_id


def test_top_k_and_repeatability(service):
    hits = service.search("checked", top_k=20)
    assert [hit.rank for hit in hits] == list(range(1, 21))
    assert all(a.score >= b.score for a, b in zip(hits, hits[1:]))
    assert service.search("checked") == hits[:5]
    assert service.search("checked", top_k=1) == hits[:1]


@pytest.mark.parametrize("top_k", [0, 21, -1, True, 2.5])
def test_invalid_top_k(service, top_k):
    with pytest.raises(ValueError, match="top_k"):
        service.search("example", top_k=top_k)


def test_empty_and_unmatched_queries(service):
    for query in ("", "  \t\n"):
        with pytest.raises(ValueError, match="blank"):
            service.search(query)
    with pytest.raises(ValueError, match="timezone-aware"):
        service.search("week", cutoff=datetime(2025, 9, 1))
    assert service.search("?!") == []
    assert service.search("zz_nonexistent_989891") == []
    assert SearchService([]).search("website") == []
