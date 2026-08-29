"""Parsing is the piece most likely to be wrong, and the docs were wrong about
the response shape, so these run against a response recorded from the real API.
"""

from __future__ import annotations

from typing import Any

from api.app.transcribe.parse import parse_offset_ms, parse_transcript


def test_parse_offset_handles_protobuf_durations() -> None:
    assert parse_offset_ms("0s") == 0
    assert parse_offset_ms("0.400s") == 400
    assert parse_offset_ms("5.200s") == 5200
    assert parse_offset_ms(None) == 0


def test_text_comes_from_steps_not_output_text(structured_response: dict[str, Any]) -> None:
    # The documented top-level `output_text` does not exist; a parser written
    # from the docs would return nothing here.
    assert "output_text" not in structured_response
    result = parse_transcript(structured_response)
    assert result.text.startswith("Okay, so let's meet")


def test_speaker_labels_are_ours_not_the_providers(structured_response: dict[str, Any]) -> None:
    result = parse_transcript(structured_response)
    assert result.speakers == ["Speaker 1"]
    assert all(segment.speaker_label == "Speaker 1" for segment in result.segments)
    assert all("spk:" not in segment.speaker_label for segment in result.segments)


def test_timings_are_integer_milliseconds(structured_response: dict[str, Any]) -> None:
    result = parse_transcript(structured_response)
    assert result.segments
    first = result.segments[0]
    assert isinstance(first.start_ms, int)
    assert first.start_ms == 0
    assert result.duration_ms == 5400


def test_segments_are_contiguous_and_ordered(structured_response: dict[str, Any]) -> None:
    result = parse_transcript(structured_response)
    assert [s.idx for s in result.segments] == list(range(len(result.segments)))
    for segment in result.segments:
        assert segment.end_ms >= segment.start_ms
        assert segment.text


def test_char_offsets_locate_the_segment_in_the_pass_text(
    structured_response: dict[str, Any],
) -> None:
    result = parse_transcript(structured_response)
    for segment in result.segments:
        assert result.text[segment.char_start : segment.char_end].strip() == segment.text


def test_speaker_change_starts_a_new_segment() -> None:
    response = {
        "steps": [
            {
                "type": "model_output",
                "content": [
                    {
                        "type": "text",
                        "text": "Hello there friend",
                        "annotations": [
                            {
                                "type": "word_info",
                                "text": "Hello",
                                "speaker": "spk:0",
                                "start_index": 0,
                                "end_index": 5,
                                "start_offset": "0s",
                                "end_offset": "0.5s",
                            },
                            {
                                "type": "word_info",
                                "text": "there",
                                "speaker": "spk:1",
                                "start_index": 6,
                                "end_index": 11,
                                "start_offset": "0.5s",
                                "end_offset": "1.0s",
                            },
                            {
                                "type": "word_info",
                                "text": "friend",
                                "speaker": "spk:1",
                                "start_index": 12,
                                "end_index": 18,
                                "start_offset": "1.0s",
                                "end_offset": "1.5s",
                            },
                        ],
                    }
                ],
            }
        ]
    }
    result = parse_transcript(response)
    assert [s.speaker_label for s in result.segments] == ["Speaker 1", "Speaker 2"]
    assert [s.text for s in result.segments] == ["Hello", "there friend"]


def test_a_long_pause_splits_a_segment() -> None:
    def word(text: str, start: float, end: float, at: int) -> dict[str, Any]:
        return {
            "type": "word_info",
            "text": text,
            "speaker": "spk:0",
            "start_index": at,
            "end_index": at + len(text),
            "start_offset": f"{start}s",
            "end_offset": f"{end}s",
        }

    response = {
        "steps": [
            {
                "type": "model_output",
                "content": [
                    {
                        "type": "text",
                        "text": "one two",
                        "annotations": [word("one", 0, 0.4, 0), word("two", 9.0, 9.4, 4)],
                    }
                ],
            }
        ]
    }
    result = parse_transcript(response)
    assert len(result.segments) == 2


def test_a_pass_without_annotations_invents_no_structure() -> None:
    """Smart mode returns text and nothing else. Faking a segment that spans the
    meeting would give the recap citations that point at nothing real."""
    response = {
        "steps": [{"type": "model_output", "content": [{"type": "text", "text": "Just prose."}]}]
    }
    result = parse_transcript(response)
    assert result.text == "Just prose."
    assert result.segments == []
    assert result.duration_ms == 0
