"""Pure segmentation of untrusted Markdown. No rendering or link resolution."""

import re
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime

from app.models.evidence import (
    MAX_PASSAGE_CHARS,
    ChecklistContext,
    CommentRevision,
    Evidence,
    PlanSnapshot,
    WorkItemSnapshot,
)


_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+)")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_PLAN_FILLER = {
    "---",
    "Below is a summary of the top level plan items.",
    "Legend of annotations:",
}


def _markdown(body: str, *, plan: bool) -> Iterator[tuple[int, str, int]]:
    """Yield original line, visible text and ATX heading level (0 for body).

    Hide HTML comments across lines. Fenced examples are omitted in plans,
    but retained as literal code or logs in execution evidence.
    """
    hidden = False
    fence = ""
    normalized = body.replace("\r\n", "\n").replace("\r", "\n")
    for number, line in enumerate(normalized.split("\n"), 1):
        if fence:
            if not plan:
                yield number, line.rstrip(), 0
            marker = line.strip()
            if marker.startswith(fence) and not marker.strip(fence[0]):
                fence = ""
            continue
        if not hidden and (match := _FENCE.match(line)):
            fence = match[1]
            if not plan:
                yield number, line.rstrip(), 0
            continue

        pieces = []
        while line:
            if hidden:
                _, end, line = line.partition("-->")
                hidden = not end
            else:
                visible, start, line = line.partition("<!--")
                pieces.append(visible)
                hidden = bool(start)
        text = "".join(pieces).rstrip()
        heading = _HEADING.match(text)
        yield number, text, len(heading[1]) if heading else 0


def _sections(
    lines: Iterable[tuple[int, str, int]], *, skip: set[int], plan: bool
) -> Iterator[tuple[tuple[str, ...], list[tuple[int, str]]]]:
    """Flush at headings and extracted lines so citations never span a checkbox."""
    headings = {}
    block = []
    legend = False
    for number, text, level in lines:
        explicit_none = plan and headings and text.strip() in {"- None", "- None."}
        if level or number in skip or explicit_none:
            if block:
                yield tuple(headings.values()), block
                block = []
            legend = False
            if level:
                headings = {k: v for k, v in headings.items() if k < level}
                label = text.lstrip()[level:].strip()
                headings[level] = re.sub(r"\s+#+$", "", label)
            elif explicit_none and number not in skip:
                yield tuple(headings.values()), [(number, text)]
            continue
        if plan and headings:
            stripped = text.strip()
            if stripped == "Legend of annotations:":
                legend = True
            if stripped in _PLAN_FILLER or (legend and stripped.startswith("|")):
                continue
            if stripped:
                legend = False
        block.append((number, text))
    if block:
        yield tuple(headings.values()), block


def _passages(
    lines: list[tuple[int, str]], prefix: str = ""
) -> Iterator[tuple[str, int, int]]:
    """Cap at 2,000 Unicode characters including any repeated context.

    Prefer paragraph, line, then word boundaries. Hard-split a single long
    token without truncation. Map offsets back to the original line numbers.
    """
    text = "\n".join(line for _, line in lines)
    # Oversized context remains available in structured metadata.
    if len(prefix) > MAX_PASSAGE_CHARS // 2:
        prefix = ""
    limit = MAX_PASSAGE_CHARS - len(prefix)
    offset = index = 0
    while offset < len(text):
        if text[offset].isspace():
            index += text[offset] == "\n"
            offset += 1
            continue
        stop = offset + limit
        if stop < len(text):
            for separator in ("\n\n", "\n", " "):
                boundary = text.rfind(separator, offset, stop + len(separator))
                if boundary > offset:
                    stop = boundary
                    break
        chunk = text[offset:stop].rstrip()
        last = index + chunk.count("\n")
        yield prefix + chunk, lines[index][0], lines[last][0]
        index = last
        offset += len(chunk)


def segment_plan(
    source: PlanSnapshot, body: str, items: list[dict]
) -> Iterator[Evidence]:
    """Use only extracted checklist positions and metadata, never parse checkboxes."""
    skip = {item["line_number"] for item in items}
    for path, lines in _sections(_markdown(body, plan=True), skip=skip, plan=True):
        prefix = " > ".join(path) + "\n" if path else ""
        for part, (text, start, end) in enumerate(_passages(lines, prefix), 1):
            yield Evidence(
                source_type="plan_section" if path else "plan_intro",
                source=source,
                retrieval_text=text,
                heading_path=path,
                start_line=start,
                end_line=end,
                part=part,
            )

    for item in sorted(items, key=lambda row: row["line_number"]):
        line = item["line_number"]
        context = ChecklistContext.model_validate(item)
        path = tuple(item["heading_path"])
        labels = ["checked" if context.checked else "unchecked", *context.annotations]
        if context.deferred:
            labels.append("deferred")
        prefix = "".join(f"{s}\n" for s in (" > ".join(path), context.parent_description) if s)
        status = f"[{', '.join(labels)}]"
        description = context.description.strip()
        if description:
            prefix += status + " "
        for part, (text, _, _) in enumerate(_passages([(line, description or status)], prefix), 1):
            yield Evidence(
                source_type="checklist_item",
                source=source,
                retrieval_text=text,
                heading_path=path,
                start_line=line,
                end_line=line,
                part=part,
                checklist=context,
            )


def segment_work_item(source: WorkItemSnapshot, body: str | None) -> Iterator[Evidence]:
    """Keep short bodies intact. Use heading boundaries for longer issues and PRs."""
    lines = list(_markdown(body or "", plan=False))
    title = source.title.strip()
    if not any(text for _, text, _ in lines) or len(title) > MAX_PASSAGE_CHARS // 2:
        for part, text in enumerate(source.title_parts(), 1):
            yield Evidence(source_type="work_item", source=source, retrieval_text=text, part=part)
        title = ""

    size = len(title) + sum(len(text) + 1 for _, text, _ in lines)
    if size <= MAX_PASSAGE_CHARS or not any(text and not level for _, text, level in lines):
        sections = [((), [(n, text) for n, text, _ in lines])]
    else:
        sections = _sections(lines, skip=set(), plan=False)
    for path, block in sections:
        prefix = "".join(f"{s}\n" for s in (title, " > ".join(path)) if s)
        for part, (text, start, end) in enumerate(_passages(block, prefix), 1):
            yield Evidence(
                source_type="work_item",
                source=source,
                retrieval_text=text,
                heading_path=path,
                start_line=start,
                end_line=end,
                part=part,
            )


def segment_comment(source: CommentRevision, body: str) -> Iterator[Evidence]:
    """Never combine comments, even when they refer to the same work item."""
    lines = [(n, text) for n, text, _ in _markdown(body, plan=False)]
    for part, (text, start, end) in enumerate(_passages(lines), 1):
        yield Evidence(
            source_type="comment",
            source=source,
            retrieval_text=text,
            start_line=start,
            end_line=end,
            part=part,
        )


def execution_eligible(evidence: Evidence, cutoff: datetime) -> bool:
    """Exclusive source-time cutoff, independent of when PlanTrace observed it.

    Plan snapshots are retrospective. Without a trusted revision timestamp
    we cannot establish that a mutable body was available before the cutoff.
    """
    if cutoff.utcoffset() is None:
        raise ValueError("cutoff must be timezone-aware")
    cutoff = cutoff.astimezone(UTC)
    source = evidence.source
    return (
        isinstance(source, (WorkItemSnapshot, CommentRevision))
        and source.updated_at is not None
        and source.created_at <= source.updated_at < cutoff
    )
