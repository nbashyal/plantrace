import asyncio
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.db import create_pool
from app.models.evidence import MAX_PASSAGE_CHARS, Evidence, PlanSnapshot, WorkItemIdentity
from app.retrieval.corpus import load_corpus
from app.retrieval.segmentation import (
    execution_eligible,
    segment_comment,
    segment_plan,
    segment_work_item,
)


async def read_corpus():
    async with create_pool(Settings()) as pool, pool.connection() as conn:
        return await load_corpus(conn)


@pytest.fixture(scope="module")
def corpus():
    return asyncio.run(read_corpus())


def test_deterministic_corpus_and_hashes(corpus):
    repeated = asyncio.run(read_corpus())
    assert [d.model_dump_json() for d in corpus] == [d.model_dump_json() for d in repeated]
    assert len({d.evidence_id for d in corpus}) == len(corpus)
    for doc in corpus:
        assert 0 < len(doc.retrieval_text) <= MAX_PASSAGE_CHARS
        assert doc.content_hash == sha256(doc.retrieval_text.encode()).hexdigest()
        assert doc.source.source_url and doc.source.content_hash
        assert doc.source.updated_at is not None
        assert doc.source.created_at <= doc.source.updated_at <= doc.source.observed_at


def test_evidence_round_trip_and_invalid_citations(corpus):
    doc = next(d for d in corpus if d.checklist)
    assert Evidence.model_validate_json(doc.model_dump_json()) == doc
    for invalid in ({"end_line": None}, {"end_line": 0}, {"source_type": "comment"},
                    {"end_line": doc.start_line + 1}, {"checklist": None}):
        with pytest.raises(ValidationError):
            Evidence.model_validate(doc.model_dump() | invalid)


async def plan_coordinates():
    async with create_pool(Settings()) as pool, pool.connection() as conn:
        items = await conn.execute("SELECT snapshot_id, line_number FROM plan_items")
        # Independent audit of the baseline's commented-out checkbox examples.
        hidden = await conn.execute(r"""
            SELECT s.id, n
            FROM plan_snapshots s,
                 regexp_split_to_table(s.body, chr(10)) WITH ORDINALITY AS r(line, n)
            WHERE line ~ '<!--.*[-*] \[[ xX]\]'
        """)
        return set(await items.fetchall()), set(await hidden.fetchall())


def test_plan_observations_match_extraction_exactly(corpus):
    expected, hidden = asyncio.run(plan_coordinates())
    assert len(expected) == 799
    assert len(hidden) == 13
    items = [d for d in corpus if d.source_type == "checklist_item"]
    assert Counter((d.source.snapshot_id, d.start_line) for d in items) == Counter(expected)
    assert all(d.start_line == d.end_line for d in items)
    assert sum(len(d.checklist.linked_targets) for d in items) == 743
    assert sum(d.checklist.parent_line_number is not None for d in items) == 55
    for doc in corpus:
        if not isinstance(doc.source, PlanSnapshot):
            continue
        assert doc.source.retrospective and doc.source.parser_version
        assert "<!--" not in doc.retrieval_text
        for line in range(doc.start_line, doc.end_line + 1):
            position = doc.source.snapshot_id, line
            assert position not in hidden
            if not doc.checklist:
                assert position not in expected
                assert "Legend of annotations" not in doc.retrieval_text


def test_schedule_and_deferred_context(corpus):
    intros = [d for d in corpus if d.source_type == "plan_intro"]
    assert len(intros) == 11
    by_period = {d.source.reporting_period: d for d in intros}
    assert set(by_period) == {date(2025, m, 1) for m in range(1, 12)}
    may = by_period[date(2025, 5, 1)]
    assert (may.start_line, may.end_line) == (1, 4)
    assert "> [!CAUTION]\n> On May 21 we decided to extend" in may.retrieval_text
    assert "the iteration by one week." in may.retrieval_text
    september = by_period[date(2025, 9, 1)]
    assert "only 1 dev week" in september.retrieval_text
    assert "planning and engineering conversations" in september.retrieval_text
    (section,) = (
        d for d in corpus if d.source == september.source and d.heading_path == ("Endgame",)
    )
    assert section.source_type == "plan_section"
    assert "September 29, 2025" in section.retrieval_text
    assert "October 3, 2025" in section.retrieval_text

    target = WorkItemIdentity(owner="microsoft", repository="vscode", number=248725)
    (doc,) = (d for d in corpus if d.source == september.source and d.start_line == 108)
    assert doc.source.source_url == "https://github.com/microsoft/vscode/issues/266653"
    assert doc.heading_path == ("Plan Items", "Deferred")
    assert doc.checklist.linked_targets == (target,)
    assert not doc.checklist.checked and doc.checklist.deferred
    assert doc.checklist.annotations == ("blocked",)
    assert doc.checklist.description in doc.retrieval_text
    assert not execution_eligible(doc, datetime(2027, 1, 1, tzinfo=UTC))


