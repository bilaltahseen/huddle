# Test recordings

Audio files here are git-ignored — they are other people's voices. This README is
the only tracked file in the directory.

Keep recordings that exercise the things that actually break:

- `probe.wav` — macOS `say` TTS, one speaker. Cheap reachability check. **Too
  clean to prove anything about cleanup** — it has no disfluencies, which is why
  smart mode came back byte-identical to verbatim.
- **A real disfluent recording** — filler words, hesitation, at least one
  self-correction. Needed to settle the top open question in
  `docs/provider-notes.md`: does smart mode clean real speech? The definition of
  done depends on the answer.
- **Crosstalk, 2–3 speakers** — proves diarization separates real voices.
- **More than 3 speakers** — exercises the experimental-diarization warning.
- **Over 30 minutes** — exercises chunking, since that's the per-request ceiling
  with diarization on.
