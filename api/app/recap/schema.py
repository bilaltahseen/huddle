"""The recap's structured output. Requested as JSON and validated, never parsed
from prose.

Owner and due date are nullable on purpose: an unassigned action item is a real
and common meeting outcome, and inventing an owner is worse than leaving it
blank.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class Citation(BaseModel):
    """Every claim points back at the segments that support it."""

    segment_ids: list[str] = Field(min_length=1)


class Decision(Citation):
    text: str


class ActionItem(Citation):
    text: str
    owner: str | None = None
    due: str | None = Field(
        default=None,
        description="Only when the transcript states it. Never inferred, never today's date.",
    )


class OpenQuestion(Citation):
    text: str


class Recap(BaseModel):
    summary: str
    decisions: list[Decision] = Field(default_factory=list)
    action_items: list[ActionItem] = Field(default_factory=list)
    open_questions: list[OpenQuestion] = Field(default_factory=list)
