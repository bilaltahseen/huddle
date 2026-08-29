"""The job runner: progress, failure reasons, and surviving a restart.

These exercise the runner directly rather than through HTTP — the crash-recovery
behaviour has no request to hang off.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest

from api.app import db
from api.app.errors import ProviderError
from api.app.jobs import HANDLERS, INTERRUPTED, JobRunner, enqueue
from api.app.models import JobKind, JobStatus, MeetingStatus


async def _meeting() -> str:
    meeting_id = uuid.uuid4().hex
    async with db.connect() as conn:
        await db.create_meeting(
            conn,
            meeting_id=meeting_id,
            title="Standup",
            source="upload",
            audio_path="/tmp/does-not-matter.wav",
            audio_mime="audio/wav",
        )
    return meeting_id


async def _wait_for(job_id: str, status: JobStatus, seconds: float = 5.0) -> dict[str, object]:
    deadline = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < deadline:
        async with db.connect() as conn:
            row = await db.get_job(conn, job_id)
        if row is not None and row["status"] == status.value:
            return dict(row)
        await asyncio.sleep(0.05)
    raise AssertionError(f"job {job_id} never reached {status}")


@pytest.fixture
async def runner() -> AsyncIterator[JobRunner]:
    await db.init_db()
    instance = JobRunner(poll_interval=0.05)
    await instance.start()
    try:
        yield instance
    finally:
        await instance.stop()


async def test_a_successful_job_reports_progress_then_completes(
    runner: JobRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, int]] = []

    async def handler(meeting_id: str, progress) -> None:  # type: ignore[no-untyped-def]
        await progress("Working", 50)
        seen.append(("Working", 50))

    monkeypatch.setitem(HANDLERS, JobKind.TRANSCRIBE.value, handler)
    job_id = await enqueue(await _meeting(), JobKind.TRANSCRIBE)
    runner.notify()

    row = await _wait_for(job_id, JobStatus.DONE)
    assert seen == [("Working", 50)]
    assert row["progress"] == 100
    assert row["error"] is None


async def test_a_failed_job_carries_the_reason_a_user_can_act_on(
    runner: JobRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def handler(meeting_id: str, progress) -> None:  # type: ignore[no-untyped-def]
        raise ProviderError("Transcription is rate limited right now. Try again in a few minutes.")

    monkeypatch.setitem(HANDLERS, JobKind.TRANSCRIBE.value, handler)
    meeting_id = await _meeting()
    job_id = await enqueue(meeting_id, JobKind.TRANSCRIBE)
    runner.notify()

    row = await _wait_for(job_id, JobStatus.FAILED)
    # "Failed" with no reason is not an acceptable terminal state.
    assert row["error"] == "Transcription is rate limited right now. Try again in a few minutes."

    async with db.connect() as conn:
        meeting = await db.get_meeting(conn, meeting_id)
    assert meeting is not None
    assert meeting["status"] == MeetingStatus.FAILED.value


async def test_an_unexpected_error_still_produces_a_reason(
    runner: JobRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def handler(meeting_id: str, progress) -> None:  # type: ignore[no-untyped-def]
        raise RuntimeError("something nobody anticipated")

    monkeypatch.setitem(HANDLERS, JobKind.TRANSCRIBE.value, handler)
    job_id = await enqueue(await _meeting(), JobKind.TRANSCRIBE)
    runner.notify()

    row = await _wait_for(job_id, JobStatus.FAILED)
    assert row["error"] and "something nobody anticipated" in str(row["error"])


async def test_concurrency_is_bounded_by_the_semaphore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unbounded parallel transcription burns quota faster than anything else."""
    await db.init_db()
    live = 0
    peak = 0
    release = asyncio.Event()

    async def handler(meeting_id: str, progress) -> None:  # type: ignore[no-untyped-def]
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        await release.wait()
        live -= 1

    monkeypatch.setitem(HANDLERS, JobKind.TRANSCRIBE.value, handler)
    instance = JobRunner(poll_interval=0.05)
    await instance.start()
    try:
        job_ids = [await enqueue(await _meeting(), JobKind.TRANSCRIBE) for _ in range(5)]
        instance.notify()
        await asyncio.sleep(0.5)
        assert peak <= 2  # MAX_CONCURRENT_JOBS default
        release.set()
        for job_id in job_ids:
            await _wait_for(job_id, JobStatus.DONE)
    finally:
        release.set()
        await instance.stop()


async def test_a_restart_leaves_no_job_stuck_in_running() -> None:
    await db.init_db()
    meeting_id = await _meeting()
    job_id = await enqueue(meeting_id, JobKind.TRANSCRIBE)
    async with db.connect() as conn:
        await db.update_job(conn, job_id, status=JobStatus.RUNNING.value)

    # Starting a new runner is what a process restart looks like.
    instance = JobRunner(poll_interval=0.05)
    await instance.start()
    await instance.stop()

    async with db.connect() as conn:
        row = await db.get_job(conn, job_id)
    assert row is not None
    assert row["status"] == JobStatus.FAILED.value
    assert row["error"] == INTERRUPTED