def test_explicit_none_sections(corpus):
    sections = {
        (d.source.snapshot_id, d.start_line): d for d in corpus
        if d.source_type == "plan_section" and d.retrieval_text.endswith(("- None", "- None."))
    }
    assert set(sections) == {
        (1, 62), (1, 76), (1, 106), (4, 68), (7, 108), (8, 31), (8, 37),
        (8, 54), (8, 58), (8, 73), (8, 162), (9, 99), (10, 88), (10, 137),
    }
    for (snapshot, line), section in sections.items():
        assert section.end_line == line
        marker = "- None" if (snapshot, line) in {(9, 99), (10, 137)} else "- None."
        assert section.retrieval_text == " > ".join(section.heading_path) + "\n" + marker
    website = sections[9, 99]
    assert website.source.reporting_period == date(2025, 9, 1)
    assert website.heading_path == ("Plan Items", "Website")
    assert sections[1, 62].heading_path[-1] == "TypeScript"


@pytest.mark.parametrize("description", ["", "   "])
def test_blank_description_retains_extracted_observation(corpus, description):
    original = next(d for d in corpus if d.checklist and d.source.snapshot_id == 9 and d.start_line == 108)
    item = original.checklist.model_dump() | {
        "line_number": 2, "heading_path": original.heading_path, "description": description,
    }
    (doc,) = segment_plan(original.source, "### Deferred\n- [ ] :hand:", [item])
    assert doc.source_type == "checklist_item"
    assert doc.start_line == doc.end_line == 2
    assert doc.checklist.description == description
    assert doc.checklist.linked_targets == original.checklist.linked_targets
    assert doc.retrieval_text == "Plan Items > Deferred\n[unchecked, blocked, deferred]"


def test_repeated_checklist_text_and_parent_context(corpus):
    items = [d for d in corpus if d.checklist]
    (child,) = (d for d in items if d.source.snapshot_id == 10 and d.start_line == 50)
    (parent,) = (d for d in items if d.source.snapshot_id == 10 and d.start_line == 48)
    assert child.checklist.parent_line_number == 48
    assert child.checklist.parent_description == parent.checklist.description
    assert child.checklist.parent_description in child.retrieval_text
    seen = {}
    for doc in items:
        previous = seen.setdefault(doc.retrieval_text, doc)
        if previous.source.reporting_period != doc.source.reporting_period:
            assert previous.content_hash == doc.content_hash
            assert previous.evidence_id != doc.evidence_id
            return
    pytest.fail("Expected repeated checklist text across periods")


def test_work_item_revisions_and_title_only_pr(corpus):
    docs = [d for d in corpus if d.source_type == "work_item"]
    assert {d.source.snapshot_id for d in docs} == set(range(1, 9))
    assert all(d.retrieval_text.startswith(d.source.title) for d in docs)
    (title_only,) = (d for d in docs if d.source.target.number == 261)
    assert title_only.source.kind == "pull_request"
    assert title_only.retrieval_text == title_only.source.title
    assert title_only.start_line is title_only.end_line is None
    sections = [d for d in docs if d.source.target.number == 263]
    assert len(sections) > 3
    assert {d.heading_path for d in sections} == {("RFC",), ("Description",), ("Examples",)}
    (issue,) = (d for d in docs if d.source.target.number == 248725)
    assert issue.source.kind == "issue"
    assert "feature_request_template" not in issue.retrieval_text
    assert not execution_eligible(issue, datetime(2025, 11, 12, tzinfo=UTC))
    assert not execution_eligible(issue, issue.source.updated_at)
    assert execution_eligible(issue, issue.source.updated_at + timedelta(seconds=1))
    unknown = issue.source.model_copy(update={"updated_at": None})
    undated = issue.model_copy(update={"source": unknown})
    assert not execution_eligible(undated, issue.source.observed_at)


