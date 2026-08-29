# Huddle — Meeting Copilot

Throw a messy recording at it, get a clean speaker-labeled transcript and a recap
(decisions + action items) you would actually send to a colleague.

This file is the spec and the house rules; keep it current as the code lands.

Built so far: the batch path end to end — upload, transcription with diarization
and word timestamps, and a cited recap, behind a React UI. Live captions and the
>30-minute chunking path are not built. See the status table in `README.md`.

## Product shape

Three surfaces, in build order:

1. **Upload / paste** — drop an audio file (or paste an existing transcript), get
   a cleaned, speaker-labeled transcript.
2. **Recap** — decisions, action items (owner + due date when stated), open
   questions, and a short summary, each citing transcript timestamps.
3. **Live captions** (stretch) — record in-browser, captions stream in as you
   talk, then the same recap runs on the finished session.

### Definition of done

A 10-minute recording with crosstalk, filler, and at least one self-correction
produces notes that need no manual editing before sending. Test against
`fixtures/audio/` (see Fixtures). If you have to hand-fix the output, it is not done.

## The transcription provider — read this first

The provider is **Google Gemini 3.5 Transcribe**, released 2026-08-26:

- `gemini-3.5-transcribe` — batch/file transcription
- `gemini-3.5-transcribe-live` — streaming session API

