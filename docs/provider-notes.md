# Provider notes — Gemini 3.5 Transcribe

Checked: 2026-08-29, against the official Gemini API docs AND a live probe run
on our own key (`scripts/probe-transcribe.mjs`, raw responses in
`docs/probe-output/`). Findings marked **[probe]** are what the API actually did
and outrank the docs — several doc statements turned out to be wrong.

## Model IDs (confirmed)

- `gemini-3.5-transcribe` — file/batch, via the **Interactions API**
- `gemini-3.5-transcribe-live` — streaming, via the **Live API**

Both are in public preview. SDK package: `@google/genai` (JS/TS).

**[probe] Both model IDs are live on our key** — they appear in `GET
/v1beta/models` and five real transcription calls returned 200. Auth is the
header `x-goog-api-key`. Our key is in `.env` as `GEMINI_API_KEY` (note:
AGENTS.md says `GOOGLE_API_KEY` in `.env.local` — one of the two needs fixing).

## Batch path — Interactions API

`POST https://generativelanguage.googleapis.com/v1beta/interactions`

```json
{
  "model": "gemini-3.5-transcribe",
  "input": [{ "type": "audio", "uri": "FILE_URI", "mime_type": "audio/mp3" }],
  "generation_config": {
    "transcription_config": {
      "language_codes": ["en-US"],
      "custom_vocabulary": ["Gemini", "Kubernetes"],
      "mode": {
        "type": "verbatim",
        "diarization_mode": "speaker",
        "timestamp_granularities": ["word"]
      }
    }
  }
}
```

**[probe] Real response** (the documented one is wrong — there is no
`output_text` field, and speaker labels are `spk:0`, not `spk_1`):

```json
{
  "id": "...", "object": "...", "model": "gemini-3.5-transcribe",
  "status": "completed", "created": ..., "updated": ...,
  "service_tier": "standard",
  "usage": {
    "total_tokens": 139, "total_input_tokens": 139, "total_output_tokens": 0,
    "input_tokens_by_modality": [{"modality": "audio", "tokens": 138},
                                 {"modality": "text", "tokens": 1}],
    "total_cached_tokens": 0, "raw_prompt_token": 218
  },
  "steps": [{
    "type": "model_output",
    "content": [{
      "type": "text",
      "text": "Okay, so let's meet Tuesday, no, Wednesday at four. ...",
      "annotations": [{
        "type": "word_info",
        "text": "Okay,", "speaker": "spk:0",
        "start_index": 0, "end_index": 5,
        "start_offset": "0s", "end_offset": "0.400s"
      }]
    }]
  }]
}
```

Parsing notes, all **[probe]**-confirmed:

- Transcript text is `steps[].content[].text`. There is **no top-level
  `output_text`** — do not write a parser against the docs' shape.
- Steps carry **no `id`** despite the docs showing one.
- Speaker label format is **`spk:0`** (colon, zero-indexed).
- Offsets are duration strings (`"0s"`, `"0.400s"`) — parse to ms at the adapter
  boundary.
- Annotations additionally carry `start_index`/`end_index`, **character offsets
  into `text`**. Undocumented and useful: word→text mapping is exact, so
  highlighting a segment back to the transcript needs no re-tokenizing.
- No segments are returned; we build them from `word_info` runs (group on
  speaker change + gap threshold).
- `total_output_tokens` was **0** — transcription billed as input only, so the
  docs' blended per-minute estimate (which assumes 175 text tokens/min of
  output) overstates cost. 3 minutes of audio ≈ 138 tokens.

### Option names (confirmed)

| Feature | Field | Value |
|---|---|---|
| Cleanup mode | `mode` | `"smart"` (bare string) |
| Verbatim mode | `mode.type` | `"verbatim"` (object form) |
| Diarization | `mode.diarization_mode` | `"speaker"` |
| Word timestamps | `mode.timestamp_granularities` | `["word"]` |
| Custom vocab | `custom_vocabulary` | array, ≤1000 terms (~100 works best) |
| Language hints | `language_codes` | BCP-47; omit/empty for auto-detect |

### THE constraints that shape our design — [probe], tested combination by combination

| mode | vocab | diarization | timestamps | result |
|---|---|---|---|---|
| verbatim | ✗ | ✓ | ✓ | **200** |
| verbatim | ✓ | ✗ | ✗ | **200** |
| smart | ✓ | ✗ | ✗ | **200** |
| verbatim | ✓ | ✓ | ✗ | 400 `custom_vocabulary is incompatible with diarization.` |
| verbatim | ✓ | ✗ | ✓ | 400 `custom_vocabulary is incompatible with timestamps.` |
| smart | ✓ | ✓ | — | 400 `Unknown parameter 'diarization_mode'` |

Two of these are **documented nowhere**:

1. **`custom_vocabulary` is incompatible with diarization.**
2. **`custom_vocabulary` is incompatible with word timestamps.**

This directly contradicts AGENTS.md, which has `vocab` "sent with every
transcription request". It cannot be. The pass that produces speaker labels and
timings — the one the whole data model is built on, since `segment` needs
`speaker_label`, `start_ms`, `end_ms` — is exactly the pass that **cannot carry
custom vocabulary**. Custom vocab only buys us better spelling on a pass with no
structure attached.

