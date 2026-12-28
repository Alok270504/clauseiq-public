"""Request and response models for the API.

Request bodies are modelled strictly so the API rejects a malformed call with a 422 and a
precise message rather than failing deeper in the pipeline. Response bodies are
deliberately **not** modelled field by field: they pass through the dicts
``clauseiq.service`` returns, because the artifact shape is already defined by
``clauseiq.schemas`` and restating it here would create a second definition to keep in
step with the first. The schemas module is the single source of truth, and that rule does
not stop at the HTTP boundary.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class OverrideRequest(BaseModel):
    """Correct one extracted field."""

    field_name: str = Field(description="Name of the field to correct.")
    new_value: str | None = Field(
        default=None, description="Corrected value, or null to clear the field."
    )
    actor: str = Field(
        min_length=1,
        description="Who is making the correction. Recorded in the audit log.",
    )
    reason: str = Field(
        min_length=1,
        description="Why. Mandatory: an unexplained override cannot be audited later, "
                    "and the reason is also the label that makes the correction useful "
                    "as training signal.",
    )


class ApproveRequest(BaseModel):
    actor: str = Field(min_length=1)
    reason: str | None = None


class EscalateRequest(BaseModel):
    actor: str = Field(min_length=1)
    reason: str = Field(
        min_length=1, description="Mandatory: an unexplained escalation cannot be actioned."
    )


class QuestionRequest(BaseModel):
    question: str = Field(min_length=3, description="The compliance question.")
    role: str = Field(
        default="analyst",
        description="Asking role. Logged as data capture for the voice-agent roadmap item.",
    )
    channel: Literal["console", "api", "voice"] = "api"


class ExtractCorpusRequest(BaseModel):
    actor: str = "api"
    enqueue: bool = Field(
        default=True,
        description="Whether to place the result in the review queue and audit log.",
    )


class ErrorResponse(BaseModel):
    detail: str
    hint: str | None = None


class HealthResponse(BaseModel):
    status: str
    checks: dict[str, Any]
