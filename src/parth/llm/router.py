from abc import ABC, abstractmethod
from typing import Any

from parth.llm.base import LlmProvider, LlmResponse, Message
from parth.llm.openrouter import OpenRouterProvider


class LlmRouter(ABC):
    @abstractmethod
    async def complete(self, role: str, messages: list[Message], tools: list[dict[str, Any]]) -> LlmResponse:
        raise NotImplementedError

    @abstractmethod
    def model_id(self, role: str) -> str:
        raise NotImplementedError

    def update_api_key(self, role: str, api_key: str) -> None:
        raise NotImplementedError


class RoleBasedRouter(LlmRouter):
    def __init__(self, providers: dict[str, LlmProvider], models: dict[str, str]):
        self.providers = providers
        self.models = models

    async def complete(self, role: str, messages: list[Message], tools: list[dict[str, Any]]) -> LlmResponse:
        if role not in self.providers:
            raise ValueError(f"No provider configured for model role: {role}")
        return await self.providers[role].complete(messages, tools)

    def model_id(self, role: str) -> str:
        return self.models.get(role, "")

    def update_api_key(self, role: str, api_key: str) -> None:
        provider = self.providers.get(role)
        if not isinstance(provider, OpenRouterProvider):
            raise ValueError("The active model does not support OpenRouter key recovery.")
        provider.update_api_key(api_key)
