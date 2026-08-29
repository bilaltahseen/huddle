"""HTTP access to the Gemini API. The only module that speaks Google's protocol.

We call the REST endpoints directly with httpx rather than through the
`google-genai` SDK, for two reasons recorded during the probe:

1. The published response schema is wrong — there is no `output_text` field and
   speaker labels are `spk:0`, not `spk_1`. An SDK whose models were generated
   from those docs would misparse real responses, and we would be debugging the
   SDK instead of our own code.
2. httpx is natively async, so there is no sync client to wrap in
   `asyncio.to_thread` and no risk of a blocking call stalling the event loop.

If the live path later needs the SDK for its WebSocket protocol, that is a local
decision inside `live.py` — it does not change the batch path.
"""

from __future__ import annotations

from typing import Any

import httpx

from api.app.config import GEMINI_BASE_URL, get_settings
from api.app.errors import ProviderError


def _explain(status: int, body: str) -> tuple[str, bool]:
    """Map a provider failure onto advice, and say whether retrying can help."""
    if status == 429:
        return ("Transcription is rate limited right now. Try again in a few minutes.", True)
    if status in (500, 502, 503, 504):
        return ("The transcription service is temporarily unavailable. Try again.", True)
    if status == 403:
        return ("This API key is not permitted to use the transcription model.", False)
    if status == 404:
        return ("The transcription model was not found — check the model ID in config.", False)
    if status == 400:
        # Includes the two undocumented incompatibilities (custom_vocabulary with
        # diarization or timestamps). Those are our bug, not the user's, so the
        # body goes into the detail where a developer will see it.
        return ("The transcription request was rejected as invalid.", False)
    return (f"Transcription failed with an unexpected error (HTTP {status}).", False)


class GeminiClient:
    """Thin async wrapper: auth, timeouts, and errors that carry advice."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        settings = get_settings()
        self._settings = settings
        self.base_url = GEMINI_BASE_URL
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=settings.provider_timeout_seconds)

    async def __aenter__(self) -> GeminiClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @property
    def headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self._settings.gemini_api_key}

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: Any = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        """Perform a request, raising ProviderError with advice on failure."""
        try:
            response = await self._client.request(
                method,
                url,
                headers={**self.headers, **(headers or {})},
                json=json,
                content=content,
            )
        except httpx.TimeoutException as exc:
            raise ProviderError(
                "Transcription timed out. Try a shorter recording.",
                detail=str(exc),
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                "Could not reach the transcription service. Check your connection.",
                detail=str(exc),
                retryable=True,
            ) from exc

        if response.is_error:
            message, retryable = _explain(response.status_code, response.text)
            raise ProviderError(message, detail=response.text[:2000], retryable=retryable)
        return response
