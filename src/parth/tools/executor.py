import asyncio
import uuid
from typing import Any, Awaitable, Callable

from parth.llm.base import ToolResult

SendToolRequest = Callable[[str, str, dict[str, Any]], Awaitable[ToolResult]]


class BrowserToolExecutor:
    def __init__(self, send_request: SendToolRequest, timeout_seconds: float = 8.0):
        self.send_request = send_request
        self.timeout_seconds = timeout_seconds

    async def execute(self, name: str, args: dict[str, Any]) -> ToolResult:
        if name == "run_playbook":
            return ToolResult(str(uuid.uuid4()), "not implemented yet", True)
        call_id = str(uuid.uuid4())
        try:
            return await asyncio.wait_for(
                self.send_request(call_id, name, args), timeout=self.timeout_seconds
            )
        except asyncio.TimeoutError:
            details = {
                "ref": args.get("ref"),
                "type": name,
                "current_value": None,
                "reason": "Browser did not return a tool_result within 8 seconds.",
            }
            return ToolResult(call_id, details, True)
