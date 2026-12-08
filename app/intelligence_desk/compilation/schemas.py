"""Request and structured output models for weekly compilation."""

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CompilationRunRequest(BaseModel):
    """Select the combined agent run and optional matching signal run."""

    intelligence_run_id: int = Field(ge=1)
    signal_run_id: int | None = Field(default=None, ge=1)


class CompilationStory(BaseModel):
    model_config = ConfigDict(extra="ignore")

    headline: str = Field(description="A clear, factual story headline.")
    summary: str = Field(description="A short feed-ready summary.")
    body: str = Field(description="A readable explanation grounded in the supplied inputs.")
    category: str = Field(description="A brief category such as product or engineering.")
    historical_context: str | None = Field(
        default=None, description="Relevant historical context, or null when not useful."
    )
    global_context: str | None = Field(
        default=None, description="Relevant wider-industry context, or null when not useful."
    )
    evidence_refs: list[str] = Field(
        description="Application-assigned evidence IDs supporting this story."
    )


class CompilationOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    weekly_overview: str
    stories: list[CompilationStory]
    coverage_gaps: list[str]


class CompilationRunStatusResponse(BaseModel):
    """Status and output for one compilation attempt."""

    run_id: int
    target_id: int
    week_start: date
    week_end: date
    status: str = Field(description="queued, running, succeeded, or failed")
    input_run_ids: dict[str, int | None] | None = None
    draft: CompilationOutput | None = None
    source_coverage: dict[str, str] | None = None
    evidence_index: list[dict[str, Any]] | None = None
    raw_response: str | None = None
    model: str | None = None
    repair_applied: bool | None = None
    validation_warnings: list[dict[str, Any]] = Field(default_factory=list)
    briefing_saved: bool | None = None
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
