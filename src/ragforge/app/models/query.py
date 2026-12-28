from typing import Literal

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=10)


class QuerySource(BaseModel):
    citation: str
    page: str
    section: str
    text: str


class QueryResponse(BaseModel):
    query: str
    answer: str
    sources: list[QuerySource]
    abstained: bool = Field(
        default=False,
        description="True when the answer is a refusal rather than a claim.",
    )
    cached: bool = Field(
        default=False,
        description="True when this answer was served from the answer cache.",
    )
    abstention_reason: Literal["no_results", "model_abstained", "failed_verification", "unsafe_output"] | None = Field(
        default=None,
        description=(
            "Why the system abstained: retrieval found nothing (or every retrieved chunk was "
            "quarantined), the model said the sources do not contain the answer, the grounding "
            "check rejected the answer, or the output check blocked it."
        ),
    )
    quarantined_sources: int = Field(
        default=0,
        description="Retrieved chunks left out of the prompt because they contain instruction-like text.",
    )
    links_removed: int = Field(
        default=0,
        description="Links or images removed from the answer because the sources do not contain them.",
    )
