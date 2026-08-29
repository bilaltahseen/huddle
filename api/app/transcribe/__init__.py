"""The only place the transcription provider is reached.

Nothing outside this package imports a provider client or sees a provider-shaped
value. The rest of the app talks to our own models.
"""

from api.app.transcribe.batch import (
    TranscribeOptions,
    TranscriptionResult,
    transcribe_clean,
    transcribe_file,
)

__all__ = ["TranscribeOptions", "TranscriptionResult", "transcribe_clean", "transcribe_file"]
