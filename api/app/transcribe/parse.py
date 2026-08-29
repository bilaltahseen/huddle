"""Provider response -> our segments. A pure function, and the piece most likely
to be wrong, so it is kept separate from the I/O and tested against a recorded
real response in `fixtures/responses/`.

Everything provider-shaped stops here: duration strings become integer ms,
`spk:0` becomes `Speaker 1`, and word-level annotations become speaker turns.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from api.app.config import SEGMENT_GAP_MS


@dataclass(frozen=True)
class ParsedSegment:
    idx: int
    speaker_label: str
    start_ms: int
    end_ms: int
    text: str
    # The segment's span within the pass text. Kept as provenance: it maps a
    # segment back into the stored raw response when a parse turns out wrong.
    char_start: int
    char_end: int


@dataclass(frozen=True)
class ParsedTranscript:
    text: str
    segments: list[ParsedSegment]
    speakers: list[str]
    duration_ms: int


def parse_offset_ms(value: str | None) -> int:
    """`"0.400s"` -> 400. Protobuf duration JSON, always seconds with an `s`."""
    if not value:
        return 0
    return round(float(value.removesuffix("s")) * 1000)


def _pass_text(response: dict[str, Any]) -> str:
    """The transcript text.

    Note there is no top-level `output_text` despite what the docs show; the text
    lives on the model_output step's content.
    """
    parts: list[str] = []
    for step in response.get("steps", []):
        for content in step.get("content", []):
            if content.get("type") == "text" and content.get("text"):
                parts.append(content["text"])
    return "".join(parts)


def _annotations(response: dict[str, Any]) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for step in response.get("steps", []):
        for content in step.get("content", []):
            for annotation in content.get("annotations", []) or []:
                if annotation.get("type") == "word_info":
                    words.append(annotation)
    return words


def extract_text(response: dict[str, Any]) -> str:
    """Text only — what the smart (clean) pass returns, with no structure."""
    return _pass_text(response)


def parse_transcript(response: dict[str, Any], *, gap_ms: int = SEGMENT_GAP_MS) -> ParsedTranscript:
    """Parse a structured pass (verbatim + diarization + word timestamps).

    Words are grouped into a new segment whenever the speaker changes or the
    silence between words exceeds `gap_ms`.
    """
    text = _pass_text(response)
    words = _annotations(response)
    if not words:
        # A pass with no annotations (smart mode, or diarization disabled) has no
        # structure to recover. Return the text and let the caller decide; do not
        # invent a single fake segment spanning the meeting.
        return ParsedTranscript(text=text, segments=[], speakers=[], duration_ms=0)

    # Provider labels are `spk:0`, `spk:1`, ... Map them to ours in order of first
    # appearance so the numbering matches reading order rather than the
    # provider's internal indices.
    label_map: dict[str, str] = {}

    def our_label(raw: str | None) -> str:
        key = raw or "spk:0"
        if key not in label_map:
            label_map[key] = f"Speaker {len(label_map) + 1}"
        return label_map[key]

    segments: list[ParsedSegment] = []
    group: list[dict[str, Any]] = []
    group_label = our_label(words[0].get("speaker"))

    def flush() -> None:
        if not group:
            return
        char_start = int(group[0].get("start_index", 0))
        char_end = int(group[-1].get("end_index", char_start))
        # Slice the pass text rather than joining word tokens: the original
        # spacing and punctuation are already correct there.
        body = text[char_start:char_end].strip() if text else " ".join(w["text"] for w in group)
        segments.append(
            ParsedSegment(
                idx=len(segments),
                speaker_label=group_label,
                start_ms=parse_offset_ms(group[0].get("start_offset")),
                end_ms=parse_offset_ms(group[-1].get("end_offset")),
                text=body,
                char_start=char_start,
                char_end=char_end,
            )
        )

    previous_end = parse_offset_ms(words[0].get("start_offset"))
    for word in words:
        label = our_label(word.get("speaker"))
        start = parse_offset_ms(word.get("start_offset"))
        if group and (label != group_label or start - previous_end > gap_ms):
            flush()
            group = []
            group_label = label
        group.append(word)
        previous_end = parse_offset_ms(word.get("end_offset"))
    flush()

    return ParsedTranscript(
        text=text,
        segments=segments,
        speakers=list(label_map.values()),
        duration_ms=max((s.end_ms for s in segments), default=0),
    )