Advertised capabilities we depend on: self-correction cleanup ("Tuesday, no,
Wednesday" → "Wednesday"), disfluency removal, diarization for **up to 3
speakers**, and a custom vocabulary list.

**These are now verified** against the official docs and a live probe on our own
key (2026-08-29). The findings, the raw responses, and the things that turned out
to be undocumented live in `docs/provider-notes.md` — **read it before writing
provider code.** Several documented response fields do not exist; the probe
outranks the docs. Re-probe rather than trusting either when they disagree.

Rules that follow:

- All provider calls live behind `api/app/transcribe/` and nothing else imports
  the Google client. The rest of the app talks to our own Pydantic models.
- Model IDs and tunables live in `api/app/config.py` only. No string literals for
  model names anywhere else. Note the batch path spells modes lowercase
  (`"smart"` / `"verbatim"`) and the live path uppercase (`"SMART"` /
  `"VERBATIM"`) — two constants, never one shared.
- The adapter exposes `async def transcribe_file(audio, opts) -> Transcript` and
  `async def live_session(opts)` (an async generator of partial/final events).
- **If the provider client is synchronous, wrap it in `asyncio.to_thread`.** A
  blocking SDK call inside an async handler stalls the whole event loop — every
  other request, including the live WebSocket, freezes behind it.
- Parse at the adapter boundary: offsets arrive as duration strings (`"0.400s"`)
  and must become int ms; speaker labels arrive as `spk:0` and must become our
  own labels. Nothing downstream sees a provider-shaped value.
- **Rebase the character offsets.** `start_index`/`end_index` on each annotation
  index into the *whole pass text* for that request, not into any one segment.
  The moment we split that text into segments those offsets dangle, because we
  do not store the full pass text as a column. Convert them to segment-relative
  at parse time, in the same place the timings become ms.

### The constraint that shapes everything

`custom_vocabulary` is **incompatible with both diarization and word timestamps**
(probe-confirmed, documented nowhere). The pass that produces speaker labels and
timings is exactly the pass that cannot carry custom vocabulary. `smart` mode is
likewise exclusive with diarization.

So per meeting the choice is **structure or vocabulary spelling, never both**,
and structure wins — citations, click-to-seek, and speaker renaming all depend on
it. Custom vocab is therefore **not sent on every request**, contrary to what
this file said before probing. Handle domain terms in post (a correction pass
over the transcript, or fold the term list into the recap prompt).

### Two passes, and they do not align

A structured pass (`verbatim` + diarization + word timestamps) gives speakers and
timings. A readable pass (`smart`) gives cleaned prose with **no segments, no
speakers, no timestamps**. They are separate calls over the same audio and their
text does not align token-for-token — the probe saw `"at four"` in one and
`"at 4:00"` in the other.

Consequences, which are not negotiable:

- There is **no per-segment cleaned/verbatim toggle.** The clean text is one
  blob for the whole meeting, not a parallel field on each segment.
- **The structured verbatim transcript is the primary view** — speaker labels,
  timestamps, click-to-seek, and recap citations all hang off it. The clean read
  is a separate read-only tab.
- Recap citations resolve against structured segments only. Never cite into the
  clean text; the offsets are meaningless there.

Whether `smart` mode cleans anything is **still unproven** — on the probe sample
it was byte-identical to verbatim, self-correction intact. The sample was TTS
with no real disfluencies. Settle it with a real recording before building the
second pass at all; if it earns nothing, drop it and let the recap do the
cleaning.

Diarization goes up to **8 speakers** ("3+ experimental"), not the 3 the brief
claimed. Above 3, show a low-confidence warning rather than presenting the labels
as reliable. Let the user rename `Speaker 1` → a real name once, applied across
the transcript.

### Long meetings: split, stitch, and the speaker problem

The structured pass caps at **30 minutes of audio per request** (the limit that
applies whenever diarization or word timestamps are on, which for us is always).
Anything longer is split before transcription and stitched after.

Splitting is the easy half. The hard half is that **speaker labels are scoped to
a single request**: `spk:0` in chunk 1 and `spk:0` in chunk 2 are not the same
person, and the provider offers nothing to connect them. Stitching timings
without remapping speakers produces a transcript that looks right and attributes
half the meeting to the wrong people — the worst failure mode this app has,
because nothing about the output signals it.

The procedure:

- Cut at a **silence boundary near 25 minutes**, not a hard 30, so a chunk never
  splits a word. `ffmpeg silencedetect` finds the seam — **this feature is what
  introduces ffmpeg as a system prerequisite**, and nothing before it needs any
  server-side media tooling. Add it to setup in the same change, not before.
- Overlap consecutive chunks by **~30 seconds**. The overlap is what makes
  speaker mapping possible; without it there is no shared evidence.
- Rebase each chunk's timings by its start offset onto the full-meeting timeline.
- **Map speakers across the seam using the overlap**: the same words are
  transcribed in both chunks, so whoever said them in chunk N is whoever said
  them in chunk N-1. Build the label mapping from that, then rewrite chunk N's
  labels.
- De-duplicate the overlap once mapping is done — keep the earlier chunk's copy
  and drop the later one, cutting at a silence inside the overlap.
- **When the mapping is ambiguous, do not guess.** Keep the chunks' labels
  distinct, mark the boundary, and let the user merge them through the speaker
  rename UI that already exists. A visible "these might be the same person" beats
  a confident wrong answer.

`segment` therefore carries `chunk_index`, so a boundary is inspectable and a bad
mapping can be traced rather than being baked irreversibly into the labels.

## Architecture

```
api/                    Python 3.12 + FastAPI (async)
  app/
    main.py             app factory, router registration
    config.py           model IDs, limits, tunables (pydantic-settings)
    db.py               aiosqlite access
    schema.sql          table definitions
    models.py           Pydantic models — the client/server contract
    transcribe/         the ONLY place the Google client is imported
    recap/              prompt + structured-output schema + parsing
    jobs.py             background job runner
    routes/             upload, meetings, recap, live (WebSocket)
  tests/
web/                    Vite + React + TypeScript
  src/routes/           upload, transcript view, recap, live
  src/api/              generated client — see Contract below
fixtures/audio/         test recordings (git-ignored, see below)
docs/                   provider-notes.md and friends
```

**The API key is server-side, always.** The browser never holds it and never
calls Google directly — including for live captions. Mic audio goes to our
FastAPI WebSocket at `/ws/live`, the server holds the provider session and relays
segments back. Anything else leaks the key to every visitor.

Live has hard limits that shape the UI: **no diarization and no word timestamps**
(captions are unlabeled text — the live screen cannot show the speaker chips the
batch view has), input must be 16 kHz mono 16-bit PCM in ~100 ms chunks, and a
session caps at **10 minutes** of continuous streaming.

**The browser produces that PCM, not the server.** An AudioWorklet gives raw
Float32 from the mic; downsampling to 16 kHz and packing to Int16 is a short
piece of client code. The server relays those bytes to the provider untouched.
The alternative — shipping compressed audio and converting server-side — means
an ffmpeg subprocess per concurrent session for no gain. The key stays
server-side either way, which is the only thing that actually matters here. Speaker labels for a live
meeting require re-running the recording through the batch path afterwards —
treat that as the real flow, not an afterthought.

Any meeting longer than ten minutes therefore needs **session rotation**, and the
naive version drops audio at every seam. Open the next session *before* closing
the current one, keep buffering mic chunks through the swap, and feed the buffer
to the new session once it is live — never let a chunk go nowhere because no
session was open to take it. Rotate on a timer with margin (~9 minutes), not on
the provider's error. Expect a caption seam regardless: an utterance spanning the
boundary loses the first session's interim state.

Whether a session can be resumed rather than replaced is **unverified** — the
docs say nothing (see the queue in `docs/provider-notes.md`). Probe it before
building live; if resumption exists it is strictly better than rotation, and if
it does not, rotation is the whole design.

### The client/server contract

Pydantic models in `api/app/models.py` are the single definition. The TypeScript
types are **generated** from FastAPI's OpenAPI schema (`openapi-typescript`) into
`web/src/api/` — never hand-written. Hand-maintained duplicate types across two
languages drift within a week, and the drift shows up as a runtime bug in the
browser rather than a type error.

Regenerating is part of any change to `models.py`, in the same commit.

### Background jobs

Transcribing ten minutes of audio takes far longer than an HTTP request should.
Upload returns a job, not a transcript.

- `POST /meetings` accepts the audio, writes a `job` row, returns `202` with a
  job id. It does not block on transcription.
- An asyncio worker started in the app lifespan picks up queued jobs. Concurrency
  is bounded by a semaphore in `config.py` — unbounded parallel transcription
  burns quota and money fast.
- **Do not use FastAPI `BackgroundTasks` for this.** It runs in-process with no
  status, no retry, and no record after a restart. Users need to see progress on
  a multi-minute operation, and a server restart must not silently lose work.
- Job state lives in SQLite so it survives a restart. On startup, any job left in
  `running` is either resumed or marked `failed` with a reason — never left
  stuck in `running` forever.
- Progress reaches the client via `GET /jobs/{id}` polling, or SSE if polling
  feels bad. Either is fine; pick one and use it everywhere.
- Jobs carry real failure text. "Failed" with no reason is not an acceptable
  terminal state.

Redis, Celery, and arq are all out of scope until a single asyncio worker
demonstrably is not enough. Say so before adding one.

### Data model

Meetings own segments; recaps reference segments by id so every claim is
clickable back to the audio.

- `meeting` — id, title, created_at, duration_ms (filled after transcription
  from the last segment's `end_ms` — we do not probe the file locally),
  source (upload|live|paste),
  status, `clean_text` (the whole-meeting smart-pass blob, nullable — it has no
  segment structure and cannot be split into one)
- `segment` — id, meeting_id, chunk_index, speaker_label, start_ms, end_ms,
  text (verbatim), char_start, char_end — character offsets **relative to this
  segment's own text**, rebased at the adapter boundary from the provider's
  whole-pass offsets (undocumented but exact, so highlighting needs no
  re-tokenizing). `chunk_index` is 0 for meetings under the 30-minute ceiling;
  above it, see Long meetings.
- `speaker` — meeting_id, label, display_name (user-supplied rename)
- `recap` — meeting_id, model, created_at, json (the structured output), prompt_version
- `job` — id, meeting_id, kind (transcribe|recap), status, progress, error, timestamps
- `vocab` — user's custom vocabulary terms. **Not sent on the structured pass** —
  see the constraint above. Used for post-hoc correction and recap priming.

Store timestamps in milliseconds, integers. Store the raw provider response blob
alongside the parsed segments during development — you will want it when the
parse turns out to be wrong.

SQLite through `aiosqlite` with plain SQL in `db.py`; no ORM. Six tables and no
migrations story yet do not justify one. Revisit if the schema starts churning.

### Recap generation

Recap is a separate model call over the transcript, not part of transcription,
and runs as its own job kind. **Built and wired** — a finished transcription
queues its own recap job automatically. Model: `MODEL_RECAP` in `config.py`
(`gemini-3.5-flash`, verified 2026-08-29 to honour `responseJsonSchema`).

- Request **structured JSON output** validated against Pydantic models in
  `api/app/recap/schema.py`. Do not parse prose.
- Shape: `summary`, `decisions[]`, `action_items[]` (text, owner, due, segment_ids),
  `open_questions[]`. Every item carries `segment_ids` for citation.
- Owner and due date are **nullable**. An unassigned action item is a real and
  common outcome; inventing an owner is worse than leaving it blank.
- The prompt must forbid inference beyond the transcript. "Someone will follow up"
  is not an action item with an owner.
- Version the prompt (`prompt_version`) and store it on the recap row, so output
  changes are traceable.
- Citations are validated against the real segment ids before a recap is stored.
  An item left with no real citation is dropped: presenting an uncitable claim as
  sourced is worse than omitting it.
- A failed recap must never mark the meeting failed. The transcript is still
  good, and failing the meeting would hide it from the user entirely.
- Long meetings: chunk by speaker turns with overlap, recap per chunk, then merge —
  do not silently truncate. Not built: above `RECAP_MAX_SEGMENTS` the recap
  fails with a reason rather than summarising only the first third.
- Transcription has its own ceiling of 30 minutes per request, handled
  separately — see Long meetings: split, stitch, and the speaker problem. By the
  time the recap runs it reads one continuous meeting and does not care where
  the chunk seams were.

## Frontend

Vite + React + TypeScript in `web/`. Types are generated from the API's OpenAPI
schema — never hand-written (see The client/server contract).

Screens, in build order: **upload → transcript → recap**, then live.

### Transcript view — decided 2026-08-29

The **structured verbatim transcript is the default view**: speaker-labeled,
timestamped, click a line to seek the audio. The smart-pass clean text is a
separate **"Clean read"** tab — plain prose, no labels, no seeking, and the UI
must not imply otherwise. This follows from the two passes not aligning; see
Two passes, and they do not align.

What the UI has to be honest about, rather than papering over:

- Above 3 speakers, diarization is experimental — say so inline, near the labels.
- Live captions have no speaker labels at all. Don't render empty speaker chips
  or a disabled toggle that suggests the feature exists there; say what the live
  view is, and offer the batch re-run that does produce labels.
- Custom vocabulary cannot apply to the pass that produces the transcript
  structure. If we ship a vocab setting, its copy must not promise it improves
  the speaker-labeled transcript.
- Transcription is a job, not a request. Progress is real state from
  `GET /jobs/{id}`, never a spinner that lies about what is happening. A failed
  job shows its reason.

Design guidance for any new UI work lives in the `frontend-design` skill
(`~/.claude/plugins/cache/claude-plugins-official/frontend-design/*/skills/frontend-design/SKILL.md`).
Read it before designing screens.

### Design canvas (superdesign)

Screens are drafted on a superdesign canvas before they are built. The CLI needs
a login and drafting spends credits, so it is not part of any automated flow.

```bash
npx --yes @superdesign/cli@latest                    # preflight + auth status
npx --yes @superdesign/cli@latest login              # interactive, needs a browser
npx --yes @superdesign/cli@latest fetch-design-nodes --project-id <id>
npx --yes @superdesign/cli@latest get-design --draft-id <id>
npx --yes @superdesign/cli@latest iterate-design-draft \
  --draft-id <id> --context-file .superdesign/design-system.md \
  -p "<direction>" --mode replace
```

**Always pass `--context-file .superdesign/design-system.md`.** Without it the
design agent invents fonts and colors; with it, fidelity was exact.

The project canvas URL and the current draft IDs are workspace-specific — keep
them in your own notes rather than in the repo. Extracted third-party design
references live under `.superdesign/website/`, which is git-ignored.

## Commands

Python deps and venv are managed with **uv**.

```bash
uv sync                                  # install/refresh the venv
uv run pytest                            # tests
uv run ruff check . && uv run ruff format --check .
uv run mypy api                          # type check

cd web && npm run gen:api                # regenerate TS types from OpenAPI
cd web && npm run build
```

### Running the dev servers

Both servers are started and stopped **only** through `scripts/dev.sh` — never
`uv run fastapi dev` or `npm run dev` directly, and never as a backgrounded
shell command:

```bash
./scripts/dev.sh status            # what is up, on which port — check this first
./scripts/dev.sh start [api|web]   # default: both. API on :8000, client on :5173
./scripts/dev.sh stop  [api|web]
./scripts/dev.sh restart [api|web]
./scripts/dev.sh logs  [api|web] [n]
```

The reason is that a server started ad hoc outlives the session that started
it. `uv run` and `npm run` are wrappers: killing the wrapper leaves the uvicorn
reload child or the vite node process still holding the port, and nothing
records that it exists. `dev.sh` runs each service in its own process group and
writes its pid to `.dev/<svc>.pid`, so `stop` can signal the whole tree and
`status` is answerable by anyone — from a plain terminal, without asking the
agent what it thinks it started.

A `SessionEnd` hook in `.claude/settings.json` runs `./scripts/dev.sh stop`, so
servers do not survive a Claude Code session. That hook does not fire if the CLI
is SIGKILLed, which is why `start` re-checks for a stale pid file rather than
trusting it.

`.dev/` (pid files and logs) is git-ignored. Ports come from `PORT` in `.env`
and `WEB_PORT`; both can be overridden per-invocation for a one-off.

Keep these names stable; they are what agents and CI reach for. If you add a
script, add it here in the same commit.

Environment (`.env`, never committed — `.env.example` is the checked-in
template). The key header is `x-goog-api-key`:

```
GEMINI_API_KEY=
PORT=8000
MAX_CONCURRENT_JOBS=2
```

Config is read once through pydantic-settings in `config.py`. No `os.environ`
lookups scattered through the code.

## Fixtures and testing

- Provider calls are mocked in tests. Record real responses into
  `fixtures/responses/*.json` once, then replay. No test hits the network or
  spends tokens.
- `pytest` with `pytest-asyncio`; use `httpx.AsyncClient` against the app for
  route tests. Each test gets its own temp SQLite file.
- `fixtures/audio/` holds real recordings and is git-ignored — meeting audio is
  other people's voices and does not belong in a repo. Keep a
  `fixtures/audio/README.md` describing what each file should exercise
  (crosstalk, a self-correction, an unassigned action item, a >3-speaker call).
- Test the parts that actually break: segment merging, chunk-and-merge recap,
  job state transitions including crash recovery, speaker rename propagation,
  schema validation of recap output. Do not write tests that assert the model
  said a particular sentence.
- Judge quality by reading the output against a fixture, not by test count.

## Conventions

- Python 3.12, full type hints, `mypy` clean. Pydantic models are the contract —
  no untyped dicts crossing a module boundary.
- `async def` all the way down for I/O. Any blocking call (a sync SDK client,
  file reads, a subprocess) goes through `asyncio.to_thread` — never inline in a
  handler.
- Errors surface to the user with what failed and what to do (retry, shorten,
  convert format). Never swallow an error into an empty transcript — an empty
  result and a failed request must look different.
- Transcription is slow. Every long operation reports progress; no silent
  spinners on a 10-minute file.
- **We do not process audio. The uploaded file goes to the provider untouched.**
  The accepted list (WAV, MP3, AIFF, AAC, OGG, FLAC, MPEG, M4A, L16, Opus, ALAW,
  MULAW, WebM) covers everything a user is likely to have, so there is nothing to
  convert and no reason for ffmpeg or any other media tooling on the server.
- Validate the format at the edge and **reject with a clear message rather than
  failing deep in the pipeline**. Two rejections are expected and need real copy,
  not a generic error:
  - **Video files.** The endpoint is audio-only — no `video/mp4`, no
    `video/quicktime` — so a Zoom or Teams recording is rejected asking for the
    audio track. This is the most likely thing a real user drops on us, so the
    message must say exactly what to do, not just "unsupported format".
  - **Audio over 30 minutes**, until long meetings are built. Let the provider's
    own limit be the check; do not add local probing to pre-empt it.
- Keep React components dumb; fetching and transformation live in hooks or on
  the server.

## Privacy

Meeting audio is sensitive by default. Do not add analytics on transcript
content, do not log transcript text at info level, and do not send recordings
anywhere except the transcription provider. Deleting a meeting deletes its audio,
segments, jobs, and recap. If you add sharing, make it explicit and off by default.

## Working agreements

- Do not add a dependency where twenty lines will do — this is a small app.
- If the provider's real behavior contradicts this file, fix this file in the
  same change.
- Ask before adding auth, a hosted database, a task queue broker, or a deploy
  target. None of that is in scope until the core loop is good.
