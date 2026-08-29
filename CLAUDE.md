# CLAUDE.md

The project spec, architecture, commands, and conventions live in @AGENTS.md.
Read that first — it is the source of truth. Everything below is Claude
Code–specific and additive; when the two disagree, AGENTS.md wins, and the fix
is to update AGENTS.md rather than to duplicate it here.

Shape in one line: **FastAPI (async, Python 3.12) backend with SQLite-backed
background jobs, Vite + React frontend, Gemini 3.5 Transcribe behind one adapter.**

## Before touching provider code

The Gemini 3.5 Transcribe API has been **probed on our own key** and the results
are in `docs/provider-notes.md` (raw responses in `docs/probe-output/`). Read it
first. It is more reliable than both your training data and Google's docs —
several documented fields do not exist in real responses, and two hard
constraints are documented nowhere.

Do not re-derive what is already recorded there. Do add to it, with the date,
when you verify something new — the "Still unverified" list at the bottom is the
queue, and the top item (whether `smart` mode cleans real disfluent speech)
blocks the definition of done.

Check specifically whether the client is sync or async. If it is sync, it must
be called through `asyncio.to_thread`; a blocking call in a handler stalls the
event loop and freezes every other request, live captions included.

## Verifying your work

Transcription quality is not visible from a green test run. Before claiming a
feature works end to end, run it against a real file in `fixtures/audio/` and
read the output. The bar in AGENTS.md is "notes you would send to someone" —
that is a judgment you make by reading, not by asserting.

Before you call a change done: `uv run mypy api`, `uv run ruff check .`,
`uv run pytest`.

Start the app only with `./scripts/dev.sh start` — see "Running the dev servers"
in AGENTS.md. Never `uv run fastapi dev` or `npm run dev` directly, and never
with `run_in_background`; both leave a process holding the port that no one can
see. Run `./scripts/dev.sh status` before starting, so you do not launch a
second copy behind a server that is already up, and read
`./scripts/dev.sh logs` instead. When you report that a change works, paste the
actual `./scripts/dev.sh status` output — that line, not a claim, is what tells
me the URL and whether it is really running.

## Scope

Build in the order AGENTS.md lists: batch transcript, then recap, then live
captions. Live captions are the stretch goal — do not start the WebSocket relay
while the batch path still produces transcripts anyone would need to fix by hand.

Ask before: adding auth, swapping the stack, adding Redis or a task queue broker,
adding a hosted service, or committing anything to git.

## Files that need care

- `api/app/models.py` — the client/server contract. Changing it means
  regenerating the TS types (`cd web && npm run gen:api`) in the same commit,
  or the browser breaks at runtime with no type error to warn you.
- `api/app/config.py` — the only home for model IDs, limits, and job concurrency.
- `api/app/jobs.py` — job state must survive a restart. No job left stuck in
  `running`, no terminal failure without a reason string.
- `api/app/recap/schema.py` and its prompt — bump `prompt_version` when the
  prompt changes, so stored recaps stay traceable.
- `fixtures/audio/` — git-ignored real recordings. Never commit audio, and never
  paste transcript content into a commit message, an issue, or anywhere outside
  this machine.
