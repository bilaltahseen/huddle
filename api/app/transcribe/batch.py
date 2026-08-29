"""The batch adapter: audio file in, our transcript out.

This is one of the two entry points the rest of the app is allowed to use. It
owns the option combinations, because the valid ones are not obvious and getting
them wrong fails at request time with an error the user cannot act on.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from api.app.config import (
    BATCH_MODE_SMART,
    BATCH_MODE_VERBATIM,
    DIARIZATION_SPEAKER,
    MODEL_TRANSCRIBE_BATCH,
    TIMESTAMP_GRANULARITY_WORD,
)
from api.app.errors import AudioTooLongError, ProviderError
from api.app.transcribe.client import GeminiClient
from api.app.transcribe.files import upload_audio
from api.app.transcribe.parse import ParsedTranscript, extract_text, parse_transcript

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TranscribeOptions:
    language_codes: list[str] = field(default_factory=lambda: ["en-US"])


@dataclass(frozen=True)
class TranscriptionResult:
    transcript: ParsedTranscript
    # Kept so a wrong parse can be diagnosed against what actually came back.
    raw: dict[str, Any]
    # The smart pass, when it was asked for and succeeded. None means we have no
    # cleaned prose for this meeting — which the UI must show as an unavailable
    # tab rather than an empty one.
    clean_text: str | None = None


def _structured_config(options: TranscribeOptions) -> dict[str, Any]:
    """Verbatim + diarization + word timestamps.

    Note what is absent: `custom_vocabulary`. It is incompatible with both
    diarization and word timestamps (probe-confirmed, documented nowhere), and
    structure is what the whole app hangs off. This function takes no vocabulary
    argument so the invalid combination cannot be constructed by accident —
    domain terms are handled after transcription instead.
    """
    return {
        "language_codes": list(options.language_codes),
        "mode": {
            "type": BATCH_MODE_VERBATIM,
            "diarization_mode": DIARIZATION_SPEAKER,
            "timestamp_granularities": [TIMESTAMP_GRANULARITY_WORD],
        },
    }


def _clean_config(options: TranscribeOptions, vocabulary: list[str] | None) -> dict[str, Any]:
    """Smart mode: cleaned prose, no speakers, no timings.

    Vocabulary IS allowed here, because this pass has neither diarization nor
    timestamps to conflict with.
    """
    config: dict[str, Any] = {
        "language_codes": list(options.language_codes),
        "mode": BATCH_MODE_SMART,
    }
    if vocabulary:
        config["custom_vocabulary"] = list(vocabulary)
    return config


async def _interact(client: GeminiClient, file_uri: str, mime: str, config: dict[str, Any]) -> Any:
    try:
        response = await client.request(
            "POST",
            f"{client.base_url}/v1beta/interactions",
            headers={"Content-Type": "application/json"},
            json={
                "model": MODEL_TRANSCRIBE_BATCH,
                "input": [{"type": "audio", "uri": file_uri, "mime_type": mime}],
                "generation_config": {"transcription_config": config},
            },
        )
    except ProviderError as exc:
        # The structured pass caps at 30 minutes of audio. We deliberately do not
        # probe duration locally, so the provider's rejection is where we learn
        # it — translate it into advice the user can act on.
        detail = (exc.detail or "").lower()
        if any(word in detail for word in ("duration", "too long", "exceeds")):
            raise AudioTooLongError(
                "This recording is longer than the 30 minutes we can transcribe in one pass. "
                "Split it and upload the parts separately.",
                detail=exc.detail,
            ) from exc
        raise
    return response.json()


async def transcribe_file(
    path: Path,
    mime_type: str,
    options: TranscribeOptions | None = None,
    *,
    with_clean: bool = False,
    vocabulary: list[str] | None = None,
    client: GeminiClient | None = None,
) -> TranscriptionResult:
    """Transcribe an audio file into speaker-labeled, timestamped segments.

    With `with_clean`, also runs the smart pass for the readable tab. Both
    passes share one upload: the file is the expensive part to move, and a
    30-minute recording should not cross the wire twice.

    The clean pass is best-effort. It is a second, independent call, and losing
    it costs a secondary tab — failing the whole job over it would throw away a
    perfectly good structured transcript.
    """
    options = options or TranscribeOptions()
    owns = client is None
    client = client or GeminiClient()
    try:
        file_uri = await upload_audio(client, path, mime_type)
        raw = await _interact(client, file_uri, mime_type, _structured_config(options))

        clean_text: str | None = None
        if with_clean:
            try:
                clean_raw = await _interact(
                    client, file_uri, mime_type, _clean_config(options, vocabulary)
                )
                clean_text = extract_text(clean_raw)
            except (ProviderError, AudioTooLongError) as exc:
                logger.warning("Clean pass failed; keeping the structured transcript: %s", exc)

        return TranscriptionResult(transcript=parse_transcript(raw), raw=raw, clean_text=clean_text)
    finally:
        if owns:
            await client.aclose()


async def transcribe_clean(
    path: Path,
    mime_type: str,
    options: TranscribeOptions | None = None,
    *,
    vocabulary: list[str] | None = None,
    client: GeminiClient | None = None,
) -> str:
    """The smart pass on its own, for re-running it without a full transcription.

    The pipeline gets its clean text from `transcribe_file(with_clean=True)`,
    which shares one upload across both passes. Use this only when the
    structured transcript already exists.

    On the probe sample smart mode returned text byte-identical to verbatim, so
    whether it earns its second call is still unproven on real disfluent speech.
    """
    options = options or TranscribeOptions()
    owns = client is None
    client = client or GeminiClient()
    try:
        file_uri = await upload_audio(client, path, mime_type)
        raw = await _interact(client, file_uri, mime_type, _clean_config(options, vocabulary))
        return extract_text(raw)
    finally:
        if owns:
            await client.aclose()
