"""Every model ID, limit, and tunable in the app. Nothing else hardcodes these.

Read once through pydantic-settings; no `os.environ` lookups elsewhere.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# --- Provider constants ----------------------------------------------------
# Verified against a live probe on 2026-08-29; see docs/provider-notes.md.

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"

MODEL_TRANSCRIBE_BATCH = "gemini-3.5-transcribe"
MODEL_TRANSCRIBE_LIVE = "gemini-3.5-transcribe-live"

# Recap is a separate call over the finished transcript, not part of
# transcription. Verified 2026-08-29 that this model honours `responseJsonSchema`
# and returns valid JSON with correct citations. It is a thinking model, so
# billed output includes `thoughtsTokenCount` — roughly 6x the visible response
# on a short transcript.
MODEL_RECAP = "gemini-3.5-flash"

# The batch path spells modes lowercase and the live path uppercase. These are
# deliberately two separate constants: sharing one and upper()-ing it at the call
# site is exactly the bug that would silently degrade a live session.
BATCH_MODE_VERBATIM = "verbatim"
BATCH_MODE_SMART = "smart"
LIVE_MODE_VERBATIM = "VERBATIM"
LIVE_MODE_SMART = "SMART"

DIARIZATION_SPEAKER = "speaker"
TIMESTAMP_GRANULARITY_WORD = "word"

# Audio-only; the endpoint rejects video containers. Keyed by file extension
# because browsers report .m4a inconsistently and the extension is what the user
# actually sees.
ACCEPTED_AUDIO_TYPES: dict[str, str] = {
    ".wav": "audio/wav",
    ".mp3": "audio/mp3",
    ".aiff": "audio/aiff",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".mpeg": "audio/mpeg",
    ".mpga": "audio/mpeg",
    ".m4a": "audio/m4a",
    ".opus": "audio/opus",
    ".webm": "audio/webm",
}

# Extensions we reject with specific copy rather than a generic "unsupported".
# A meeting recording from Zoom/Teams/Meet is a video container, and telling the
# user to export the audio track is far more useful than listing MIME types.
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".avi", ".wmv"})

# The structured pass (diarization + word timestamps) caps at 30 minutes of
# audio per request. Longer meetings need the split-and-stitch path, which is
# not built yet — see "Long meetings" in AGENTS.md.
MAX_AUDIO_SECONDS = 30 * 60

# Word-level annotations are grouped into segments on a speaker change or a
# pause longer than this. Tuned by reading real output, not by theory.
SEGMENT_GAP_MS = 800

# Segments sent to the recap in one call. Beyond this the transcript is chunked,
# recapped per chunk and merged; truncating instead would silently drop whatever
# was decided in the last third of the meeting.
RECAP_MAX_SEGMENTS = 400


class Settings(BaseSettings):
    """Runtime configuration, read once from the environment and `.env`."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str
    port: int = 8000
    max_concurrent_jobs: int = 2

    db_path: Path = Path("data/huddle.db")
    audio_dir: Path = Path("data/audio")

    # How long a provider call may run before we give up and fail the job with a
    # reason. Transcription of a 30-minute file is slow; this is not a tight HTTP
    # timeout and should not be set like one.
    provider_timeout_seconds: float = 600.0

    # Vite dev server, for CORS in development.
    cors_origins: list[str] = ["http://localhost:5173"]


@lru_cache
def get_settings() -> Settings:
    """Cached so the env is read once per process."""
    return Settings()  # type: ignore[call-arg]
