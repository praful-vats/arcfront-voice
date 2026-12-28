"""Gemini on Google Cloud (Vertex AI) for structured extraction.

Three auth modes:
  * AI Studio key (`GEMINI_API_KEY`): generativelanguage.googleapis.com. Development only.
    Not covered by a Google Cloud BAA, so do not use it for PHI.
  * Vertex express key: aiplatform.googleapis.com. Development only.
  * Standard mode: project + location + Application Default Credentials. Use this for PHI,
    because the BAA and IAM controls apply to the Google Cloud project.

The model name is configuration, not code: set GEMINI_MODEL to a model enabled for your project.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable, Optional

import httpx

# gemini-2.5-flash is retired for new projects (404) and routes to 3.5 Flash-Lite. Use the
# current model directly. Set GEMINI_MODEL to override, and log modelVersion when you change it.
DEFAULT_MODEL = "gemini-3.5-flash-lite"


class GeminiClient:
    def __init__(self, model: str = DEFAULT_MODEL, *, api_key: Optional[str] = None,
                 project: Optional[str] = None, location: str = "us-central1",
                 token_provider: Optional[Callable[[], Awaitable[str]]] = None,
                 client: Optional[httpx.AsyncClient] = None, timeout_s: float = 4.0) -> None:
        self.model = model
        self._client = client or httpx.AsyncClient(timeout=timeout_s)
        self._headers_static: dict[str, str] = {}
        if api_key:
            self._url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            self._params: dict[str, str] = {}
            self._headers_static = {"x-goog-api-key": api_key}
            self._token_provider = None
        elif project and token_provider:
            self._url = (f"https://{location}-aiplatform.googleapis.com/v1/projects/{project}"
                         f"/locations/{location}/publishers/google/models/{model}:generateContent")
            self._params = {}
            self._token_provider = token_provider
        else:
            raise RuntimeError("Gemini needs GEMINI_API_KEY, or GOOGLE_CLOUD_PROJECT with ADC")

    async def generate_json(self, system: str, user_text: str) -> Any:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user_text}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
        }
        headers = dict(self._headers_static)
        if self._token_provider is not None:
            headers["Authorization"] = f"Bearer {await self._token_provider()}"
        # One retry on "busy" (429/503). A caller is waiting, so keep the second wait short.
        for attempt in range(2):
            resp = await self._client.post(self._url, params=self._params, json=body, headers=headers)
            if resp.status_code in (429, 503) and attempt == 0:
                await asyncio.sleep(0.4)
                continue
            resp.raise_for_status()
            break
        text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)


def adc_token_provider() -> Callable[[], Awaitable[str]]:
    """Application Default Credentials token source. On AWS, this is a Workload Identity
    Federation config that exchanges the ECS task role for a Google token (see deploy/aws)."""
    import google.auth
    from google.auth.transport.requests import Request

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])

    def _get() -> str:
        if not creds.valid:
            creds.refresh(Request())
        return creds.token

    async def get() -> str:
        return await asyncio.to_thread(_get)

    return get
