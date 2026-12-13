"""Direct LLM adapter (OpenAI-compatible) for the standalone Lab Companion."""

from __future__ import annotations

import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class NativeLLM:
    def __init__(self, *, api_key: str, base_url: str, model: str, opener=None) -> None:
        if not api_key:
            raise ValueError("LLM_API_KEY is missing")
        if not base_url:
            raise ValueError("LLM_BASE_URL is missing")
        if not model:
            raise ValueError("LLM_MODEL is missing")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._opener = opener or urlopen

    @classmethod
    def from_env(cls) -> "NativeLLM":
        key = os.getenv("LLM_API_KEY", "")
        base_url = os.getenv("LLM_BASE_URL", "")
        model = os.getenv("LLM_MODEL", "")
        if not key:
            raise ValueError("LLM_API_KEY is missing")
        if not base_url:
            raise ValueError("LLM_BASE_URL is missing")
        if not model:
            raise ValueError("LLM_MODEL is missing")
        return cls(api_key=key, base_url=base_url, model=model)

    def complete(self, messages: list[dict], *, temperature: float = 0.4) -> str:
        payload = json.dumps({
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }).encode("utf-8")
        url = f"{self._base_url}/chat/completions"
        request = Request(
            url,
            data=payload,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener(request, timeout=30) as response:
                result = json.load(response)
        except HTTPError as exc:
            try:
                error = json.load(exc).get("error", {})
                detail = error.get("message", "") if isinstance(error, dict) else str(error)
            except (ValueError, OSError):
                detail = ""
            message = f"LLM returned HTTP {exc.code}"
            if detail:
                message += f": {detail[:300]}"
            raise RuntimeError(message) from exc
        except URLError as exc:
            raise RuntimeError("Could not reach LLM endpoint") from exc

        try:
            content = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("LLM returned an unexpected response") from exc
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("LLM returned an empty response")
        return content.strip()


# Backwards-compatibility alias
GatewayLLM = NativeLLM
