import json
import random
import asyncio
from typing import Any

import httpx

from parth.llm.base import LlmProvider, LlmResponse, Message
from parth.llm.normalize import normalize_openai_tool_calls


class ProviderError(RuntimeError):
    pass


class OpenRouterProvider(LlmProvider):
    endpoint = "https://openrouter.ai/api/v1/chat/completions"

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 30.0,
        fallback_model: str = "",
        client: httpx.AsyncClient | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.fallback_model = fallback_model
        self._client = client

    async def complete(self, messages: list[Message], tools: list[dict[str, Any]]) -> LlmResponse:
        if not self.api_key or not self.model:
            raise ProviderError("AI is not configured yet")
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=self.timeout)
        try:
            response = await self._request(client, self.model, messages, tools)
            if response.status_code in (401, 402, 429):
                raise self._http_error(response.status_code)
            if response.status_code >= 500 and self.fallback_model and self.fallback_model != self.model:
                response = await self._request(client, self.fallback_model, messages, tools)
            if response.status_code in (401, 402, 429):
                raise self._http_error(response.status_code)
            if response.status_code >= 400:
                raise ProviderError(f"OpenRouter request failed (HTTP {response.status_code})")
            return self._normalize(response.json())
        except httpx.TimeoutException as exc:
            raise ProviderError("OpenRouter request timed out") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("OpenRouter request failed") from exc
        finally:
            if owns_client:
                await client.aclose()

    async def _request(
        self, client: httpx.AsyncClient, model: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> httpx.Response:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {
                    "role": item.role,
                    "content": item.content,
                    **({"tool_call_id": item.tool_call_id} if item.tool_call_id else {}),
                    **({
                        "tool_calls": [
                            {
                                "id": call.id,
                                "type": "function",
                                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                            }
                            for call in item.tool_calls
                        ]
                    } if item.tool_calls else {}),
                }
                for item in messages
            ],
        }
        if tools:
            payload["tools"] = tools
        for attempt in range(3):
            response = await client.post(
                self.endpoint,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "HTTP-Referer": "http://localhost:8000",
                    "X-Title": "Parth",
                },
                json=payload,
                timeout=self.timeout,
            )
            if response.status_code != 429 and response.status_code < 500:
                return response
            if attempt < 2:
                await asyncio.sleep(min(2 ** attempt + random.random() * 0.1, 2.0))
        return response

    @staticmethod
    def _http_error(status: int) -> ProviderError:
        descriptions = {
            401: "OpenRouter authentication failed (401); check the configured API key",
            402: "OpenRouter account has insufficient credits (402)",
            429: "OpenRouter rate limit exceeded (429); retry later",
        }
        return ProviderError(descriptions[status])

    @staticmethod
    def _normalize(data: dict[str, Any]) -> LlmResponse:
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        calls = normalize_openai_tool_calls(message.get("tool_calls") or [])
        usage = data.get("usage") or {}
        return LlmResponse(
            content=message.get("content"),
            tool_calls=calls,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            model=data.get("model"),
        )
