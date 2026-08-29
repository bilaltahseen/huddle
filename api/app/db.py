"""SQLite access through aiosqlite, plain SQL, no ORM.

A connection per operation. SQLite in WAL mode handles this well at our scale,
and it avoids a long-lived connection shared between request handlers and the
background job worker.
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from api.app.config import get_settings

SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def utcnow() -> str:
    """ISO-8601 UTC, the only time format stored as text."""
    return datetime.now(UTC).isoformat()


@asynccontextmanager
async def connect() -> AsyncIterator[aiosqlite.Connection]:
    """Open an autocommit connection with our pragmas and row factory applied.

    Deliberately does NOT open a transaction. Most operations here are a single
    statement, and holding a write transaction for the life of every connection
    serialises the whole app against itself — the background worker and a
    polling request end up waiting on each other's locks. Callers that need
    several statements to be atomic wrap them in `transaction()`.
    """
    settings = get_settings()
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(settings.db_path, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        await conn.execute("PRAGMA journal_mode = WAL")
        await conn.execute("PRAGMA foreign_keys = ON")
        await conn.execute("PRAGMA busy_timeout = 5000")
        yield conn
    finally:
        await conn.close()


@asynccontextmanager
async def transaction(conn: aiosqlite.Connection) -> AsyncIterator[None]:
    """Make a group of statements atomic.

    BEGIN IMMEDIATE takes the write lock up front rather than discovering the
    conflict at COMMIT. The rollback is best-effort: when the task is cancelled
    mid-statement there may be no transaction left to roll back, and closing the
    connection discards uncommitted work anyway — so a failure to roll back must
    never mask the original error.
    """
    await conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        with suppress(Exception):
            await conn.execute("ROLLBACK")
        raise
    else:
        await conn.execute("COMMIT")


async def init_db() -> None:
    """Create tables if they do not exist. Safe to call on every startup."""
    settings = get_settings()
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(settings.db_path, isolation_level=None)
    try:
        await conn.executescript(SCHEMA_PATH.read_text())
    finally:
        await conn.close()


# --- Meetings --------------------------------------------------------------


async def create_meeting(
    conn: aiosqlite.Connection,
    *,
    meeting_id: str,
    title: str,
    source: str,
    audio_path: str | None,
    audio_mime: str | None,
) -> None:
    await conn.execute(
        """
        INSERT INTO meeting (id, title, created_at, source, status, audio_path, audio_mime)
        VALUES (?, ?, ?, ?, 'pending', ?, ?)
        """,
        (meeting_id, title, utcnow(), source, audio_path, audio_mime),
    )


async def get_meeting(conn: aiosqlite.Connection, meeting_id: str) -> sqlite3.Row | None:
    async with conn.execute("SELECT * FROM meeting WHERE id = ?", (meeting_id,)) as cursor:
        return await cursor.fetchone()


async def list_meetings(conn: aiosqlite.Connection) -> list[sqlite3.Row]:
    async with conn.execute("SELECT * FROM meeting ORDER BY created_at DESC") as cursor:
        return list(await cursor.fetchall())


async def set_meeting_status(
    conn: aiosqlite.Connection, meeting_id: str, status: str, *, duration_ms: int | None = None
) -> None:
    if duration_ms is None:
        await conn.execute("UPDATE meeting SET status = ? WHERE id = ?", (status, meeting_id))
    else:
        await conn.execute(
            "UPDATE meeting SET status = ?, duration_ms = ? WHERE id = ?",
            (status, duration_ms, meeting_id),
        )


async def set_clean_text(conn: aiosqlite.Connection, meeting_id: str, text: str | None) -> None:
    """Store the smart-pass blob. Whole-meeting only — it has no segments."""
    await conn.execute("UPDATE meeting SET clean_text = ? WHERE id = ?", (text, meeting_id))


async def set_raw_response(conn: aiosqlite.Connection, meeting_id: str, raw: str) -> None:
    await conn.execute("UPDATE meeting SET raw_response = ? WHERE id = ?", (raw, meeting_id))


async def delete_meeting(conn: aiosqlite.Connection, meeting_id: str) -> None:
    """Segments, speakers, jobs and recap go with it via ON DELETE CASCADE.

    The audio file on disk is the caller's job — see routes/meetings.py.
    """
    await conn.execute("DELETE FROM meeting WHERE id = ?", (meeting_id,))


# --- Segments and speakers -------------------------------------------------


async def replace_segments(
    conn: aiosqlite.Connection,
    meeting_id: str,
    rows: list[tuple[str, int, int, str, int, int, str, int, int]],
) -> None:
    """Write a meeting's transcript, replacing anything already there.

    Replacing rather than appending keeps a retried transcription job idempotent
    instead of doubling the transcript.
    """
    await conn.execute("DELETE FROM segment WHERE meeting_id = ?", (meeting_id,))
    await conn.executemany(
        """
        INSERT INTO segment
            (id, meeting_id, chunk_index, idx, speaker_label,
             start_ms, end_ms, text, char_start, char_end)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [(r[0], meeting_id, r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8]) for r in rows],
    )


async def get_segments(conn: aiosqlite.Connection, meeting_id: str) -> list[sqlite3.Row]:
    async with conn.execute(
        "SELECT * FROM segment WHERE meeting_id = ? ORDER BY idx", (meeting_id,)
    ) as cursor:
        return list(await cursor.fetchall())


