"""Manager-facing findings with citations attached to individual claims."""

import re
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator


def _plain_text(value: str) -> str:
    if re.search(r"\bE\s*\d+\b|\[\s*\d+(?:\s*[,–-]\s*\d+)*\s*\]", value, re.IGNORECASE):
        raise ValueError("Put evidence aliases in citations only")
    return value


BriefText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1), AfterValidator(_plain_text)
]
Alias = Annotated[str, Field(pattern=r"^E[1-9][0-9]*$")]


class CitedClaim(BaseModel, frozen=True, extra="forbid"):
    text: BriefText
    citations: tuple[Alias, ...] = Field(min_length=1)


class ManagerBrief(BaseModel, frozen=True, extra="forbid"):
    resolution: Literal["complete", "partial", "insufficient_evidence"]
    summary: CitedClaim | None
    observations: tuple[CitedClaim, ...]
    hypothesis: CitedClaim | None = None
    recommended_actions: tuple[CitedClaim, ...]
    limitations: tuple[BriefText, ...]

    @model_validator(mode="after")
    def validate_resolution(self) -> Self:
        if self.resolution != "complete" and not self.limitations:
            raise ValueError("Explain what remains unresolved")
        if self.resolution == "insufficient_evidence":
            if self.summary or self.observations or self.hypothesis or self.recommended_actions:
                raise ValueError("Abstention must contain no claims")
        elif not self.summary or not self.observations:
            raise ValueError("A supported brief requires a summary and observations")
        return self

    @property
    def citations(self) -> tuple[str, ...]:
        """Unique aliases in reading order, derived solely from the cited claims."""
        claims = (self.summary, *self.observations, self.hypothesis, *self.recommended_actions)
        return tuple(dict.fromkeys(alias for claim in claims if claim for alias in claim.citations))
