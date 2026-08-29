"""Files API upload. Audio goes here first; interactions reference it by URI.

Uploaded files are retained by the provider for 48 hours and are not our storage.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from api.app.errors import ProviderError
from api.app.transcribe.client import GeminiClient


async def upload_audio(client: GeminiClient, path: Path, mime_type: str) -> str:
    """Upload via the resumable protocol and return the file URI.

    Two requests: a `start` that returns an upload URL in a header, then an
    `upload, finalize` that sends the bytes.
    """
    data = await asyncio.to_thread(path.read_bytes)

    start = await client.request(
        "POST",
        f"{client.base_url}/upload/v1beta/files",
        headers={
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(len(data)),
            "X-Goog-Upload-Header-Content-Type": mime_type,
            "Content-Type": "application/json",
        },
        json={"file": {"display_name": path.name}},
    )

    upload_url = start.headers.get("x-goog-upload-url")
    if not upload_url:
        raise ProviderError(
            "The transcription service did not accept the upload.",
            detail="No X-Goog-Upload-URL header on the resumable start response.",
            retryable=True,
        )

    finalized = await client.request(
        "POST",
        upload_url,
        headers={
            "Content-Length": str(len(data)),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        },
        content=data,
    )

    file_info: dict[str, Any] = finalized.json().get("file", {})
    uri = file_info.get("uri")
    if not uri:
        raise ProviderError(
            "The transcription service did not return a file reference.",
            detail=finalized.text[:500],
            retryable=True,
        )
    return str(uri)
