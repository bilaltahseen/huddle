"""Upload, read, rename, delete. Transcription itself happens in a job."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from fastapi import APIRouter, Request, UploadFile, status
from fastapi.responses import FileResponse

from api.app import db
from api.app.config import ACCEPTED_AUDIO_TYPES, VIDEO_EXTENSIONS, get_settings
from api.app.errors import NotFoundError, UnsupportedAudioError
from api.app.jobs import enqueue
from api.app.models import (
    Job,
    JobAccepted,
    JobKind,
    Meeting,
    MeetingDetail,
    MeetingJobs,
    MeetingSource,
    RecapResponse,
    Segment,
    Speaker,
    SpeakerRename,
)
from api.app.recap.schema import Recap

router = APIRouter(tags=["meetings"])

CHUNK_BYTES = 1024 * 1024


def _resolve_mime(filename: str) -> str:
    """Validate at the edge, with advice rather than a MIME dump.

    We trust the extension over the browser's content-type header, which is
    inconsistent for .m4a and .opus in particular.
    """
    suffix = Path(filename).suffix.lower()
    if suffix in ACCEPTED_AUDIO_TYPES:
        return ACCEPTED_AUDIO_TYPES[suffix]
    if suffix in VIDEO_EXTENSIONS:
        raise UnsupportedAudioError(
            "This looks like a video file, and transcription accepts audio only. "
            "Export the audio track (most meeting recorders offer an audio-only "
            "download) and upload that instead."
        )
    accepted = ", ".join(sorted(ACCEPTED_AUDIO_TYPES))
    raise UnsupportedAudioError(
        f"'{suffix or filename}' is not an audio format we can transcribe. Accepted: {accepted}."
    )


async def _save_audio(upload: UploadFile, destination: Path) -> None:
    """Stream to disk. File writes are blocking, so they go off the event loop."""
    destination.parent.mkdir(parents=True, exist_ok=True)

    def _write(handle: object, data: bytes) -> None:
        handle.write(data)  # type: ignore[attr-defined]

    with destination.open("wb") as handle:
        while chunk := await upload.read(CHUNK_BYTES):
            await asyncio.to_thread(_write, handle, chunk)


@router.post("/meetings", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def create_meeting(
    request: Request, file: UploadFile, title: str | None = None
) -> JobAccepted:
    """Accept audio and queue transcription.

    Returns 202 with a job id, not a transcript: transcribing even a short
    recording takes far longer than a request should stay open.
    """
    filename = file.filename or "recording"
    mime = _resolve_mime(filename)

    settings = get_settings()
    meeting_id = uuid.uuid4().hex
    destination = settings.audio_dir / f"{meeting_id}{Path(filename).suffix.lower()}"
    await _save_audio(file, destination)

    # Meeting and job are created together: a meeting with no job would sit at
    # 'pending' forever with nothing to move it along and no error to explain why.
    job_id = uuid.uuid4().hex
    async with db.connect() as conn, db.transaction(conn):
        await db.create_meeting(
            conn,
            meeting_id=meeting_id,
            title=title or Path(filename).stem,
            source=MeetingSource.UPLOAD.value,
            audio_path=str(destination),
            audio_mime=mime,
        )
        await db.create_job(
            conn, job_id=job_id, meeting_id=meeting_id, kind=JobKind.TRANSCRIBE.value
        )

    request.app.state.jobs.notify()
    return JobAccepted(meeting_id=meeting_id, job_id=job_id)


@router.get("/meetings", response_model=list[Meeting])
async def list_meetings() -> list[Meeting]:
    async with db.connect() as conn:
        rows = await db.list_meetings(conn)
    return [Meeting.model_validate(dict(row)) for row in rows]


@router.get("/meetings/{meeting_id}", response_model=MeetingDetail)
async def get_meeting(meeting_id: str) -> MeetingDetail:
    async with db.connect() as conn:
        row = await db.get_meeting(conn, meeting_id)
        if row is None:
            raise NotFoundError(f"No meeting with id {meeting_id}.")
        segments = await db.get_segments(conn, meeting_id)
        speakers = await db.get_speakers(conn, meeting_id)

    return MeetingDetail(
        **{k: row[k] for k in ("id", "title", "created_at", "duration_ms", "source", "status")},
        clean_text=row["clean_text"],
        segments=[Segment.model_validate(dict(s)) for s in segments],
        speakers=[Speaker.model_validate(dict(s)) for s in speakers],
    )


@router.patch("/meetings/{meeting_id}/speakers/{label}", response_model=Speaker)
async def rename_speaker(meeting_id: str, label: str, body: SpeakerRename) -> Speaker:
    """Rename a speaker once; it applies across the whole transcript.

    The rename lives on the `speaker` row rather than being written into every
    segment, so renaming again stays a single update and the generated label is
    never lost.
    """
    async with db.connect() as conn:
        updated = await db.rename_speaker(conn, meeting_id, label, body.display_name)
    if not updated:
        raise NotFoundError(f"No speaker '{label}' on meeting {meeting_id}.")
    return Speaker(label=label, display_name=body.display_name)


@router.delete("/meetings/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_meeting(meeting_id: str) -> None:
    """Delete the meeting and its audio.

    Segments, speakers, jobs and the recap go with it by cascade; the audio file
    has to be unlinked explicitly, and it is the part that matters most.
    """
    async with db.connect() as conn:
        row = await db.get_meeting(conn, meeting_id)
        if row is None:
            raise NotFoundError(f"No meeting with id {meeting_id}.")
        audio_path = row["audio_path"]
        await db.delete_meeting(conn, meeting_id)

    if audio_path:
        await asyncio.to_thread(Path(audio_path).unlink, True)


@router.get("/meetings/{meeting_id}/audio")
async def get_audio(meeting_id: str) -> FileResponse:
    """Serve the recording so the player can seek against the transcript.

    FileResponse sets Accept-Ranges, which is what makes clicking a timestamp
    seek instantly instead of refetching the whole file.
    """
    async with db.connect() as conn:
        row = await db.get_meeting(conn, meeting_id)
    if row is None:
        raise NotFoundError(f"No meeting with id {meeting_id}.")

    audio_path = row["audio_path"]
    # Path.exists() hits the filesystem, so it goes off the event loop like every
    # other blocking call in this app.
    if not audio_path or not await asyncio.to_thread(Path(audio_path).exists):
        raise NotFoundError("The recording for this meeting is no longer on disk.")

    return FileResponse(
        audio_path,
        media_type=row["audio_mime"] or "application/octet-stream",
        filename=f"{row['title']}{Path(audio_path).suffix}",
    )


@router.get("/meetings/{meeting_id}/recap", response_model=RecapResponse)
async def get_recap(meeting_id: str) -> RecapResponse:
    """The stored recap. 404 until the recap job has finished writing one."""
    async with db.connect() as conn:
        meeting = await db.get_meeting(conn, meeting_id)
        if meeting is None:
            raise NotFoundError(f"No meeting with id {meeting_id}.")
        row = await db.get_recap(conn, meeting_id)

    if row is None:
        raise NotFoundError(
            "No recap for this meeting yet. It is written automatically once the "
            "transcript is ready."
        )

    return RecapResponse(
        meeting_id=meeting_id,
        model=row["model"],
        prompt_version=row["prompt_version"],
        created_at=row["created_at"],
        recap=Recap.model_validate_json(row["json"]),
    )


@router.post(
    "/meetings/{meeting_id}/recap",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def regenerate_recap(request: Request, meeting_id: str) -> JobAccepted:
    """Queue a fresh recap, superseding any existing one.

    Useful after renaming speakers — the recap reads better when it can say
    "Priya owns the migration" instead of "Speaker 2".
    """
    async with db.connect() as conn:
        meeting = await db.get_meeting(conn, meeting_id)
        if meeting is None:
            raise NotFoundError(f"No meeting with id {meeting_id}.")
        segments = await db.get_segments(conn, meeting_id)

    if not segments:
        raise NotFoundError("This meeting has no transcript to summarise yet.")

    job_id = await enqueue(meeting_id, JobKind.RECAP)
    request.app.state.jobs.notify()
    return JobAccepted(meeting_id=meeting_id, job_id=job_id)


@router.get("/meetings/{meeting_id}/jobs", response_model=MeetingJobs)
async def get_meeting_jobs(meeting_id: str) -> MeetingJobs:
    """The newest transcribe and recap job, so a reloaded page can resume
    showing progress instead of falling back to a spinner."""
    async with db.connect() as conn:
        meeting = await db.get_meeting(conn, meeting_id)
        if meeting is None:
            raise NotFoundError(f"No meeting with id {meeting_id}.")
        transcribe = await db.latest_job(conn, meeting_id, JobKind.TRANSCRIBE.value)
        recap = await db.latest_job(conn, meeting_id, JobKind.RECAP.value)

    return MeetingJobs(
        transcribe=Job.model_validate(dict(transcribe)) if transcribe else None,
        recap=Job.model_validate(dict(recap)) if recap else None,
    )
