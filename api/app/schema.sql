-- Six tables, no ORM, no migrations story yet.
-- Timestamps are integer milliseconds; created_at/updated_at are ISO-8601 text.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meeting (
    id           TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    -- Filled after transcription from the last segment's end_ms. We do not
    -- probe the audio file locally.
    duration_ms  INTEGER,
    source       TEXT NOT NULL CHECK (source IN ('upload', 'live', 'paste')),
    status       TEXT NOT NULL CHECK (status IN ('pending', 'transcribing', 'ready', 'failed')),
    -- The whole-meeting smart-pass blob. Nullable, and deliberately not split
    -- per segment: the two passes do not align. See AGENTS.md.
    clean_text   TEXT,
    audio_path   TEXT,
    audio_mime   TEXT,
    -- The raw provider response, kept during development: when the parse turns
    -- out to be wrong this is the only way to see what actually came back.
    -- Contains transcript text, so it dies with the meeting row.
    raw_response TEXT
);

CREATE TABLE IF NOT EXISTS segment (
    id            TEXT PRIMARY KEY,
    meeting_id    TEXT NOT NULL REFERENCES meeting(id) ON DELETE CASCADE,
    -- 0 for meetings under the 30-minute ceiling; above it, the chunk this
    -- segment was transcribed in, so a bad cross-chunk speaker mapping stays
    -- traceable instead of being baked into the labels.
    chunk_index   INTEGER NOT NULL DEFAULT 0,
    idx           INTEGER NOT NULL,
    speaker_label TEXT NOT NULL,
    start_ms      INTEGER NOT NULL,
    end_ms        INTEGER NOT NULL,
    text          TEXT NOT NULL,
    -- Character offsets relative to this segment's own text, rebased at the
    -- adapter boundary from the provider's whole-pass offsets.
    char_start    INTEGER NOT NULL,
    char_end      INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS segment_meeting_idx ON segment(meeting_id, idx);

CREATE TABLE IF NOT EXISTS speaker (
    meeting_id   TEXT NOT NULL REFERENCES meeting(id) ON DELETE CASCADE,
    label        TEXT NOT NULL,
    display_name TEXT,
    PRIMARY KEY (meeting_id, label)
);

CREATE TABLE IF NOT EXISTS recap (
    meeting_id     TEXT PRIMARY KEY REFERENCES meeting(id) ON DELETE CASCADE,
    model          TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    json           TEXT NOT NULL,
    prompt_version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job (
    id         TEXT PRIMARY KEY,
    meeting_id TEXT NOT NULL REFERENCES meeting(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL CHECK (kind IN ('transcribe', 'recap')),
    status     TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'failed')),
    stage      TEXT,
    progress   INTEGER NOT NULL DEFAULT 0,
    -- A terminal failure always carries a reason. "Failed" with no error is not
    -- an acceptable state.
    error      TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS job_status_idx ON job(status, created_at);

CREATE TABLE IF NOT EXISTS vocab (
    term       TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
