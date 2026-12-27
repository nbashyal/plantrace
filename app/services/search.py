from datetime import date, datetime

from app.models.evidence import Evidence, PlanSnapshot, SearchHit, SourceType, WorkItemIdentity
from app.retrieval.lexical import rank, tokenize
from app.retrieval.segmentation import execution_eligible
from app.services.evidence import latest_plan_snapshots


class SearchService:
    def __init__(self, documents: list[Evidence]):
        latest = latest_plan_snapshots(documents)
        self._documents = [
            (doc, tokenize(doc.retrieval_text)) for doc in documents
            if not isinstance(doc.source, PlanSnapshot) or doc.source in latest
        ]

    def search(
        self,
        query: str,
        month: date | None = None,
        cutoff: datetime | None = None,
        source_types: set[SourceType] | None = None,
        target: WorkItemIdentity | None = None,
        top_k: int = 5,
    ) -> list[SearchHit]:
        """Monthly searches default to retrospective plans for that month.

        Explicit source types can include execution evidence, which is filtered
        by cutoff independently of the reporting month.

        A target restricts checklist links and execution subjects to that exact
        identity. Unlinked plan prose has no target and is then out of scope.
        """
        if not query.strip():
            raise ValueError("query must not be blank")
        if type(top_k) is not int or not 1 <= top_k <= 20:
            raise ValueError("top_k must be an integer between 1 and 20")
        if cutoff is not None and cutoff.utcoffset() is None:
            raise ValueError("cutoff must be timezone-aware")
        if month is not None:
            month = month.replace(day=1)
            if source_types is None:
                source_types = {"plan_intro", "plan_section", "checklist_item"}

        candidates = []
        for doc, tokens in self._documents:
            if source_types is not None and doc.source_type not in source_types:
                continue
            if isinstance(doc.source, PlanSnapshot):
                if month is not None and doc.source.reporting_period != month:
                    continue
                if target is not None and (
                    doc.checklist is None or target not in doc.checklist.linked_targets
                ):
                    continue
            else:
                if target is not None and doc.source.target != target:
                    continue
                if cutoff is not None and not execution_eligible(doc, cutoff):
                    continue
            candidates.append((doc, tokens))
        return rank(query, candidates, top_k)
