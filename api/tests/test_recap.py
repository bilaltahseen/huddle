"""Recap: citation integrity, storage, and the routes around it.

No test hits the network. The provider call is stubbed with the shape a real
response has — verified against the live API on 2026-08-29.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from httpx import AsyncClient

from api.app import db
from api.app.models import JobKind, JobStatus, MeetingStatus
from api.app.recap.generate import _drop_bad_citations, render_transcript
from api.app.recap.schema import ActionItem, Decision, OpenQuestion, Recap


def _segments() -> list[dict[str, Any]]:
    return [
        {"id": "seg-1", "speaker_label": "Speaker 1", "text": "Let's ship Wednesday."},
        {"id": "seg-2", "speaker_label": "Speaker 2", "text": "I'll send the note."},
    ]


def test_transcript_is_rendered_with_citable_ids() -> None:
    rendered = render_transcript(_segments(), {})
    assert "[seg-1] Speaker 1: Let's ship Wednesday." in rendered
    assert "[seg-2] Speaker 2: I'll send the note." in rendered


def test_display_names_are_used_when_set() -> None:
    """A recap naming Priya reads better than one naming Speaker 2, and the
    citation still resolves by segment id either way."""
    rendered = render_transcript(_segments(), {"Speaker 2": "Priya"})
    assert "[seg-2] Priya:" in rendered
    assert "Speaker 2" not in rendered


def test_invented_citations_are_dropped_with_their_claim() -> None:
    """The model occasionally cites a segment that does not exist. Keeping the
    claim while dropping its evidence would present an uncitable statement as
    sourced, so the whole item goes."""
    recap = Recap(
        summary="s",
        decisions=[Decision(text="real", segment_ids=["seg-1", "ghost"])],
        action_items=[ActionItem(text="fabricated", segment_ids=["ghost"])],
        open_questions=[OpenQuestion(text="also real", segment_ids=["seg-2"])],
    )
    cleaned, dropped = _drop_bad_citations(recap, {"seg-1", "seg-2"})

    assert dropped == 1
    assert [d.text for d in cleaned.decisions] == ["real"]
    # The bad id is stripped, the good one survives.
    assert cleaned.decisions[0].segment_ids == ["seg-1"]
    # An item with no surviving citation is removed entirely.
    assert cleaned.action_items == []
    assert len(cleaned.open_questions) == 1


def test_unassigned_action_items_are_preserved() -> None:
    """An action item with no owner is a real meeting outcome. Inventing an
    owner would be worse than leaving it blank, so nothing fills it in."""
    item = ActionItem(text="Chase legal", segment_ids=["seg-1"])
    assert item.owner is None
    assert item.due is None


async def test_recap_route_404s_before_one_is_written(client: AsyncClient) -> None:
    upload = await client.post(
        "/api/meetings", files={"file": ("sync.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = upload.json()["meeting_id"]

    response = await client.get(f"/api/meetings/{meeting_id}/recap")
    assert response.status_code == 404
    # Not-yet-written is a normal state, and the message says so rather than
    # reading like a failure.
    assert "automatically" in response.json()["message"]


async def test_stored_recap_is_returned_with_its_provenance(client: AsyncClient) -> None:
    upload = await client.post(
        "/api/meetings", files={"file": ("sync.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = upload.json()["meeting_id"]

    recap = Recap(summary="We shipped.", decisions=[Decision(text="Ship", segment_ids=["a"])])
    async with db.connect() as conn:
        await db.save_recap(
            conn,
            meeting_id,
            model="gemini-3.5-flash",
            payload=recap.model_dump_json(),
            prompt_version="recap-v1",
        )

    response = await client.get(f"/api/meetings/{meeting_id}/recap")
    assert response.status_code == 200
    body = response.json()
    assert body["recap"]["summary"] == "We shipped."
    # Provenance travels with the recap so it stays traceable after the prompt changes.
    assert body["prompt_version"] == "recap-v1"
    assert body["model"] == "gemini-3.5-flash"


async def test_regenerating_replaces_rather_than_accumulates(client: AsyncClient) -> None:
    upload = await client.post(
        "/api/meetings", files={"file": ("sync.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = upload.json()["meeting_id"]

    async with db.connect() as conn:
        for summary in ("first", "second"):
            await db.save_recap(
                conn,
                meeting_id,
                model="m",
                payload=Recap(summary=summary).model_dump_json(),
                prompt_version="recap-v1",
            )

    response = await client.get(f"/api/meetings/{meeting_id}/recap")
    assert response.json()["recap"]["summary"] == "second"


async def test_regenerate_refuses_without_a_transcript(client: AsyncClient) -> None:
    upload = await client.post(
        "/api/meetings", files={"file": ("sync.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = upload.json()["meeting_id"]

    response = await client.post(f"/api/meetings/{meeting_id}/recap")
    assert response.status_code == 404
    assert "no transcript" in response.json()["message"].lower()


async def test_meeting_jobs_route_reports_latest_of_each_kind(client: AsyncClient) -> None:
    """A reloaded page has no job id, so it finds its way back through here."""
    upload = await client.post(
        "/api/meetings", files={"file": ("sync.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = upload.json()["meeting_id"]

    response = await client.get(f"/api/meetings/{meeting_id}/jobs")
    assert response.status_code == 200
    body = response.json()
    assert body["transcribe"]["kind"] == "transcribe"
    assert body["recap"] is None


async def test_audio_route_serves_the_recording(client: AsyncClient) -> None:
    upload = await client.post(
        "/api/meetings", files={"file": ("sync.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = upload.json()["meeting_id"]

    response = await client.get(f"/api/meetings/{meeting_id}/audio")
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"


async def test_audio_route_404s_when_the_file_is_gone(client: AsyncClient) -> None:
    upload = await client.post(
        "/api/meetings", files={"file": ("sync.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = upload.json()["meeting_id"]

    async with db.connect() as conn:
        row = await db.get_meeting(conn, meeting_id)
        assert row is not None
        from pathlib import Path

        Path(row["audio_path"]).unlink()

    response = await client.get(f"/api/meetings/{meeting_id}/audio")
    assert response.status_code == 404


async def test_failed_recap_leaves_the_meeting_usable() -> None:
    """A recap that could not be written must not mark the meeting failed —
    that would hide a perfectly good transcript from the user."""
    from api.app.jobs import JobRunner

    # These two tests drive the runner directly rather than through HTTP, so
    # they create the schema themselves instead of leaning on the client fixture.
    await db.init_db()
    async with db.connect() as conn:
        await db.create_meeting(
            conn,
            meeting_id="m1",
            title="Sync",
            source="upload",
            audio_path="/tmp/none.wav",
            audio_mime="audio/wav",
        )
        await db.set_meeting_status(conn, "m1", MeetingStatus.READY.value)
        await db.create_job(conn, job_id="j1", meeting_id="m1", kind=JobKind.RECAP.value)

    runner = JobRunner()
    await runner._fail("j1", "m1", "Provider was unreachable.", JobKind.RECAP.value)

    async with db.connect() as conn:
        meeting = await db.get_meeting(conn, "m1")
        job = await db.get_job(conn, "j1")

    assert meeting is not None and job is not None
    assert meeting["status"] == MeetingStatus.READY.value
    assert job["status"] == JobStatus.FAILED.value
    # A terminal failure always carries a reason.
    assert job["error"] == "Provider was unreachable."


async def test_failed_transcription_does_mark_the_meeting_failed() -> None:
    from api.app.jobs import JobRunner

    await db.init_db()
    async with db.connect() as conn:
        await db.create_meeting(
            conn,
            meeting_id="m2",
            title="Sync",
            source="upload",
            audio_path="/tmp/none.wav",
            audio_mime="audio/wav",
        )
        await db.create_job(conn, job_id="j2", meeting_id="m2", kind=JobKind.TRANSCRIBE.value)

    runner = JobRunner()
    await runner._fail("j2", "m2", "Audio was unreadable.", JobKind.TRANSCRIBE.value)

    async with db.connect() as conn:
        meeting = await db.get_meeting(conn, "m2")
    assert meeting is not None
    assert meeting["status"] == MeetingStatus.FAILED.value


@pytest.mark.parametrize("payload", ['{"summary": 5}', "not json at all", "{}"])
async def test_malformed_recap_json_is_rejected_not_guessed(payload: str) -> None:
    """Structured output is requested; if it comes back broken we fail loudly
    rather than falling back to parsing prose out of it."""
    from pydantic import ValidationError

    with pytest.raises((ValidationError, ValueError)):
        Recap.model_validate(json.loads(payload) if payload.startswith("{") else payload)


async def test_clean_pass_is_stored_and_shares_one_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    """The readable tab needs `clean_text`, and the audio must be uploaded once.

    Both passes run against the same file URI: the file is the expensive part to
    move, and a 30-minute recording should not cross the wire twice.
    """
    from pathlib import Path

    from api.app.transcribe import batch

    uploads: list[str] = []
    configs: list[Any] = []

    async def fake_upload(_client: Any, path: Path, _mime: str) -> str:
        uploads.append(str(path))
        return "files/fake-uri"

    async def fake_interact(_client: Any, uri: str, _mime: str, config: dict[str, Any]) -> Any:
        configs.append(config)
        assert uri == "files/fake-uri"
        if config["mode"] == "smart":
            return {"steps": [{"content": [{"type": "text", "text": "Cleaned prose."}]}]}
        return {
            "steps": [
                {
                    "content": [
                        {
                            "type": "text",
                            "text": "Um, so, Wednesday.",
                            "annotations": [
                                {
                                    "type": "word_info",
                                    "text": "Um,",
                                    "speaker": "spk:0",
                                    "start_index": 0,
                                    "end_index": 3,
                                    "start_offset": "0s",
                                    "end_offset": "0.4s",
                                }
                            ],
                        }
                    ]
                }
            ]
        }

    monkeypatch.setattr(batch, "upload_audio", fake_upload)
    monkeypatch.setattr(batch, "_interact", fake_interact)

    result = await batch.transcribe_file(Path("/tmp/x.wav"), "audio/wav", with_clean=True)

    assert result.clean_text == "Cleaned prose."
    assert len(uploads) == 1, "both passes must share a single upload"
    # The structured pass carries diarization and timestamps; the clean pass
    # carries neither, and must never carry them.
    assert configs[0]["mode"]["diarization_mode"] == "speaker"
    assert configs[1]["mode"] == "smart"
    assert "diarization_mode" not in str(configs[1]["mode"])


async def test_a_failed_clean_pass_keeps_the_transcript(monkeypatch: pytest.MonkeyPatch) -> None:
    """Losing the clean pass costs a secondary tab. Failing the whole job over it
    would throw away a perfectly good structured transcript."""
    from pathlib import Path

    from api.app.errors import ProviderError
    from api.app.transcribe import batch

    async def fake_upload(_client: Any, _path: Path, _mime: str) -> str:
        return "files/fake-uri"

    async def fake_interact(_client: Any, _uri: str, _mime: str, config: dict[str, Any]) -> Any:
        if config["mode"] == "smart":
            raise ProviderError("Smart mode is unavailable.")
        return {
            "steps": [
                {
                    "content": [
                        {
                            "type": "text",
                            "text": "Wednesday.",
                            "annotations": [
                                {
                                    "type": "word_info",
                                    "text": "Wednesday.",
                                    "speaker": "spk:0",
                                    "start_index": 0,
                                    "end_index": 10,
                                    "start_offset": "0s",
                                    "end_offset": "0.5s",
                                }
                            ],
                        }
                    ]
                }
            ]
        }

    monkeypatch.setattr(batch, "upload_audio", fake_upload)
    monkeypatch.setattr(batch, "_interact", fake_interact)

    result = await batch.transcribe_file(Path("/tmp/x.wav"), "audio/wav", with_clean=True)

    assert result.clean_text is None
    assert len(result.transcript.segments) == 1