async def replace_speakers(conn: aiosqlite.Connection, meeting_id: str, labels: list[str]) -> None:
    """Insert generated labels, preserving any display_name the user already set."""
    await conn.executemany(
        "INSERT OR IGNORE INTO speaker (meeting_id, label, display_name) VALUES (?, ?, NULL)",
        [(meeting_id, label) for label in labels],
    )


async def get_speakers(conn: aiosqlite.Connection, meeting_id: str) -> list[sqlite3.Row]:
    async with conn.execute(
        "SELECT * FROM speaker WHERE meeting_id = ? ORDER BY label", (meeting_id,)
    ) as cursor:
        return list(await cursor.fetchall())


async def rename_speaker(
    conn: aiosqlite.Connection, meeting_id: str, label: str, display_name: str | None
) -> int:
    cursor = await conn.execute(
        "UPDATE speaker SET display_name = ? WHERE meeting_id = ? AND label = ?",
        (display_name, meeting_id, label),
    )
    return cursor.rowcount


# --- Jobs ------------------------------------------------------------------


async def save_recap(
    conn: aiosqlite.Connection,
    meeting_id: str,
    *,
    model: str,
    payload: str,
    prompt_version: str,
) -> None:
    """Store the recap, replacing any earlier one.

    One recap per meeting: regenerating supersedes rather than accumulating.
    `prompt_version` rides along so a recap stays traceable to the prompt that
    produced it after that prompt changes.
    """
    await conn.execute(
        """
        INSERT INTO recap (meeting_id, model, created_at, json, prompt_version)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(meeting_id) DO UPDATE SET
            model = excluded.model,
            created_at = excluded.created_at,
            json = excluded.json,
            prompt_version = excluded.prompt_version
        """,
        (meeting_id, model, utcnow(), payload, prompt_version),
    )


async def get_recap(conn: aiosqlite.Connection, meeting_id: str) -> sqlite3.Row | None:
    async with conn.execute("SELECT * FROM recap WHERE meeting_id = ?", (meeting_id,)) as cursor:
        return await cursor.fetchone()


async def latest_job(conn: aiosqlite.Connection, meeting_id: str, kind: str) -> sqlite3.Row | None:
    """The most recent job of a kind for a meeting.

    The client needs this to answer "is my recap still being written?" after a
    page reload, when it no longer holds the job id the upload returned.
    """
    async with conn.execute(
        """
        SELECT * FROM job
        WHERE meeting_id = ? AND kind = ?
        ORDER BY created_at DESC, rowid DESC
        LIMIT 1
        """,
        (meeting_id, kind),
    ) as cursor:
        return await cursor.fetchone()


async def create_job(
    conn: aiosqlite.Connection, *, job_id: str, meeting_id: str, kind: str
) -> None:
    now = utcnow()
    await conn.execute(
        """
        INSERT INTO job (id, meeting_id, kind, status, progress, created_at, updated_at)
        VALUES (?, ?, ?, 'queued', 0, ?, ?)
        """,
        (job_id, meeting_id, kind, now, now),
    )


async def get_job(conn: aiosqlite.Connection, job_id: str) -> sqlite3.Row | None:
    async with conn.execute("SELECT * FROM job WHERE id = ?", (job_id,)) as cursor:
        return await cursor.fetchone()


async def claim_queued_jobs(conn: aiosqlite.Connection, limit: int) -> list[sqlite3.Row]:
    """Take up to `limit` queued jobs and mark them running.

    The UPDATE is what claims the job. Call this inside `transaction()`: running
    the SELECT and the UPDATE in one transaction is what stops two workers
    picking up the same job.
    """
    async with conn.execute(
        "SELECT * FROM job WHERE status = 'queued' ORDER BY created_at LIMIT ?", (limit,)
    ) as cursor:
        rows = list(await cursor.fetchall())
    if rows:
        await conn.executemany(
            "UPDATE job SET status = 'running', updated_at = ? WHERE id = ?",
            [(utcnow(), row["id"]) for row in rows],
        )
    return rows


async def update_job(
    conn: aiosqlite.Connection,
    job_id: str,
    *,
    status: str | None = None,
    stage: str | None = None,
    progress: int | None = None,
    error: str | None = None,
) -> None:
    sets: list[str] = ["updated_at = ?"]
    values: list[object] = [utcnow()]
    for column, value in (
        ("status", status),
        ("stage", stage),
        ("progress", progress),
        ("error", error),
    ):
        if value is not None:
            sets.append(f"{column} = ?")
            values.append(value)
    values.append(job_id)
    await conn.execute(f"UPDATE job SET {', '.join(sets)} WHERE id = ?", values)


async def fail_interrupted_jobs(conn: aiosqlite.Connection, reason: str) -> int:
    """Nothing may be left in `running` across a restart.

    We fail rather than silently re-running: a transcription costs money, and a
    retry is the user's decision to make.
    """
    cursor = await conn.execute(
        "UPDATE job SET status = 'failed', error = ?, updated_at = ? WHERE status = 'running'",
        (reason, utcnow()),
    )
    await conn.execute(
        "UPDATE meeting SET status = 'failed' WHERE status = 'transcribing'",
    )
    return cursor.rowcount
