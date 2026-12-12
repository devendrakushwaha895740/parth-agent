import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse

import httpx

from parth.llm.base import LlmProvider, LlmResponse, Message
from parth.llm.normalize import normalize_openai_tool_calls
from parth.observability import log


class ProviderError(RuntimeError):
    pass


class QuotaExceededError(ProviderError):
    pass


@dataclass(frozen=True)
class _Endpoint:
    base_url: str
    model: str
    api_key: str

    @property
    def name(self) -> str:
        return urlparse(self.base_url).hostname or "configured-provider"

    @property
    def url(self) -> str:
        base_url = self.base_url.rstrip("/")
        if base_url.endswith("/chat/completions"):
            return base_url
        return f"{base_url}/chat/completions"


class OpenRouterProvider(LlmProvider):
    endpoint = "https://openrouter.ai/api/v1/chat/completions"
    default_base_url = "https://openrouter.ai/api/v1"
    cooldown_seconds = 60.0
    _provider_cooldowns: dict[str, float] = {}

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 30.0,
        fallback_model: str = "",
        client: httpx.AsyncClient | None = None,
        *,
        base_url: str = default_base_url,
        max_tokens: int | None = None,
        fallbacks: list[tuple[str, str, str]] | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.fallback_model = fallback_model
        self.base_url = base_url
        self.max_tokens = max_tokens
        self._client = client
        self._primary = _Endpoint(base_url, model, api_key)
        self._fallbacks = [
            _Endpoint(fallback_base_url, fallback_model_name, fallback_key)
            for fallback_base_url, fallback_model_name, fallback_key in (fallbacks or [])
        ]
        if fallback_model and fallback_model != model:
            self._fallbacks.append(_Endpoint(base_url, fallback_model, api_key))
        self._cooldowns = self._provider_cooldowns

    async def complete(self, messages: list[Message], tools: list[dict[str, Any]]) -> LlmResponse:
        endpoints = [
            endpoint for endpoint in [self._primary, *self._fallbacks]
            if endpoint.api_key and endpoint.model
        ]
        if not endpoints:
            raise ProviderError("AI is not configured yet")

        now = time.monotonic()
        available = [
            endpoint for endpoint in endpoints
            if self._cooldowns.get(endpoint.name, 0.0) <= now
        ]
        if not available:
            raise ProviderError("AI providers are temporarily unavailable; retry shortly")

        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=self.timeout)
        last_error = "AI providers are temporarily unavailable"
        try:
            for endpoint in available:
                if self._cooldowns.get(endpoint.name, 0.0) > time.monotonic():
                    continue
                try:
                    response = await client.post(
                        endpoint.url,
                        headers={"Authorization": f"Bearer {endpoint.api_key}"},
                        json=self._payload(endpoint.model, messages, tools),
                        timeout=self.timeout,
                    )
                except httpx.TimeoutException:
                    self._cooldowns[endpoint.name] = time.monotonic() + self.cooldown_seconds
                    log.warning("llm_provider_failed", provider=endpoint.name, status="timeout")
                    last_error = "AI provider request timed out"
                    continue
                except httpx.HTTPError as exc:
                    raise ProviderError("AI provider request failed") from exc

                if self._quota_exhausted(response):
                    raise QuotaExceededError("OpenRouter quota or credits are exhausted.")

                if response.status_code == 429 or response.status_code >= 500:
                    retry_after = self._retry_after_seconds(response) if response.status_code == 429 else 0.0
                    cooldown = max(self.cooldown_seconds, retry_after)
                    self._cooldowns[endpoint.name] = time.monotonic() + cooldown
                    log.warning(
                        "llm_provider_failed",
                        provider=endpoint.name,
                        status=response.status_code,
                    )
                    last_error = f"{endpoint.name} request failed (HTTP {response.status_code})"
                    continue

                if response.status_code >= 400:
                    if self._tool_calling_unsupported(response):
                        raise ProviderError(
                            "This model does not support tool calling, choose another model"
                        )
                    raise ProviderError(f"{endpoint.name} request failed (HTTP {response.status_code})")

                try:
                    return self._normalize(response.json())
                except (ValueError, TypeError) as exc:
                    raise ProviderError(f"{endpoint.name} returned an invalid response") from exc
            raise ProviderError(last_error)
        finally:
            if owns_client:
                await client.aclose()

    def update_api_key(self, api_key: str) -> None:
        key = api_key.strip()
        if not key:
            raise ValueError("An OpenRouter API key is required.")
        previous_base_url = self._primary.base_url.rstrip("/")
        self.api_key = key
        self._primary = _Endpoint(self._primary.base_url, self._primary.model, key)
        self._fallbacks = [
            _Endpoint(
                endpoint.base_url,
                endpoint.model,
                key if endpoint.base_url.rstrip("/") == previous_base_url else endpoint.api_key,
            )
            for endpoint in self._fallbacks
        ]

    def _payload(
        self, model: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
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
        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens
        return payload

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> float:
        value = response.headers.get("Retry-After")
        if not value:
            return 0.0
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return 0.0

    @staticmethod
    def _tool_calling_unsupported(response: httpx.Response) -> bool:
        if response.status_code not in {400, 404, 422}:
            return False
        try:
            data = response.json()
        except ValueError:
            return False
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            message = error.get("message", "")
        elif isinstance(error, str):
            message = error
        elif isinstance(data, dict):
            message = data.get("message", "")
        else:
            message = ""
        message = str(message).casefold()
        unsupported_phrases = (
            "does not support",
            "doesn't support",
            "not supported",
            "unsupported",
            "cannot use",
            "can't use",
        )
        return "tool" in message and any(phrase in message for phrase in unsupported_phrases)

    @staticmethod
    def _quota_exhausted(response: httpx.Response) -> bool:
        if response.status_code == 402:
            return True
        if response.status_code < 400 or response.status_code >= 500:
            return False
        try:
            data = response.json()
        except ValueError:
            return False
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            message = error.get("message", "")
        elif isinstance(error, str):
            message = error
        elif isinstance(data, dict):
            message = data.get("message", "")
        else:
            message = ""
        message = str(message).casefold()
        return any(term in message for term in (
            "quota", "credit", "insufficient balance", "payment required", "billing limit",
        ))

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
