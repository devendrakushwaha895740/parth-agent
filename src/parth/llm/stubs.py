from parth.llm.base import LlmProvider


class AnthropicProvider(LlmProvider):
    """Provider adapter placeholder; implement normalized Anthropic tool_use mapping."""

    async def complete(self, messages, tools):
        raise NotImplementedError("TODO: implement Anthropic messages and tool_use normalization")


class GeminiProvider(LlmProvider):
    """Provider adapter placeholder; implement normalized Gemini function-call mapping."""

    async def complete(self, messages, tools):
        raise NotImplementedError("TODO: implement Gemini function-call normalization")
