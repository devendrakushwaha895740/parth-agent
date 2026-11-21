import json
from typing import Any

from parth.llm.base import ToolCall


def _arguments(raw: Any) -> tuple[dict[str, Any], str | None]:
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(value, dict):
            raise ValueError("tool arguments must be a JSON object")
        return value, None
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}, "Malformed tool-call JSON arguments; provide valid JSON object arguments."


def normalize_openai_tool_calls(raw_calls: list[dict[str, Any]]) -> list[ToolCall]:
    calls = []
    for raw in raw_calls:
        function = raw.get("function") or {}
        arguments, error = _arguments(function.get("arguments", "{}"))
        calls.append(ToolCall(str(raw.get("id", "")), str(function.get("name", "")), arguments, error))
    return calls


def normalize_anthropic_tool_use(content_blocks: list[dict[str, Any]]) -> list[ToolCall]:
    return [
        ToolCall(str(block.get("id", "")), str(block.get("name", "")), *_arguments(block.get("input", {})))
        for block in content_blocks
        if block.get("type") == "tool_use"
    ]


def normalize_gemini_function_calls(response: dict[str, Any]) -> list[ToolCall]:
    candidates = response.get("candidates") or []
    if not candidates:
        return []
    parts = ((candidates[0].get("content") or {}).get("parts") or [])
    calls = []
    for index, part in enumerate(parts):
        function = part.get("functionCall")
        if function:
            arguments, error = _arguments(function.get("args", {}))
            calls.append(ToolCall(
                str(function.get("id", f"gemini-call-{index}")),
                str(function.get("name", "")),
                arguments,
                error,
            ))
    return calls