def test_coordinate_free_work_item_requires_exact_title_part(corpus):
    title = next(d for d in corpus if d.source_type == "work_item" and d.start_line is None)
    assert Evidence.model_validate_json(title.model_dump_json()) == title
    for text in ("Unrelated body text", title.source.title[:-1], title.source.title + "\nBody"):
        with pytest.raises(ValidationError, match="source title"):
            Evidence.model_validate(title.model_dump() | {"retrieval_text": text})

    token = "a" * MAX_PASSAGE_CHARS
    source = title.source.model_copy(update={"title": "Short prefix " + token + "x"})
    parts = list(segment_work_item(source, None))
    assert [d.retrieval_text for d in parts] == ["Short prefix", token, "x"]
    assert all(d.start_line is d.end_line is None for d in parts)
    for part in (2, 4):
        with pytest.raises(ValidationError, match="source title"):
            Evidence.model_validate(parts[0].model_dump() | {"part": part})


def test_comment_cutoffs_and_provenance(corpus):
    comments = [d for d in corpus if d.source_type == "comment"]
    assert len(comments) == 25
    events = {d.source.event_key: d for d in comments}
    assert len(events) == 25
    scope = events["commented:3517618748"]
    assert scope.source.target.number == 248725
    assert scope.source.source_url == (
        "https://github.com/microsoft/vscode/issues/248725#issuecomment-3517618748"
    )
    assert "#270210" in scope.retrieval_text
    assert not execution_eligible(scope, datetime(2025, 11, 8, tzinfo=UTC))
    assert not execution_eligible(scope, scope.source.created_at)
    assert execution_eligible(scope, datetime(2025, 11, 12, tzinfo=UTC))
    edited = events["commented:3077947572"]
    assert edited.source.updated_at == datetime(2025, 7, 16, 21, 32, 56, tzinfo=UTC)
    assert not execution_eligible(edited, datetime(2025, 7, 16, 12, tzinfo=UTC))
    assert not execution_eligible(edited, datetime.fromisoformat("2025-07-16T17:32:56-04:00"))
    assert execution_eligible(edited, edited.source.updated_at + timedelta(microseconds=1))
    with pytest.raises(ValueError, match="timezone-aware"):
        execution_eligible(scope, datetime(2025, 11, 12))


def test_markdown_visibility_hierarchy_and_original_lines(corpus):
    source = next(d.source for d in corpus if d.source_type == "plan_intro")
    body = "\r\n".join([
        "Intro <!-- secret -->still visible", "<!--", "# Hidden", "-->",
        "## Schedule", "~~~~md", "### Example", "~~~", "- [ ] hidden", "~~~~",
        "Date", "#### Note", "Details", "### Next", "More", "### Empty", "---",
        "```md", "- [ ] example", "```",
    ])
    docs = list(segment_plan(source, body, []))
    assert [(d.start_line, d.end_line, d.heading_path) for d in docs] == [
        (1, 1, ()), (11, 11, ("Schedule",)), (13, 13, ("Schedule", "Note")),
        (15, 15, ("Schedule", "Next")),
    ]
    assert docs[0].retrieval_text == "Intro still visible"
    assert docs[1].retrieval_text == "Schedule\nDate"


def test_chunk_coordinates_and_identity_across_revisions(corpus):
    source = next(d.source for d in corpus if d.source_type == "comment")
    token = "é" * MAX_PASSAGE_CHARS
    first, second, third = segment_comment(source, "intro\n\n" + token * 2)
    assert first.retrieval_text == "intro"
    assert second.start_line == second.end_line == third.start_line == third.end_line == 3
    assert second.retrieval_text == third.retrieval_text == token
    assert second.evidence_id != third.evidence_id
    revised = source.model_copy(update={"updated_at": source.updated_at + timedelta(seconds=1)})
    (new,) = segment_comment(revised, "intro")
    assert first.content_hash == new.content_hash
    assert first.evidence_id != new.evidence_id
    work = next(d.source for d in corpus if d.source_type == "work_item")
    body = "## Heading\n" + ("a" * 1100) + "\n\n" + ("b" * 1100)
    a, b = segment_work_item(work, body)
    assert (a.start_line, a.end_line, b.start_line, b.end_line) == (2, 2, 4, 4)
    assert a.heading_path == b.heading_path == ("Heading",)
