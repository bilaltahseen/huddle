"""Pydantic models — the client/server contract.

These are the single definition of the API surface. The TypeScript types in
`web/src/api/` are generated from the OpenAPI schema FastAPI derives from these,
so any change here means regenerating them (`cd web && npm run gen:api`) in the
same commit.

Nothing provider-shaped appears here: offsets are integer milliseconds and
speaker labels are ours, not `spk:0`.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from api.app.recap.schema import Recap


class MeetingSource(StrEnum):
    UPLOAD = "upload"
    LIVE = "live"
    PASTE = "paste"


class MeetingStatus(StrEnum):
    PENDING = "pending"
    TRANSCRIBING = "transcribing"
    READY = "ready"
    FAILED = "failed"


class JobKind(StrEnum):
    TRANSCRIBE = "transcribe"
    RECAP = "recap"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class Segment(BaseModel):
    """One speaker turn. The unit recap citations resolve against."""

    id: str
    chunk_index: int = 0
    idx: int
    speaker_label: str
    start_ms: int
    end_ms: int
    text: str
    char_start: int
    char_end: int


class Speaker(BaseModel):
    label: str
    display_name: str | None = None


class Meeting(BaseModel):
    id: str
    title: str
    created_at: str
    duration_ms: int | None = None
    source: MeetingSource
    status: MeetingStatus


class MeetingDetail(Meeting):
    """A meeting with its transcript.

    `clean_text` is the whole-meeting smart-pass blob when we have one. It has no
    segment structure and cannot be split into one — the UI shows it as a
    separate read-only tab, never as a per-segment toggle.
    """

    segments: list[Segment] = Field(default_factory=list)
    speakers: list[Speaker] = Field(default_factory=list)
    clean_text: str | None = None


class Job(BaseModel):
    """Progress on a long operation. Never a spinner that lies."""

    id: str
    meeting_id: str
    kind: JobKind
    status: JobStatus
    stage: str | None = None
    progress: int = 0
    error: str | None = None
    created_at: str
    updated_at: str


class JobAccepted(BaseModel):
    """202 response to an upload: the work is queued, not done."""

    meeting_id: str
    job_id: str


class MeetingJobs(BaseModel):
    """The latest job of each kind for a meeting.

    A client that reloads the page no longer holds the job id the upload
    returned, but still needs to show real progress. This is how it finds its
    way back to it.
    """

    transcribe: Job | None = None
    recap: Job | None = None


class RecapResponse(BaseModel):
    """A stored recap plus the provenance needed to trust it.

    `recap` is the validated structured output; the model and prompt version say
    what produced it, so a recap written under an older prompt stays traceable.
    """

    meeting_id: str
    model: str
    prompt_version: str
    created_at: str
    recap: Recap


class SpeakerRename(BaseModel):
    display_name: str | None = Field(
        default=None,
        max_length=80,
        description="Null clears the rename and restores the generated label.",
    )
