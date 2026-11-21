from typing import Any, Callable

from parth.tools.ui_tools import UI_TOOLS


class ToolRegistry:
    def __init__(self):
        self._schemas = {item["function"]["name"]: item for item in UI_TOOLS}
        self._handlers: dict[str, Callable[..., Any]] = {}

    def register(self, name: str, handler: Callable[..., Any]) -> None:
        if name not in self._schemas:
            raise KeyError(f"Unknown tool: {name}")
        self._handlers[name] = handler

    def schemas(self) -> list[dict[str, Any]]:
        return list(self._schemas.values())

    def has(self, name: str) -> bool:
        return name in self._schemas
