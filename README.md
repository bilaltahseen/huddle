<div align="center">

# Huddle

**Throw a messy meeting recording at it. Get a clean speaker-labeled transcript
and a recap of decisions and action items you'd actually send to someone.**

Every claim in the recap links back to the moment in the audio it came from.

<sub>
FastAPI · Python 3.12 · SQLite-backed background jobs · Vite + React · Gemini 3.5 Transcribe
</sub>

</div>

<br>

![Huddle — transcript and recap side by side](docs/images/huddle-meeting.png)

<br>

## What it does

Drop in a recording. Huddle transcribes it with speaker diarization and word-level
timestamps, then writes a structured recap over the finished transcript — summary,
decisions, action items, open questions.

The recap is not prose you have to take on faith. Every line carries citation chips;
clicking one seeks the player to the exact moment that claim came from, so notes are
checkable rather than plausible.

<table>
<tr>
<td width="50%" valign="top">

**Cited recap**

Decisions, action items with owner and due date, and open questions — each with
numbered chips that jump the audio. An unassigned action item stays unassigned;
inventing an owner is worse than leaving it blank.

</td>
<td width="50%" valign="top">

**Dark mode**

Design tokens for light and dark live in one stylesheet, following the system
documented in [`.superdesign/design-system.md`](.superdesign/design-system.md).

</td>
</tr>
<tr>
<td width="50%"><img src="docs/images/huddle-recap.png" alt="Recap panel showing action items and open questions with citation chips"></td>
<td width="50%"><img src="docs/images/huddle-meeting-dark.png" alt="Huddle in dark mode"></td>
</tr>
</table>

<sub>Screenshots show a public municipal council meeting (Municipality of Springfield,
special meeting of 10 January) — public proceedings, on the record.</sub>

## Status

Early, and honest about it:

| Piece | State |
|---|---|
| Provider API verified against a live key | ✅ probed — [`docs/provider-notes.md`](docs/provider-notes.md) |
| FastAPI backend — upload → transcript → recap | ✅ 41 tests, mypy `strict` clean |
| Library, transcript, and recap screens | ✅ wired to the real API |
| Design system | ✅ [`.superdesign/design-system.md`](.superdesign/design-system.md) |
| Live captions | ❌ not built |
| Long meetings (> 30 min) | ❌ chunking not built; the API refuses with a reason |

The full batch loop works end to end: drop a recording in, watch real job progress,
get a speaker-labeled transcript and a cited recap.

## Quick start

You need [uv](https://docs.astral.sh/uv/), Node 18+, and a
[Gemini API key](https://aistudio.google.com/apikey).

```bash
cp .env.example .env      # add your GEMINI_API_KEY
uv sync                   # Python deps
cd web && npm install && cd ..

./scripts/dev.sh start    # API on :8000, web on :5173
./scripts/dev.sh status   # what's running, and where
```

Open http://localhost:5173.

Both servers need to be up — the frontend proxies `/api` and `/ws` to port 8000.
Use `scripts/dev.sh` rather than launching `fastapi dev` or `npm run dev` by hand:
it runs each service in its own process group and records the PID, so stopping it
actually reaps the tree instead of orphaning whatever is holding the port.

```bash
./scripts/dev.sh logs     # tail both logs
./scripts/dev.sh restart  # or: restart api
./scripts/dev.sh stop
```

## Three constraints worth knowing up front

These came out of probing the real API, and they shape the whole design. Two of them
are documented nowhere in Google's docs. Full detail in
[`docs/provider-notes.md`](docs/provider-notes.md).

1. **Custom vocabulary is incompatible with both diarization and word timestamps.**
   The pass that produces speaker labels and timings is exactly the pass that can't
   carry custom vocab. Structure wins; vocab is handled in post.
2. **The readable pass and the structured pass are separate calls that don't align.**
   So there's no per-segment cleaned/verbatim toggle — the clean text is one blob in
   its own tab, with no speaker labels or timestamps.
3. **Live captions have no diarization.** Speaker labels for a live meeting require
   re-running the recording through the batch path afterwards.

Also: 30 minutes of audio per request with diarization on, and live sessions cap at
10 minutes of continuous streaming.

## Layout

```
api/
  app/main.py         app factory, lifespan, job runner start
  app/models.py       Pydantic models — the client/server contract
  app/config.py       every model ID, limit, and tunable
  app/jobs.py         background job runner (transcribe, recap)
  app/transcribe/     the only place that speaks Google's protocol
  app/recap/          prompt, schema, and the recap call
  tests/
web/
  src/screens/        library, meeting (transcript), recap panel
  src/api/            typed client + generated schema (do not hand-edit)
  src/index.css       design tokens, light + dark
scripts/
  dev.sh              start/stop/inspect the dev servers
  probe-transcribe.mjs  one-off provider diagnostic
docs/
  provider-notes.md   verified API behavior — read before writing provider code
fixtures/audio/       test recordings (git-ignored; see its README)
AGENTS.md             full spec, architecture, conventions
```

## Commands

### Backend

```bash
uv sync                                  # install/refresh the venv
uv run pytest                            # tests
uv run mypy api                          # type check (strict)
uv run ruff check . && uv run ruff format --check .
```

### Frontend

```bash
cd web
npm run build       # typecheck + production build
npm run typecheck   # tsc --noEmit
npm run gen:api     # regenerate the API types (server must be running)
```

### Regenerating the client contract

`web/src/api/schema.d.ts` is generated from the API's OpenAPI schema. **Any change
to `api/app/models.py` means regenerating it in the same commit** — otherwise the
browser breaks at runtime with no type error to warn you.

### Provider probe

A throwaway diagnostic that hits the real API and writes raw responses to
`docs/probe-output/`. Use it to settle questions the docs don't answer — the
"Still unverified" list in [`docs/provider-notes.md`](docs/provider-notes.md) is
the queue.

```bash
node scripts/probe-transcribe.mjs                      # uses fixtures/audio/probe.wav
node scripts/probe-transcribe.mjs path/to/audio.m4a
```

Reads `GEMINI_API_KEY` from `.env`. Costs real tokens (~$0.005/min of audio).

## Environment

Copy `.env.example` to `.env` and fill it in. `.env` is git-ignored.

```
GEMINI_API_KEY=...      # https://aistudio.google.com/apikey
PORT=8000               # backend port
MAX_CONCURRENT_JOBS=2   # how many transcribe/recap jobs run at once
```

The key goes in the `x-goog-api-key` header and is **server-side only**. The browser
never holds it and never calls Google directly, including for live captions.

## Privacy

Meeting audio is other people's voices, and the repo is built around that:

- Recordings and the SQLite database that holds their transcripts are git-ignored
  (`fixtures/audio/`, `data/`).
- Raw provider responses (`docs/probe-output/`) and dev-server logs (`.dev/`) are
  git-ignored too — both can carry transcript text.
- Transcript text is never logged at info level.
- Nothing is sent anywhere except the transcription provider.

## License

All rights reserved. This code is published for reading; it carries no license
granting use, modification, or redistribution.
