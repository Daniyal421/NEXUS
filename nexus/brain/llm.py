
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx


class OllamaError(RuntimeError):
    """Raised when the local Ollama service fails."""


class OllamaClient:
    def __init__(
        self,
        model: str = "qwen3:1.7b",
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 120.0,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def chat_completion(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Return Ollama's complete response, including native tool calls."""
        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {"temperature": 0.2},
        }

        if tools is not None:
            payload["tools"] = tools

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout, connect=5.0)
            ) as client:
                response = await client.post(
                    f"{self.base_url}/api/chat",
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()

        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            raise OllamaError(
                f"Ollama request failed: {exc}"
            ) from exc

        message = data.get("message")
        if not isinstance(message, dict):
            raise OllamaError("Ollama returned no valid message.")

        return data

    async def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
    ) -> AsyncIterator[str]:
        """Yield text chunks as Ollama generates them."""
        payload = {
            "model": model or self.model,
            "messages": messages,
            "stream": True,
            "think": False,
            "options": {"temperature": 0.7},
        }

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout, connect=5.0)
            ) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/api/chat",
                    json=payload,
                ) as response:
                    response.raise_for_status()

                    async for line in response.aiter_lines():
                        if not line:
                            continue

                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError as exc:
                            raise OllamaError(
                                "Ollama returned invalid JSON."
                            ) from exc

                        if "error" in data:
                            raise OllamaError(str(data["error"]))

                        text = data.get("message", {}).get("content", "")
                        if text:
                            yield text

                        if data.get("done", False):
                            break

        except httpx.HTTPError as exc:
            raise OllamaError(
                f"Could not communicate with Ollama: {exc}"
            ) from exc

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
    ) -> str:
        """Return a complete text response."""
        parts = []

        async for part in self.stream(messages, model=model):
            parts.append(part)

        return "".join(parts)
