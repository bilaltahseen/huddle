"""Background job runner.

Transcribing ten minutes of audio takes far longer than an HTTP request should,
so uploads return a job and this runner does the work.

Deliberately not FastAPI `BackgroundTasks`: that gives no status, no record after
a restart, and nothing for the client to poll. Job state lives in SQLite so a
restart cannot silently lose work, and every terminal failure carries a reason.

Redis, Celery and arq stay out of scope until one asyncio worker demonstrably is
not enough.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

from api.app import db
from api.app.config import get_settings
from api.app.errors import HuddleError
from api.app.models import JobKind, JobStatus, MeetingStatus
from api.app.recap.generate import generate_recap
from api.app.transcribe import transcribe_file

logger = logging.getLogger(__name__)

# A handler reports progress through this, so the client sees real state rather
# than a spinner that lies about what is happening.
ProgressFn = Callable[[str, int], Awaitable[None]]
Handler = Callable[[str, ProgressFn], Awaitable[None]]

INTERRUPTED = "Interrupted by a server restart before it finished. Upload again to retry."


async def enqueue(meeting_id: str, kind: JobKind) -> str:
    """Create a queued job and return its id."""
    job_id = uuid.uuid4().hex
    async with db.connect() as conn:
        await db.create_job(conn, job_id=job_id, meeting_id=meeting_id, kind=kind.value)
    return job_id


async def run_transcription(meeting_id: str, progress: ProgressFn) -> None:
    """Upload the audio, transcribe it, and store the transcript."""
    async with db.connect() as conn:
        meeting = await db.get_meeting(conn, meeting_id)
    if meeting is None:
        raise HuddleError(f"Meeting {meeting_id} no longer exists.")

    audio_path = meeting["audio_path"]
    if not audio_path:
        raise HuddleError("This meeting has no audio to transcribe.")

    async with db.connect() as conn:
        await db.set_meeting_status(conn, meeting_id, MeetingStatus.TRANSCRIBING.value)

    await progress("Uploading audio to the transcription service", 10)
    # Both passes in one call so the audio is uploaded once. The clean pass is
    # best-effort inside transcribe_file: losing it costs the readable tab, not
    # the transcript.
    result = await transcribe_file(Path(audio_path), meeting["audio_mime"], with_clean=True)

    await progress("Saving transcript", 90)
    transcript = result.transcript
    # One transaction: a transcript is never half-written, and a retry replaces
    # it rather than doubling it.
    async with db.connect() as conn, db.transaction(conn):
        await db.replace_segments(
            conn,
            meeting_id,
            [
                (
                    uuid.uuid4().hex,
                    0,  # chunk_index: always 0 until long-meeting splitting exists
                    segment.idx,
                    segment.speaker_label,
                    segment.start_ms,
                    segment.end_ms,
                    segment.text,
                    segment.char_start,
                    segment.char_end,
                )
                for segment in transcript.segments
            ],
        )
        await db.replace_speakers(conn, meeting_id, transcript.speakers)
        await db.set_raw_response(conn, meeting_id, json.dumps(result.raw))
        await db.set_clean_text(conn, meeting_id, result.clean_text)
        await db.set_meeting_status(
            conn, meeting_id, MeetingStatus.READY.value, duration_ms=transcript.duration_ms
        )

    # A transcript on its own is not the product. Queue the recap immediately;
    # the runner's next tick picks it up, so this needs no handle on the runner.
    await enqueue(meeting_id, JobKind.RECAP)


async def run_recap(meeting_id: str, progress: ProgressFn) -> None:
    """Summarise a finished transcript into decisions and action items."""
    async with db.connect() as conn:
        meeting = await db.get_meeting(conn, meeting_id)
        if meeting is None:
            raise HuddleError(f"Meeting {meeting_id} no longer exists.")
        segment_rows = await db.get_segments(conn, meeting_id)
        speaker_rows = await db.get_speakers(conn, meeting_id)

    if not segment_rows:
        raise HuddleError("There is no transcript to summarise yet.")

    segments = [dict(row) for row in segment_rows]
    speakers = {row["label"]: row["display_name"] for row in speaker_rows if row["display_name"]}

    await progress("Reading the transcript", 20)
    recap, model, prompt_version = await generate_recap(segments, speakers)

    await progress("Saving recap", 90)
    async with db.connect() as conn:
        await db.save_recap(
            conn,
            meeting_id,
            model=model,
            payload=recap.model_dump_json(),
            prompt_version=prompt_version,
        )


HANDLERS: dict[str, Handler] = {
    JobKind.TRANSCRIBE.value: run_transcription,
    JobKind.RECAP.value: run_recap,
}


class JobRunner:
    """Polls for queued jobs and runs them, bounded by a semaphore.

    The semaphore matters: unbounded parallel transcription burns quota and money
    faster than anything else in this app.
    """

    def __init__(self, poll_interval: float = 2.0) -> None:
        settings = get_settings()
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_jobs)
        self._max_concurrent = settings.max_concurrent_jobs
        self._poll_interval = poll_interval
        self._wake = asyncio.Event()
        self._loop_task: asyncio.Task[None] | None = None
        self._running: set[asyncio.Task[None]] = set()

    def notify(self) -> None:
        """Wake the loop immediately instead of waiting out the poll interval."""
        self._wake.set()

    async def start(self) -> None:
        async with db.connect() as conn:
            recovered = await db.fail_interrupted_jobs(conn, INTERRUPTED)
        if recovered:
            logger.warning("Failed %d job(s) left running by a previous process", recovered)
        self._loop_task = asyncio.create_task(self._loop(), name="job-runner")

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
            await asyncio.gather(self._loop_task, return_exceptions=True)
            self._loop_task = None
        for task in list(self._running):
            task.cancel()
        if self._running:
            await asyncio.gather(*self._running, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                await self._drain()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A failure to claim work must not kill the runner; the next tick
                # tries again.
                logger.exception("Job runner tick failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._poll_interval)
            except TimeoutError:
                pass
            finally:
                self._wake.clear()

    async def _drain(self) -> None:
        free = self._max_concurrent - len(self._running)
        if free <= 0:
            return
        async with db.connect() as conn, db.transaction(conn):
            claimed = await db.claim_queued_jobs(conn, free)
        for row in claimed:
            task = asyncio.create_task(
                self._run(row["id"], row["meeting_id"], row["kind"]), name=f"job-{row['id']}"
            )
            self._running.add(task)
            task.add_done_callback(self._running.discard)

    async def _run(self, job_id: str, meeting_id: str, kind: str) -> None:
        async def progress(stage: str, percent: int) -> None:
            async with db.connect() as conn:
                await db.update_job(conn, job_id, stage=stage, progress=percent)

        async with self._semaphore:
            handler = HANDLERS.get(kind)
            if handler is None:
                await self._fail(job_id, meeting_id, f"No handler for job kind '{kind}'.", kind)
                return
            try:
                await progress("Starting", 1)
                await handler(meeting_id, progress)
            except asyncio.CancelledError:
                await self._fail(job_id, meeting_id, INTERRUPTED, kind)
                raise
            except HuddleError as exc:
                logger.warning("Job %s failed: %s", job_id, exc.message)
                await self._fail(job_id, meeting_id, exc.message, kind)
            except Exception as exc:
                # Never surface a raw traceback, never leave the reason blank.
                logger.exception("Job %s failed unexpectedly", job_id)
                await self._fail(job_id, meeting_id, f"Unexpected error: {exc}", kind)
            else:
                async with db.connect() as conn:
                    await db.update_job(
                        conn, job_id, status=JobStatus.DONE.value, stage="Done", progress=100
                    )

    async def _fail(self, job_id: str, meeting_id: str, reason: str, kind: str) -> None:
        """Record the failure with its reason.

        Only a failed transcription makes the meeting itself failed. A recap that
        could not be written leaves a perfectly good transcript behind, and
        marking the meeting failed would hide it from the user entirely.
        """
        async with db.connect() as conn:
            await db.update_job(conn, job_id, status=JobStatus.FAILED.value, error=reason)
            if kind == JobKind.TRANSCRIBE.value:
                await db.set_meeting_status(conn, meeting_id, MeetingStatus.FAILED.value)
