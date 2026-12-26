"""In-memory lexical ranking over an already scoped set of passages."""

import re

from rank_bm25 import BM25Plus

from app.models.evidence import Evidence, SearchHit


# Keep dotted settings, hyphenated names, C++ and C#. Issue references such
# as vscode#248725, #248725 and /issues/248725 share the numeric token.
_TOKEN = re.compile(r"\w+(?:[.-]\w+)*(?:\+\+|#(?!\w))?")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.casefold())


def rank(
    query: str, candidates: list[tuple[Evidence, list[str]]], top_k: int
) -> list[SearchHit]:
    terms = tokenize(query)
    if not terms or not any(tokens for _, tokens in candidates):
        return []

    # BM25Plus has positive IDF even for a singleton. Zero delta gives
    # exactly zero contribution from every absent term.
    index = BM25Plus([tokens for _, tokens in candidates], delta=0)
    scores = index.get_scores(terms)
    matches = [
        (doc, float(score))
        for (doc, _), score in zip(candidates, scores, strict=True)
        if score > 0
    ]
    matches.sort(key=lambda pair: (-pair[1], pair[0].evidence_id))
    return [
        SearchHit(evidence=doc, score=score, rank=position)
        for position, (doc, score) in enumerate(matches[:top_k], 1)
    ]