So the real choice per meeting is: **structure (speakers + timings) OR custom
vocabulary spelling, never both.** Structure has to win — the citations, the
clickable recap, and the speaker rename feature all depend on it. Options for
vocab, none free:
- Drop custom vocab from the pipeline and fix domain terms in post (a find/replace
  pass over the transcript, or fold the term list into the recap prompt).
- Run a third vocab-only pass and diff it against the structured pass to correct
  terms. Costs another call and an alignment problem.

`smart` also stays mutually exclusive with diarization/timestamps as documented.
Since a structured pass must be `verbatim`, the readable transcript is a second
call regardless.

### Limits (confirmed)

- 1 hour of audio per request — **30 minutes** when diarization or word
  timestamps are on. Both are on for our verbatim pass, so **30 min is our real
  batch ceiling**; longer meetings must be chunked.
- Diarization: up to **8 speakers**, "3+ is experimental" — contradicts the
  3-speaker cap in the brief. Still surface a low-confidence warning above 3.
- 85+ languages, auto-detected, including mid-sentence code-switching.
- Audio: WAV, MP3, AIFF, AAC, OGG, FLAC, MPEG, M4A, L16, Opus, ALAW, MULAW, WebM.
- 20 MB inline request cap; above that upload via the Files API and pass `uri`.
- Audio is downsampled to 16 kbps mono; ~25–32 tokens per second of audio.

## Live path — Live API

```js
import { GoogleGenAI } from '@google/genai';
const session = await ai.live.connect({ model: 'gemini-3.5-transcribe-live', config });
```

- Input audio: raw 16-bit PCM, **16 kHz mono little-endian**, mime type
  `"audio/pcm;rate=16000"`, sent in ~100 ms chunks (1024–2048 frames).
- Config lives under `input_audio_transcription`: `language_codes`,
  `custom_vocabulary`, and `mode` — here spelled **`"VERBATIM"` (default) /
  `"SMART"`**, uppercase, unlike the batch path's lowercase. Keep both spellings
  in `config.ts` and do not share one constant.
- Events arrive on `server_content`:
  - `interim_input_transcription` — speculative partials while talking
  - `input_transcription` — finalized on pause/end
  That maps cleanly onto our `LiveSession` partial/final events.
- **No diarization and no word timestamps on the live path.** Live captions are
  unlabeled text; speaker labels for a live meeting would need a re-run of the
  recorded audio through the batch path afterwards.
- Sessions cap at **10 minutes** of continuous streaming. A 45-minute meeting
  needs session rotation. Resumption behavior: UNVERIFIED — docs don't say.

## Pricing (confirmed)

- `gemini-3.5-transcribe`: $2.00/1M input tokens (~$0.003/min audio),
  $12.00/1M output (~$0.002/min) → **~$0.005/min blended**.
- `gemini-3.5-transcribe-live`: $3.50/1M in (~$0.005/min), $21.00/1M out
  (~$0.004/min) → **~$0.009/min blended**.
- Free tier exists on both.
- A 1-hour meeting on the two-pass batch plan ≈ $0.60. Cheap enough that the
  two-pass design is not a cost problem.

## [probe] Does "smart" actually clean anything?

On our probe sample, **no**. Same audio, both modes:

- verbatim: `"Okay, so let's meet Tuesday, no, Wednesday at 4:00. ..."`
- smart:    `"Okay, so let's meet Tuesday, no, Wednesday at 4:00. ..."`

Byte-identical. The self-correction ("Tuesday, no, Wednesday") — the exact
behaviour the brief names as the headline feature — survived smart mode intact.

**This is not yet evidence that smart mode is broken.** The probe audio is macOS
`say` TTS: clean, no disfluencies, no crosstalk, no hesitation. Smart may well
need real speech artifacts to have anything to remove. But it does mean the
"Tuesday, no, Wednesday" cleanup in AGENTS.md is **unproven**, and the definition
of done depends on it. Settle it with a real recording before building on it.

Also worth noting: verbatim+timestamps rendered `"at four"` while
verbatim-alone and smart both rendered `"at 4:00"`. Number formatting is not
stable across modes, so the two-pass transcripts will not align token-for-token.

## Still unverified — the next probe

- Whether smart mode cleans real disfluent speech (blocking — see above).
- Whether `timestamp_granularities` accepts anything besides `"word"`.
- Whether diarization actually separates 2+ real voices (our sample was one
  speaker and correctly returned a single `spk:0`).
- Rate limits / quotas in preview; we made 5 calls with no 429 and no throttling.
- Whether long audio returns `status: "processing"` and needs polling. Our
  3-minute file came back `"completed"` synchronously in ~3.2s.
- Live session resumption after the 10-minute cap.
- Whether `service_tier: "standard"` distinguishes free from paid.

## Sources

- https://ai.google.dev/gemini-api/docs/models/gemini-3.5-transcribe
- https://ai.google.dev/gemini-api/docs/transcribe
- https://ai.google.dev/gemini-api/docs/live-api/live-transcribe
- https://ai.google.dev/gemini-api/docs/interactions/audio
- https://ai.google.dev/gemini-api/docs/pricing
