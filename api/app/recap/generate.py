"""Turn a finished transcript into a recap.

A separate model call over the structured pass, requested as JSON against a
schema and validated — never parsed from prose. Citations are checked against
the real segment ids before the recap is stored, because a citation pointing at
a segment that does not exist is worse than no citation: the UI would render a
dead link and the reader would trust it.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import ValidationError

from api.app.config import GEMINI_BASE_URL, MODEL_RECAP, RECAP_MAX_SEGMENTS
from api.app.errors import ProviderError
from api.app.recap.prompt import PROMPT_VERSION, SYSTEM_PROMPT
from api.app.recap.schema import Recap
from api.app.transcribe.client import GeminiClient

logger = logging.getLogger(__name__)

# Mirrors api.app.recap.schema.Recap. Written out rather than generated from the
# Pydantic model because the API rejects the `$defs`/`$ref` indirection that
# model_json_schema() emits for nested models.
RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "segment_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "segment_ids"],
            },
        },
        "action_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "owner": {"type": "string", "nullable": True},
                    "due": {"type": "string", "nullable": True},
                    "segment_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "segment_ids"],
            },
        },
        "open_questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "segment_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "segment_ids"],
            },
        },
    },
    "required": ["summary", "decisions", "action_items", "open_questions"],
}


def render_transcript(segments: list[dict[str, Any]], speakers: dict[str, str]) -> str:
    """Lay the transcript out so every line carries the id the model must cite.

    Speaker display names are used when the user has set them: a recap that says
    "Priya owns the migration" reads better than one naming "Speaker 2", and the
    citation still resolves by segment id either way.
    """
    lines = []
    for segment in segments:
        label = segment["speaker_label"]
        name = speakers.get(label) or label
        lines.append(f"[{segment['id']}] {name}: {segment['text']}")
    return "\n".join(lines)


def _drop_bad_citations(recap: Recap, valid_ids: set[str]) -> tuple[Recap, int]:
    """Remove citations to segments that do not exist, and items left uncited.

    The model occasionally invents an id. Keeping the claim while silently
    dropping its evidence would present an uncitable statement as sourced, so an
    item that ends up with no real citation is dropped entirely.
    """
    dropped = 0

    def clean(items: list[Any]) -> list[Any]:
        nonlocal dropped
        kept = []
        for item in items:
            real = [sid for sid in item.segment_ids if sid in valid_ids]
            if not real:
                dropped += 1
                continue
            item.segment_ids = real
            kept.append(item)
        return kept

    recap.decisions = clean(recap.decisions)
    recap.action_items = clean(recap.action_items)
    recap.open_questions = clean(recap.open_questions)
    return recap, dropped


async def generate_recap(
    segments: list[dict[str, Any]], speakers: dict[str, str]
) -> tuple[Recap, str, str]:
    """Generate and validate a recap. Returns (recap, model, prompt_version)."""
    if not segments:
        raise ProviderError(
            "This meeting has no transcript to summarise.",
            detail="generate_recap called with zero segments",
        )
    if len(segments) > RECAP_MAX_SEGMENTS:
        # Chunk-and-merge is not built yet. Failing loudly beats silently
        # recapping the first third of a long meeting.
        raise ProviderError(
            "This meeting is too long to recap in one pass. Splitting long "
            "meetings is not supported yet.",
            detail=f"{len(segments)} segments exceeds RECAP_MAX_SEGMENTS={RECAP_MAX_SEGMENTS}",
        )

    body = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": render_transcript(segments, speakers)}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": RESPONSE_SCHEMA,
        },
    }

    async with GeminiClient() as client:
        response = await client.request(
            "POST",
            f"{GEMINI_BASE_URL}/v1beta/models/{MODEL_RECAP}:generateContent",
            json=body,
        )

    payload = response.json()
    try:
        text = payload["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError) as exc:
        raise ProviderError(
            "The recap service returned a response we could not read.",
            detail=json.dumps(payload)[:2000],
        ) from exc

    try:
        recap = Recap.model_validate_json(text)
    except ValidationError as exc:
        # Structured output is requested, so this means the contract broke.
        # Never fall back to parsing prose out of it.
        raise ProviderError(
            "The recap came back in an unexpected shape. Try generating it again.",
            detail=f"{exc}\n---\n{text[:1000]}",
        ) from exc

    recap, dropped = _drop_bad_citations(recap, {s["id"] for s in segments})
    if dropped:
        logger.warning("Dropped %d recap item(s) citing unknown segments", dropped)

    return recap, MODEL_RECAP, PROMPT_VERSION
