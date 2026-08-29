"""Errors that reach the user say what failed and what to do about it.

An empty transcript and a failed request must never look the same, so nothing in
this app swallows a provider error into an empty result.
"""

from __future__ import annotations


class HuddleError(Exception):
    """Base for errors with a message intended for a person, not a log."""

    status_code = 500

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class UnsupportedAudioError(HuddleError):
    """The file cannot be transcribed and converting it is the user's move."""

    status_code = 415


class AudioTooLongError(HuddleError):
    status_code = 413


class NotFoundError(HuddleError):
    status_code = 404


class ProviderError(HuddleError):
    """The transcription provider failed.

    `retryable` distinguishes "try again in a minute" (rate limit, transient 5xx)
    from "this request will never work" (bad audio, an invalid option
    combination), because the advice we give the user differs completely.
    """

    status_code = 502

    def __init__(self, message: str, *, detail: str | None = None, retryable: bool = False) -> None:
        super().__init__(message, detail=detail)
        self.retryable = retryable
