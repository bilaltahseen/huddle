"""Route behaviour: what we accept, what we refuse, and how we refuse it."""

from __future__ import annotations

from httpx import AsyncClient


async def test_health(client: AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200


async def test_upload_returns_202_with_a_job(client: AsyncClient) -> None:
    response = await client.post(
        "/api/meetings", files={"file": ("standup.wav", b"RIFFfake", "audio/wav")}
    )
    assert response.status_code == 202
    body = response.json()
    assert body["meeting_id"] and body["job_id"]

    # The meeting exists immediately and is pending — the transcript is not
    # blocked on, which is the whole point of the 202.
    meeting = await client.get(f"/api/meetings/{body['meeting_id']}")
    assert meeting.status_code == 200
    assert meeting.json()["status"] == "pending"
    assert meeting.json()["segments"] == []


async def test_video_upload_is_refused_with_actionable_advice(client: AsyncClient) -> None:
    response = await client.post(
        "/api/meetings", files={"file": ("zoom-call.mp4", b"\x00\x00", "video/mp4")}
    )
    assert response.status_code == 415
    message = response.json()["message"]
    # The most likely thing a real user drops on us. A generic "unsupported
    # format" would leave them stuck, so the message must name the fix.
    assert "audio track" in message


async def test_unknown_format_is_refused_with_the_accepted_list(client: AsyncClient) -> None:
    response = await client.post(
        "/api/meetings", files={"file": ("notes.pdf", b"%PDF", "application/pdf")}
    )
    assert response.status_code == 415
    assert ".wav" in response.json()["message"]


async def test_missing_meeting_is_a_404_not_an_empty_transcript(client: AsyncClient) -> None:
    response = await client.get("/api/meetings/does-not-exist")
    assert response.status_code == 404


async def test_missing_job_is_a_404(client: AsyncClient) -> None:
    assert (await client.get("/api/jobs/nope")).status_code == 404


async def test_delete_removes_the_meeting_and_its_audio(client: AsyncClient) -> None:
    from pathlib import Path

    from api.app import db

    created = await client.post(
        "/api/meetings", files={"file": ("private.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = created.json()["meeting_id"]

    async with db.connect() as conn:
        row = await db.get_meeting(conn, meeting_id)
        assert row is not None
        audio_path = Path(row["audio_path"])
    assert audio_path.exists()

    assert (await client.delete(f"/api/meetings/{meeting_id}")).status_code == 204
    assert (await client.get(f"/api/meetings/{meeting_id}")).status_code == 404
    # Meeting audio is other people's voices; deleting has to mean deleting.
    assert not audio_path.exists()


async def test_speaker_rename_applies_across_the_transcript(client: AsyncClient) -> None:
    from api.app import db

    created = await client.post(
        "/api/meetings", files={"file": ("standup.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = created.json()["meeting_id"]

    async with db.connect() as conn:
        await db.replace_segments(
            conn,
            meeting_id,
            [("seg1", 0, 0, "Speaker 1", 0, 500, "Morning.", 0, 8)],
        )
        await db.replace_speakers(conn, meeting_id, ["Speaker 1"])

    response = await client.patch(
        f"/api/meetings/{meeting_id}/speakers/Speaker 1", json={"display_name": "Bilal"}
    )
    assert response.status_code == 200

    detail = (await client.get(f"/api/meetings/{meeting_id}")).json()
    assert detail["speakers"] == [{"label": "Speaker 1", "display_name": "Bilal"}]
    # The rename lives on the speaker row, so segments keep the generated label
    # and renaming again stays one update.
    assert detail["segments"][0]["speaker_label"] == "Speaker 1"


async def test_renaming_an_unknown_speaker_is_a_404(client: AsyncClient) -> None:
    created = await client.post(
        "/api/meetings", files={"file": ("standup.wav", b"RIFFfake", "audio/wav")}
    )
    meeting_id = created.json()["meeting_id"]
    response = await client.patch(
        f"/api/meetings/{meeting_id}/speakers/Speaker 9", json={"display_name": "Nobody"}
    )
    assert response.status_code == 404
